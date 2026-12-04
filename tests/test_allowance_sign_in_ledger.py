# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — readings from several vendor accounts across machines
"""Bind readings to the vendor account they were signed in to, on any machine.

The scenario these tests model: one owner holds two accounts with the same
vendor. Machine A is signed in to the first, machine B to the second, and
both collectors use whatever local label their operator typed.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.cli import main
from synapse_channel.core.allowance_account import AllowanceClockSeat, parse_allowance_account
from synapse_channel.core.allowance_clock import _observed_account
from synapse_channel.core.allowance_fingerprint import account_fingerprint, create_fingerprint_key
from synapse_channel.core.allowance_ledger import (
    AllowanceAccountMismatchError,
    allowance_report,
    import_allowance,
)
from synapse_channel.core.allowance_snapshot import AllowanceSnapshotError, parse_reported_allowance
from synapse_channel.core.entitlement_store import append_event
from synapse_channel.participants.allowance import AllowanceIdentity, AllowanceWindow, snapshot

_KEY = bytes(range(32))
_AT = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
_NOW = _AT + timedelta(days=1)
_FIRST = account_fingerprint(_KEY, "anthropic", ("account:first",))
_SECOND = account_fingerprint(_KEY, "anthropic", ("account:second",))

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")


def _account(account_id: str, label: str, **binding: object) -> dict[str, object]:
    """Return an owner account event with an allowance binding."""
    return {
        "event_id": f"account-{account_id}",
        "kind": "account",
        "recorded_at": _AT.isoformat(),
        "source": "operator",
        "confidence": "operator",
        "account_id": account_id,
        "label": "Private subscription",
        "status": "active",
        "allowance": {"vendor": "anthropic", "label": label, **binding},
    }


def _reading(
    label: str,
    fingerprint: str | None,
    *,
    hours: int = 0,
    used: float = 10.0,
    host: str = "machine-a",
) -> bytes:
    """Serialize one version 2 collector reading."""
    identity = AllowanceIdentity(label, "LAB/worker", host, _AT + timedelta(hours=hours))
    window = AllowanceWindow("seven_day", used, 10080)
    document = snapshot(
        "claude-statusline",
        identity,
        "2.1.336",
        (window,),
        fingerprint=fingerprint,
        fingerprint_reason="identity_unavailable",
    )
    return json.dumps(document).encode()


@pytest.fixture
def two_accounts(tmp_path: Path) -> Path:
    """Create a ledger with two accounts of one vendor, each bound to its fingerprint."""
    store = tmp_path / "ledger.sqlite3"
    assert append_event(store, _account("acct-first", "first", fingerprints=[_FIRST]))
    assert append_event(store, _account("acct-second", "second", fingerprints=[_SECOND]))
    return store


class TestBinding:
    """An account binding lists the fingerprints it accepts."""

    def test_fingerprints_and_requirement_are_read_and_reported_as_counts(self) -> None:
        """The report says how many sign-ins are accepted, never which."""
        settings = parse_allowance_account(
            {
                "vendor": "anthropic",
                "label": "first",
                "fingerprints": [_FIRST, _SECOND],
                "require_fingerprint": True,
            }
        )
        assert settings.fingerprints == (_FIRST, _SECOND)
        metadata = settings.metadata()
        assert metadata["accepted_fingerprints"] == 2
        assert metadata["require_fingerprint"] is True
        assert _FIRST not in json.dumps(metadata)

    def test_a_binding_without_fingerprints_reports_as_before(self) -> None:
        """Existing bindings keep their report fields unchanged."""
        metadata = parse_allowance_account({"vendor": "anthropic", "label": "first"}).metadata()
        assert "accepted_fingerprints" not in metadata
        assert "require_fingerprint" not in metadata

    @pytest.mark.parametrize(
        ("binding", "message"),
        [
            ({"fingerprints": _FIRST}, "at most 8"),
            ({"fingerprints": [_FIRST] * 9}, "at most 8"),
            ({"fingerprints": ["sha256:" + "0" * 64]}, "distinct hmac-sha256"),
            ({"fingerprints": [_FIRST, _FIRST]}, "distinct hmac-sha256"),
            ({"fingerprints": [_FIRST], "require_fingerprint": "yes"}, "true or false"),
            ({"require_fingerprint": True}, "at least one fingerprint"),
        ],
    )
    def test_malformed_fingerprint_settings_are_refused(
        self, binding: dict[str, object], message: str
    ) -> None:
        """Wrong shapes, duplicates and a requirement without fingerprints are refused."""
        with pytest.raises(AllowanceSnapshotError, match=message):
            parse_allowance_account({"vendor": "anthropic", "label": "first", **binding})

    @pytest.mark.parametrize(
        ("binding", "label", "fingerprint", "expected"),
        [
            ({"fingerprints": [_FIRST]}, "anything", _FIRST, True),
            ({"fingerprints": [_FIRST]}, "first", _SECOND, False),
            ({"fingerprints": [_FIRST]}, "first", None, True),
            ({"fingerprints": [_FIRST], "require_fingerprint": True}, "first", None, False),
            ({}, "first", _SECOND, True),
            ({}, "other", None, False),
        ],
    )
    def test_ownership_prefers_the_fingerprint_over_the_label(
        self, binding: dict[str, object], label: str, fingerprint: str | None, expected: bool
    ) -> None:
        """A listed fingerprint decides; without one on either side the label decides."""
        settings = parse_allowance_account({"vendor": "anthropic", "label": "first", **binding})
        reading = parse_reported_allowance(_reading(label, fingerprint))
        assert settings.owns(reading) is expected

    def test_another_vendor_is_never_owned(self) -> None:
        """A fingerprint never crosses vendors."""
        settings = parse_allowance_account(
            {"vendor": "openai", "label": "first", "fingerprints": [_FIRST]}
        )
        assert settings.owns(parse_reported_allowance(_reading("first", _FIRST))) is False


class TestImport:
    """Readings land on the account their machine was signed in to."""

    def test_a_mislabelled_reading_is_refused_by_its_fingerprint(self, two_accounts: Path) -> None:
        """Machine B typed the first account's label but was signed in to the second."""
        with pytest.raises(AllowanceAccountMismatchError, match="another vendor account"):
            import_allowance(two_accounts, "acct-first", _reading("first", _SECOND), now=_NOW)

    def test_a_reading_under_another_label_lands_by_fingerprint(self, two_accounts: Path) -> None:
        """Machine B's own label does not matter when the fingerprint is accepted."""
        result = import_allowance(
            two_accounts, "acct-second", _reading("machine-b", _SECOND, host="machine-b"), now=_NOW
        )
        assert result["inserted"] is True and result["account_id"] == "acct-second"

    def test_a_reading_under_another_label_counts_for_its_account(self, two_accounts: Path) -> None:
        """History marks a fingerprint-owned reading as counted whatever its label."""
        import_allowance(two_accounts, None, _reading("machine-b", _SECOND, host="b"), now=_NOW)
        account: dict[str, Any] = allowance_report(two_accounts, as_of=_NOW)["accounts"][
            "acct-second"
        ]
        assert [row["counted"] for row in account["history"]] == [True]
        assert account["sign_ins"] == [
            {"host": "b", "seat": "LAB/worker", "seen_at": _AT.isoformat()}
        ]

    def test_the_clock_ignores_readings_that_do_not_count(self) -> None:
        """A first-use clock start never reads a reading the binding does not count."""
        account = {"history": [{"counted": False}], "vendor": "anthropic", "label": "first"}
        binding = AllowanceClockSeat("machine-a", "LAB/worker", "seven_day")
        assert _observed_account(account, binding, _NOW) is None

    def test_automatic_import_chooses_by_fingerprint(self, two_accounts: Path) -> None:
        """Each machine's reading reaches its own account and only that account's headroom moves."""
        first = import_allowance(two_accounts, None, _reading("a", _FIRST, used=40.0), now=_NOW)
        second = import_allowance(
            two_accounts, None, _reading("b", _SECOND, used=75.0, host="machine-b"), now=_NOW
        )
        assert (first["account_id"], second["account_id"]) == ("acct-first", "acct-second")
        replay = import_allowance(two_accounts, None, _reading("a", _FIRST, used=40.0), now=_NOW)
        assert replay["inserted"] is False and replay["account_id"] == "acct-first"
        accounts: dict[str, Any] = allowance_report(two_accounts, as_of=_NOW)["accounts"]
        assert Decimal(accounts["acct-first"]["buckets"]["seven_day"]["headroom_percent"]) == 60
        assert Decimal(accounts["acct-second"]["buckets"]["seven_day"]["headroom_percent"]) == 25

    @pytest.mark.parametrize(
        ("fingerprint", "message"),
        [
            (None, "needs a fingerprinted reading"),
            (account_fingerprint(_KEY, "anthropic", ("account:third",)), "no account accepts"),
        ],
    )
    def test_automatic_import_refuses_unknown_sign_ins(
        self, two_accounts: Path, fingerprint: str | None, message: str
    ) -> None:
        """An unfingerprinted or unknown sign-in is not guessed onto an account."""
        with pytest.raises(AllowanceAccountMismatchError, match=message):
            import_allowance(two_accounts, None, _reading("a", fingerprint), now=_NOW)

    def test_automatic_import_refuses_an_ambiguous_fingerprint(self, tmp_path: Path) -> None:
        """Two bindings that accept one sign-in are an owner error, not a choice."""
        store = tmp_path / "ledger.sqlite3"
        assert append_event(store, _account("acct-first", "first", fingerprints=[_FIRST]))
        assert append_event(store, _account("acct-copy", "copy", fingerprints=[_FIRST]))
        assert append_event(store, _account("acct-plain", "plain"))
        with pytest.raises(AllowanceAccountMismatchError, match="several accounts accept"):
            import_allowance(store, None, _reading("a", _FIRST), now=_NOW)

    def test_a_required_fingerprint_refuses_unverified_readings(self, tmp_path: Path) -> None:
        """Once required, readings without a fingerprint are refused and no longer counted."""
        store = tmp_path / "ledger.sqlite3"
        assert append_event(store, _account("acct-first", "first"))
        assert import_allowance(store, "acct-first", _reading("first", None, used=90.0), now=_NOW)[
            "inserted"
        ]
        required = _account("acct-first", "first", fingerprints=[_FIRST], require_fingerprint=True)
        required.update(
            event_id="account-acct-first-2",
            recorded_at=(_AT + timedelta(minutes=1)).isoformat(),
            supersedes="account-acct-first",
        )
        assert append_event(store, required)
        with pytest.raises(AllowanceAccountMismatchError, match="accepts only readings"):
            import_allowance(store, "acct-first", _reading("first", None, hours=1), now=_NOW)
        report: dict[str, Any] = allowance_report(store, as_of=_NOW)["accounts"]["acct-first"]
        assert report["buckets"] == {}
        assert [row["counted"] for row in report["history"]] == [False]
        assert report["sign_ins"] == []

    def test_an_unfingerprinted_reading_under_a_foreign_label_is_refused(
        self, two_accounts: Path
    ) -> None:
        """Without a fingerprint on the reading, the label still has to match."""
        with pytest.raises(AllowanceAccountMismatchError, match="vendor and label"):
            import_allowance(two_accounts, "acct-first", _reading("second", None), now=_NOW)

    def test_a_vendor_mismatch_keeps_the_original_message(self, two_accounts: Path) -> None:
        """A reading from another vendor is still described by vendor and label."""
        document = json.loads(_reading("first", None))
        document["vendor"] = "openai"
        document["source_command"] = "codex app-server account/rateLimits/read"
        with pytest.raises(AllowanceAccountMismatchError, match="vendor and label"):
            import_allowance(two_accounts, "acct-first", json.dumps(document).encode(), now=_NOW)


