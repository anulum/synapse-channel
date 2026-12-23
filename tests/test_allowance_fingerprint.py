# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — sign-in fingerprints, owner keys and vendor identities
"""Exercise the owner key, keyed fingerprints, vendor identities and snapshot v2."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core import allowance_fingerprint
from synapse_channel.core.allowance_fingerprint import (
    AllowanceFingerprintError,
    account_fingerprint,
    create_fingerprint_key,
    default_fingerprint_key_path,
    key_digest,
    parse_fingerprint,
    read_fingerprint_key,
)
from synapse_channel.core.allowance_snapshot import (
    AllowanceSnapshotError,
    parse_reported_allowance,
)
from synapse_channel.core.process_launch import spawn_async
from synapse_channel.participants import allowance_identity, allowance_read
from synapse_channel.participants.allowance import AllowanceIdentity, AllowanceWindow, snapshot
from synapse_channel.participants.allowance_identity import (
    claude_config_path,
    claude_identity,
    codex_identity,
    reader_identity,
    sign_in_fingerprint,
)
from synapse_channel.participants.allowance_read import AllowanceReadError, read_codex_account

_KEY = bytes(range(32))
_ACCOUNT = "0f3a1c2e-4b5d-4e6f-8a9b-0c1d2e3f4a5b"
_ORGANISATION = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"
_OBSERVED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")


def _claude_config(directory: Path, document: object) -> Path:
    """Write a Claude Code global configuration file into a config directory."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ".claude.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _signed_in(account: str = _ACCOUNT, organisation: str | None = _ORGANISATION) -> object:
    """Return a configuration document signed in to one account."""
    profile: dict[str, object] = {"accountUuid": account, "emailAddress": "x@example.invalid"}
    if organisation is not None:
        profile["organizationUuid"] = organisation
    return {"numStartups": 3, "oauthAccount": profile}