class TestCommands:
    """The CLI creates and checks the owner key and imports automatically."""

    @posix_only
    def test_init_then_digest_report_the_same_key(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The default key is created once and its digest can be compared across machines."""
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        assert main(["entitlements", "fingerprint-key", "init"]) == 0
        created = json.loads(capsys.readouterr().out)
        assert main(["entitlements", "fingerprint-key", "digest"]) == 0
        assert json.loads(capsys.readouterr().out) == created
        assert created["key"].endswith("allowance-fingerprint.key")
        assert main(["entitlements", "fingerprint-key", "init"]) == 2
        assert "already exists" in capsys.readouterr().err

    def test_digest_without_a_key_fails(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Checking a machine without a key is an error, not an empty digest."""
        path = tmp_path / "absent.key"
        assert main(["entitlements", "fingerprint-key", "digest", "--key", str(path)]) == 2
        assert "no allowance fingerprint key" in capsys.readouterr().err

    @posix_only
    def test_import_auto_from_the_command_line(
        self, two_accounts: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """``--auto`` reports the account the reading was assigned to."""
        capture = tmp_path / "reading.json"
        capture.write_bytes(_reading("machine-b", _SECOND, host="machine-b"))
        capture.chmod(0o600)
        args = ["entitlements", "import-allowance", "--file", str(capture), "--store"]
        assert main([*args, str(two_accounts), "--auto"]) == 0
        assert json.loads(capsys.readouterr().out)["account_id"] == "acct-second"
        with pytest.raises(SystemExit):
            main([*args, str(two_accounts), "--auto", "--account-id", "acct-second"])

    @posix_only
    def test_budget_fingerprints_the_claude_sign_in(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A capture is fingerprinted with the configuration directory the seat uses."""
        key = tmp_path / "keys" / "allowance-fingerprint.key"
        create_fingerprint_key(key)
        config = tmp_path / "claude-b"
        config.mkdir()
        (config / ".claude.json").write_text(
            json.dumps({"oauthAccount": {"accountUuid": "0f3a1c2e-4b5d-4e6f-8a9b-0c1d2e3f4a5b"}}),
            encoding="utf-8",
        )
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
        capture = tmp_path / "status.json"
        capture.write_text(json.dumps({"rate_limits": {"seven_day": {"used_percentage": 5}}}))
        args = ["models", "budget", "claude-statusline", "--account", "b", "--seat", "LAB/w"]
        args += ["--observed-at", "2026-01-02T03:04:05Z", "--cli-version", "2.1.336"]
        assert main([*args, "--input", str(capture), "--fingerprint-key", str(key)]) == 0
        document = json.loads(capsys.readouterr().out)
        assert document["account_fingerprint"].startswith("hmac-sha256:")
        assert document["fingerprint_reason"] is None
        key.chmod(0o644)
        assert main([*args, "--input", str(capture), "--fingerprint-key", str(key)]) == 2
        assert "cannot use allowance fingerprint key" in capsys.readouterr().err