class TestOwnerKey:
    """The owner key is created once, owner-only, and read only when intact."""

    def test_default_path_follows_xdg_config_home(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An XDG configuration home holds the key beside the routing files."""
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        assert default_fingerprint_key_path() == tmp_path / "synapse" / "allowance-fingerprint.key"

    def test_default_path_falls_back_to_the_home_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without XDG configuration the key lives under the home directory."""
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        monkeypatch.setenv("HOME", str(tmp_path))
        assert default_fingerprint_key_path() == (
            tmp_path / ".config" / "synapse" / "allowance-fingerprint.key"
        )

    @posix_only
    def test_created_key_is_owner_only_and_its_digest_matches(self, tmp_path: Path) -> None:
        """A new key is 32 owner-only bytes in a new owner-only directory."""
        path = tmp_path / "config" / "synapse" / "allowance-fingerprint.key"
        digest = create_fingerprint_key(path)
        key = read_fingerprint_key(path)
        assert key is not None and len(key) == 32
        assert digest == key_digest(key)
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.parent.stat().st_mode & 0o777 == 0o700
        assert [entry.name for entry in path.parent.iterdir()] == [path.name]

    @posix_only
    def test_an_existing_key_is_never_replaced(self, tmp_path: Path) -> None:
        """A second init refuses and leaves the first key and no temporary file."""
        path = tmp_path / "keys" / "allowance-fingerprint.key"
        create_fingerprint_key(path)
        first = path.read_bytes()
        with pytest.raises(AllowanceFingerprintError, match="already exists"):
            create_fingerprint_key(path)
        assert path.read_bytes() == first
        assert [entry.name for entry in path.parent.iterdir()] == [path.name]

    @posix_only
    def test_an_existing_shared_directory_is_refused_unchanged(self, tmp_path: Path) -> None:
        """A directory other users can read is refused and keeps its mode."""
        shared = tmp_path / "shared"
        shared.mkdir(mode=0o755)
        shared.chmod(0o755)
        with pytest.raises(AllowanceFingerprintError):
            create_fingerprint_key(shared / "allowance-fingerprint.key")
        assert shared.stat().st_mode & 0o777 == 0o755
        assert list(shared.iterdir()) == []

    def test_a_missing_key_means_no_fingerprints(self, tmp_path: Path) -> None:
        """No key file is an ordinary state, not an error."""
        assert read_fingerprint_key(tmp_path / "absent.key") is None

    @posix_only
    @pytest.mark.parametrize("problem", ["loose", "short", "link", "dangling"])
    def test_a_damaged_key_is_refused(self, tmp_path: Path, problem: str) -> None:
        """Loose modes, wrong sizes and links never yield a key."""
        path = tmp_path / "allowance-fingerprint.key"
        target = tmp_path / "real.key"
        target.write_bytes(_KEY)
        target.chmod(0o600)
        if problem == "loose":
            path.write_bytes(_KEY)
            path.chmod(0o644)
        elif problem == "short":
            path.write_bytes(_KEY[:31])
            path.chmod(0o600)
        elif problem == "link":
            path.symlink_to(target)
        else:
            path.symlink_to(tmp_path / "missing.key")
        with pytest.raises(AllowanceFingerprintError, match="cannot use"):
            read_fingerprint_key(path)


class TestFingerprints:
    """A fingerprint is a domain-separated HMAC of the vendor and identity."""

    def test_fingerprints_are_stable_keyed_and_vendor_bound(self) -> None:
        """The same inputs agree; another key or vendor gives another fingerprint."""
        identity = ("account:" + _ACCOUNT,)
        first = account_fingerprint(_KEY, "anthropic", identity)
        assert first == account_fingerprint(_KEY, "anthropic", identity)
        assert parse_fingerprint(first) == first
        assert first != account_fingerprint(bytes(32), "anthropic", identity)
        assert first != account_fingerprint(_KEY, "openai", identity)
        assert _ACCOUNT not in first

    def test_identity_parts_are_not_concatenated_ambiguously(self) -> None:
        """Moving a boundary between parts changes the fingerprint."""
        assert account_fingerprint(_KEY, "openai", ("ab", "c")) != account_fingerprint(
            _KEY, "openai", ("a", "bc")
        )

    @pytest.mark.parametrize(
        ("key", "identity", "message"),
        [
            (b"short", ("account:x",), "32 bytes"),
            (_KEY, (), "nonempty parts"),
            (_KEY, ("account:x", ""), "nonempty parts"),
        ],
    )
    def test_bad_keys_and_identities_are_refused(
        self, key: bytes, identity: tuple[str, ...], message: str
    ) -> None:
        """A wrong key size or an empty identity part is refused."""
        with pytest.raises(AllowanceFingerprintError, match=message):
            account_fingerprint(key, "anthropic", identity)

    @pytest.mark.parametrize(
        "value",
        [None, 7, "sha256:" + "0" * 64, "hmac-sha256:" + "0" * 63, "hmac-sha256:" + "A" * 64],
    )
    def test_malformed_fingerprints_are_rejected(self, value: object) -> None:
        """Only the exact lowercase spelling parses."""
        assert parse_fingerprint(value) is None


class TestClaudeIdentity:
    """Claude Code's sign-in is read from the configuration directory in use."""

    def test_the_config_directory_variable_selects_the_file(self, tmp_path: Path) -> None:
        """``CLAUDE_CONFIG_DIR`` holds its own global configuration file."""
        assert claude_config_path({"CLAUDE_CONFIG_DIR": str(tmp_path)}) == tmp_path / ".claude.json"

    def test_without_the_variable_the_home_file_is_used(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The default file is in the home directory."""
        monkeypatch.setenv("HOME", str(tmp_path))
        assert claude_config_path({}) == tmp_path / ".claude.json"

    def test_account_and_organisation_are_read_in_canonical_form(self, tmp_path: Path) -> None:
        """Upper-case UUIDs are lowered; the e-mail address is never part of the identity."""
        path = _claude_config(tmp_path, _signed_in(_ACCOUNT.upper(), _ORGANISATION.upper()))
        assert claude_identity(path) == ("account:" + _ACCOUNT, "organization:" + _ORGANISATION)

    def test_a_personal_account_has_no_organisation(self, tmp_path: Path) -> None:
        """A missing organisation is recorded as none."""
        path = _claude_config(tmp_path, _signed_in(organisation=None))
        assert claude_identity(path) == ("account:" + _ACCOUNT, "organization:none")

    @pytest.mark.parametrize(
        "document",
        [
            [],
            {"numStartups": 1},
            {"oauthAccount": "signed-in"},
            {"oauthAccount": {"accountUuid": 7}},
            {"oauthAccount": {"accountUuid": "not-a-uuid"}},
        ],
    )
    def test_no_usable_sign_in_gives_no_identity(self, tmp_path: Path, document: object) -> None:
        """Signed-out, malformed or foreign documents give no identity."""
        assert claude_identity(_claude_config(tmp_path, document)) is None

    def test_unreadable_oversized_and_invalid_files_give_no_identity(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A missing, oversized or non-JSON file gives no identity."""
        assert claude_identity(tmp_path / "missing" / ".claude.json") is None
        broken = tmp_path / "broken.json"
        broken.write_bytes(b"\xff{")
        assert claude_identity(broken) is None
        path = _claude_config(tmp_path / "big", _signed_in())
        monkeypatch.setattr(allowance_identity, "CLAUDE_CONFIG_LIMIT", 16)
        assert claude_identity(path) is None


class TestCodexIdentity:
    """Codex's sign-in comes from the app-server's account read."""

    def test_a_subscription_account_is_reduced_to_its_parts(self) -> None:
        """E-mail case and whitespace do not change the identity; the workspace does."""
        result: dict[str, object] = {
            "account": {
                "type": "chatgpt",
                "email": " Owner@Example.Invalid ",
                "planType": "pro",
                "workspaceName": "Lab",
            },
            "requiresOpenaiAuth": True,
        }
        parts, _ = codex_identity(result)
        assert parts == ("type:chatgpt", "email:owner@example.invalid", "workspace:Lab")
        result["account"] = {"type": "chatgpt", "email": "owner@example.invalid", "planType": "pro"}
        assert codex_identity(result)[0] == (
            "type:chatgpt",
            "email:owner@example.invalid",
            "workspace:none",
        )

    @pytest.mark.parametrize(
        ("account", "reason"),
        [
            (None, "identity_unavailable"),
            ({"type": "apiKey"}, "identity_unsupported"),
            ({"type": "chatgpt", "email": None, "planType": "pro"}, "identity_unavailable"),
            ({"type": "chatgpt", "email": "no-at-sign", "planType": "pro"}, "identity_unavailable"),
            (
                {"type": "chatgpt", "email": "a@" + "b" * 320, "planType": "pro"},
                "identity_unavailable",
            ),
        ],
    )
    def test_accounts_without_a_subscription_identity_give_a_reason(
        self, account: object, reason: str
    ) -> None:
        """Signed-out, API-key and malformed accounts give no identity."""
        assert codex_identity({"account": account, "requiresOpenaiAuth": True}) == (None, reason)

    def test_the_app_server_is_asked_only_for_the_account(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A real child app-server answers the account read after the handshake."""
        script = tmp_path / "codex.py"
        script.write_text(
            """import json
import sys

assert sys.argv[1:] == ["app-server", "--listen", "stdio://"]
init = json.loads(sys.stdin.readline())
print(json.dumps({"id": init["id"], "result": {}}), flush=True)
assert json.loads(sys.stdin.readline()) == {"method": "initialized"}
req = json.loads(sys.stdin.readline())
assert req["method"] == "account/read"
print(json.dumps({"id": req["id"], "result": {"account": {"type": "apiKey"},
      "requiresOpenaiAuth": True}}), flush=True)
""",
            encoding="utf-8",
        )

        async def launch(argv: Sequence[str], **kwargs: Any) -> asyncio.subprocess.Process:
            assert argv[0] == "codex"
            return await spawn_async((sys.executable, str(script), *argv[1:]), **kwargs)

        monkeypatch.setattr(allowance_read, "spawn_async", launch)
        result = asyncio.run(read_codex_account())
        assert result == {"account": {"type": "apiKey"}, "requiresOpenaiAuth": True}


class TestReaderIdentity:
    """Each reader reads only its own vendor's sign-in."""

    def test_claude_readers_use_the_configured_directory(self, tmp_path: Path) -> None:
        """Both Claude readers read the same configuration scope."""
        _claude_config(tmp_path, _signed_in())
        environ = {"CLAUDE_CONFIG_DIR": str(tmp_path)}
        for reader in ("claude-statusline", "claude-stream"):
            parts, _ = asyncio.run(
                reader_identity(reader, environ=environ, timeout=HANG_GUARD_SECONDS)
            )
            assert parts == ("account:" + _ACCOUNT, "organization:" + _ORGANISATION)

    def test_codex_success_failure_and_timeout(self) -> None:
        """An app-server answer is reduced; failures and timeouts give no identity."""

        async def answer() -> dict[str, object]:
            return {"account": {"type": "chatgpt", "email": "a@b.invalid", "planType": "pro"}}

        async def refuse() -> dict[str, object]:
            raise AllowanceReadError("unavailable")

        async def stall() -> dict[str, object]:
            await asyncio.sleep(5)
            return {}

        parts, _ = asyncio.run(
            reader_identity("codex", environ={}, timeout=HANG_GUARD_SECONDS, codex_account=answer)
        )
        assert parts == ("type:chatgpt", "email:a@b.invalid", "workspace:none")
        for failing in (refuse, stall):
            assert asyncio.run(
                reader_identity("codex", environ={}, timeout=0.05, codex_account=failing)
            ) == (None, "identity_unavailable")

    @pytest.mark.parametrize("reader", ["agy", "grok"])
    def test_unverified_readers_are_unsupported(self, reader: Any) -> None:
        """Readers whose sign-in source is not verified give no identity."""
        assert asyncio.run(reader_identity(reader, environ={}, timeout=HANG_GUARD_SECONDS)) == (
            None,
            "identity_unsupported",
        )

    def test_no_key_reads_no_identity(self) -> None:
        """Without an owner key the vendor tool is not even asked."""

        async def forbidden() -> dict[str, object]:
            raise AssertionError("the account must not be read without a key")

        assert asyncio.run(
            sign_in_fingerprint(
                "codex", None, environ={}, timeout=HANG_GUARD_SECONDS, codex_account=forbidden
            )
        ) == (None, "no_fingerprint_key")

    def test_a_fingerprint_or_the_reason_there_is_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A signed-in reader yields a fingerprint; a signed-out one yields its reason."""
        _claude_config(tmp_path, _signed_in())
        fingerprint, reason = asyncio.run(
            sign_in_fingerprint(
                "claude-statusline",
                _KEY,
                environ={"CLAUDE_CONFIG_DIR": str(tmp_path)},
                timeout=HANG_GUARD_SECONDS,
            )
        )
        assert reason is None
        assert fingerprint == account_fingerprint(
            _KEY, "anthropic", ("account:" + _ACCOUNT, "organization:" + _ORGANISATION)
        )
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "signed-out"))
        assert asyncio.run(
            sign_in_fingerprint("claude-stream", _KEY, timeout=HANG_GUARD_SECONDS)
        ) == (
            None,
            "identity_unavailable",
        )


def _v2(**changes: object) -> dict[str, object]:
    """Build a valid version 2 snapshot document with *changes* applied."""
    identity = AllowanceIdentity("primary", "P/worker", "workstation", _OBSERVED)
    window = AllowanceWindow("five_hour", 10.0, 300)
    document = snapshot(
        "claude-statusline",
        identity,
        "1.2.3",
        (window,),
        fingerprint=account_fingerprint(_KEY, "anthropic", ("account:x",)),
    )
    document.update(changes)
    return document


class TestSnapshotVersion2:
    """Version 2 snapshots carry a fingerprint or the reason for its absence."""

    def test_a_fingerprinted_snapshot_round_trips(self) -> None:
        """The collector's fingerprint survives validation."""
        document = _v2()
        assert document["fingerprint_reason"] is None
        reading = parse_reported_allowance(json.dumps(document).encode())
        assert reading.account_fingerprint == document["account_fingerprint"]
        assert reading.fingerprint_reason is None

    def test_a_reason_without_a_fingerprint_is_kept(self) -> None:
        """An unfingerprinted version 2 reading keeps its stable reason."""
        document = _v2(account_fingerprint=None, fingerprint_reason="identity_unsupported")
        reading = parse_reported_allowance(json.dumps(document).encode())
        assert (reading.account_fingerprint, reading.fingerprint_reason) == (
            None,
            "identity_unsupported",
        )

    def test_version_1_readings_stay_valid_without_a_fingerprint(self) -> None:
        """Readings captured before fingerprints are accepted as unverified."""
        document = _v2(schema="synapse.allowance-snapshot.v1")
        del document["account_fingerprint"], document["fingerprint_reason"]
        reading = parse_reported_allowance(json.dumps(document).encode())
        assert (reading.account_fingerprint, reading.fingerprint_reason) == (None, "schema_v1")

    @pytest.mark.parametrize(
        ("changes", "message"),
        [
            ({"account_fingerprint": "sha256:" + "0" * 64}, "invalid account fingerprint"),
            ({"fingerprint_reason": "no_fingerprint_key"}, "fingerprint or a reason"),
            ({"account_fingerprint": None}, "fingerprint or a reason"),
            (
                {"account_fingerprint": None, "fingerprint_reason": "guessed"},
                "invalid account fingerprint reason",
            ),
            ({"schema": "synapse.allowance-snapshot.v1"}, "schema or fields"),
            ({"schema": ["synapse.allowance-snapshot.v2"]}, "schema or fields"),
            ({"schema": "synapse.allowance-snapshot.v3"}, "schema or fields"),
        ],
    )
    def test_inconsistent_fingerprint_fields_are_refused(
        self, changes: dict[str, object], message: str
    ) -> None:
        """Bad fingerprints, contradictions, unknown reasons and schema mixes are refused."""
        with pytest.raises(AllowanceSnapshotError, match=message):
            parse_reported_allowance(json.dumps(_v2(**changes)).encode())

    def test_a_non_object_snapshot_is_refused(self) -> None:
        """A JSON array is not a snapshot."""
        with pytest.raises(AllowanceSnapshotError, match="schema or fields"):
            parse_reported_allowance(b"[]")


def test_module_exports_the_documented_reasons() -> None:
    """The reasons a reading can lack a fingerprint are a closed set."""
    assert allowance_fingerprint.FINGERPRINT_REASONS == {
        "no_fingerprint_key",
        "identity_unavailable",
        "identity_unsupported",
    }
