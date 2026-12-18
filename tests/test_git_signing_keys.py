# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the git commit signing keys Synapse issues to seats
"""Git signing keys, proved with real git, real ssh-keygen and real files.

Every signature here is made by git with the issued private key and checked by git
against the ``allowed_signers`` file the registry renders; every refusal is reached
with a real input on disk.
"""

from __future__ import annotations

import copy
import json
import os
import stat
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from cli_e2e_helpers import run_cli
from synapse_channel import cli
from synapse_channel.core.git_signing_keys import (
    ACTIVE,
    MAX_REGISTRY_BYTES,
    REGISTRY_SCHEMA,
    RETIRED,
    REVOKED,
    GitSigningKeyError,
    end_key,
    issue_key,
    load_registry,
    render_allowed_signers,
    write_allowed_signers,
)

SEAT = "RIGOR-FOUNDRY/claude-test"
HOUR = 3600


def _run(argv: list[str]) -> int:
    args = cli.build_parser().parse_args(argv)
    return int(args.func(args))


def _git(repo: Path, *args: str, when: int | None = None) -> str:
    """Run git in ``repo`` with no user or system configuration."""
    env = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": str(repo.parent / "empty-gitconfig"),
    }
    if when is not None:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = f"@{when} +0000"
    result = subprocess.run(
        ["git", *args], cwd=repo, env=env, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "empty-gitconfig").write_text("", encoding="utf-8")
    _git(repo, "init", "-q")
    return repo


def _signed_commit(repo: Path, key: Path, when: int, message: str) -> str:
    _git(
        repo,
        "-c",
        "user.name=Seat",
        "-c",
        "user.email=seat@example.test",
        "-c",
        "gpg.format=ssh",
        "-c",
        f"user.signingkey={key}",
        "commit",
        "-q",
        "--allow-empty",
        "-S",
        "-m",
        message,
        when=when,
    )
    return _git(repo, "rev-parse", "HEAD")


def _verdict(repo: Path, allowed: Path, revision: str) -> tuple[str, str]:
    """Return git's signature status and signer for ``revision`` under ``allowed``."""
    out = _git(
        repo,
        "-c",
        f"gpg.ssh.allowedSignersFile={allowed}",
        "log",
        "-1",
        "--format=%G?|%GS",
        revision,
    )
    status, _, signer = out.partition("|")
    return status, signer


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_an_issued_key_signs_a_commit_that_its_allowed_signers_verifies(tmp_path: Path) -> None:
    """Git signs with the issued key, and the rendered allowed_signers names the seat."""
    now = int(time.time())
    registry, private = tmp_path / "keys.json", tmp_path / "seat-key"
    key = issue_key(registry, seat=SEAT, key_id="seat-1", private_out=private, now=now - HOUR)
    repo = _repository(tmp_path)
    commit = _signed_commit(repo, private, now - HOUR // 2, "signed")
    allowed = tmp_path / "allowed_signers"
    text = write_allowed_signers(allowed, load_registry(registry))

    assert _verdict(repo, allowed, commit) == ("G", SEAT)
    assert key.principal == SEAT and key.state == ACTIVE and key.ended_at is None
    assert key.public_key in text and f"# seat-1 issued to {SEAT}" in text
    for public_file in (registry, allowed):
        assert "PRIVATE KEY" not in public_file.read_text(encoding="utf-8")
    assert "OPENSSH PRIVATE KEY" in private.read_text(encoding="ascii")
    if os.name != "nt":
        assert (_mode(private), _mode(registry), _mode(allowed)) == (0o600, 0o600, 0o644)


def test_retiring_keeps_earlier_signatures_and_refuses_later_ones(tmp_path: Path) -> None:
    """A retired key still verifies what it signed before the retirement, nothing after."""
    now = int(time.time())
    registry, private = tmp_path / "keys.json", tmp_path / "seat-key"
    issue_key(registry, seat=SEAT, key_id="seat-1", private_out=private, now=now - 2 * HOUR)
    repo = _repository(tmp_path)
    before = _signed_commit(repo, private, now - HOUR, "before")
    retired = end_key(registry, "seat-1", state=RETIRED, now=now - HOUR // 2)
    after = _signed_commit(repo, private, now, "after")
    allowed = tmp_path / "allowed_signers"
    write_allowed_signers(allowed, load_registry(registry))

    assert retired.state == RETIRED and retired.valid_before == retired.ended_at == now - HOUR // 2
    assert _verdict(repo, allowed, before)[0] == "G"
    assert _verdict(repo, allowed, after)[0] != "G"


def test_revoking_drops_the_key_so_nothing_it_signed_verifies(tmp_path: Path) -> None:
    """A revoked key leaves allowed_signers, so even its earlier commits stop verifying."""
    now = int(time.time())
    registry, private = tmp_path / "keys.json", tmp_path / "seat-key"
    key = issue_key(registry, seat=SEAT, key_id="seat-1", private_out=private, now=now - HOUR)
    repo = _repository(tmp_path)
    commit = _signed_commit(repo, private, now - HOUR // 2, "signed")
    end_key(registry, "seat-1", state=REVOKED)
    allowed = tmp_path / "allowed_signers"
    text = write_allowed_signers(allowed, load_registry(registry))

    assert key.public_key not in text
    assert _verdict(repo, allowed, commit)[0] != "G"


def test_a_retired_key_can_still_be_revoked_and_an_end_is_final(tmp_path: Path) -> None:
    """Retired then compromised is revocable; repeating or reversing an end is refused."""
    registry = tmp_path / "keys.json"
    issue_key(registry, seat=SEAT, key_id="seat-1", private_out=tmp_path / "k1", now=1_000)
    end_key(registry, "seat-1", state=RETIRED, now=2_000)
    with pytest.raises(GitSigningKeyError, match="already retired"):
        end_key(registry, "seat-1", state=RETIRED, now=2_500)
    revoked = end_key(registry, "seat-1", state=REVOKED, now=3_000)
    assert (revoked.state, revoked.ended_at, revoked.valid_before) == (REVOKED, 2_000, 2_000)
    for state in (RETIRED, REVOKED):
        with pytest.raises(GitSigningKeyError, match="already revoked"):
            end_key(registry, "seat-1", state=state)
    with pytest.raises(GitSigningKeyError, match="'retired' or 'revoked'"):
        end_key(registry, "seat-1", state=ACTIVE)
    with pytest.raises(GitSigningKeyError, match="no key 'missing'"):
        end_key(registry, "missing", state=RETIRED)


def test_retiring_keeps_an_earlier_planned_end(tmp_path: Path) -> None:
    """A key that was due to end before its retirement keeps that earlier end."""
    registry = tmp_path / "keys.json"
    issue_key(registry, seat=SEAT, key_id="seat-1", private_out=tmp_path / "k", valid_days=1, now=0)
    retired = end_key(registry, "seat-1", state=RETIRED, now=10 * 86400)
    assert (retired.valid_before, retired.ended_at) == (86400, 10 * 86400)


def test_a_seat_holds_one_active_key_and_gets_a_new_one_after_retiring(tmp_path: Path) -> None:
    """Rotation is retire then issue; a second active key or a reused key id is refused."""
    registry = tmp_path / "keys.json"
    issue_key(registry, seat=SEAT, key_id="seat-1", private_out=tmp_path / "k1", now=1_000)
    with pytest.raises(GitSigningKeyError, match="already holds an active key"):
        issue_key(registry, seat=SEAT, key_id="seat-2", private_out=tmp_path / "k2")
    with pytest.raises(GitSigningKeyError, match="already in the registry"):
        issue_key(registry, seat="OTHER/seat", key_id="seat-1", private_out=tmp_path / "k3")
    assert not (tmp_path / "k2").exists() and not (tmp_path / "k3").exists()
    end_key(registry, "seat-1", state=RETIRED, now=2_000)
    issue_key(
        registry,
        seat=SEAT,
        key_id="seat-2",
        private_out=tmp_path / "k2",
        principal="seat@example.test",
        now=3_000,
    )
    keys = load_registry(registry)
    assert [(key.key_id, key.state, key.principal) for key in keys] == [
        ("seat-1", RETIRED, SEAT),
        ("seat-2", ACTIVE, "seat@example.test"),
    ]
    assert render_allowed_signers(keys).splitlines()[2:] == [
        f"# seat-1 issued to {SEAT}",
        f'{SEAT} namespaces="git",valid-after="19700101001640Z",'
        f'valid-before="19700101003320Z" {keys[0].public_key}',
        f"# seat-2 issued to {SEAT}",
        f'seat@example.test namespaces="git",valid-after="19700101005000Z" {keys[1].public_key}',
    ]


def test_valid_days_sets_the_end_of_validity(tmp_path: Path) -> None:
    """``valid_days`` becomes a valid-before that many days after the issue."""
    registry = tmp_path / "keys.json"
    key = issue_key(
        registry, seat=SEAT, key_id="seat-1", private_out=tmp_path / "k", valid_days=2, now=0
    )
    assert key.valid_before == 2 * 86400
    assert 'valid-before="19700103000000Z"' in render_allowed_signers([key])
    for days in (0, -1, True):
        with pytest.raises(GitSigningKeyError, match="positive number of days"):
            issue_key(
                registry, seat="O/s", key_id=f"d{days}", private_out=tmp_path / "x", valid_days=days
            )


@pytest.mark.parametrize(
    "name", ["", "has space", 'quo"te', "a,b", "star*", "?", "-lead", "x" * 201]
)
def test_names_that_would_break_an_allowed_signers_line_are_refused(
    tmp_path: Path, name: str
) -> None:
    """Seat, key id and principal must be plain names: no spaces, quotes, commas, globs."""
    for field in ("seat", "key_id", "principal"):
        values: dict[str, Any] = {"seat": SEAT, "key_id": "seat-1", "principal": None, field: name}
        with pytest.raises(GitSigningKeyError, match=f"{field} must be 1-200 characters"):
            issue_key(tmp_path / "keys.json", private_out=tmp_path / "k", **values)
    assert not (tmp_path / "keys.json").exists() and not (tmp_path / "k").exists()


def test_the_private_key_is_never_overwritten_or_written_where_it_cannot_go(
    tmp_path: Path,
) -> None:
    """An existing key file or a missing directory refuses the issue and records nothing."""
    registry, existing = tmp_path / "keys.json", tmp_path / "existing"
    existing.write_text("keep", encoding="utf-8")
    with pytest.raises(GitSigningKeyError, match="already exists; it is never overwritten"):
        issue_key(registry, seat=SEAT, key_id="seat-1", private_out=existing)
    with pytest.raises(GitSigningKeyError, match="cannot create git signing key"):
        issue_key(registry, seat=SEAT, key_id="seat-1", private_out=tmp_path / "no" / "key")
    assert existing.read_text(encoding="utf-8") == "keep"
    assert not registry.exists()


def test_a_registry_that_cannot_be_saved_leaves_no_private_key(tmp_path: Path) -> None:
    """When the registry write fails after the key was made, the key file is removed."""
    folder = tmp_path / "registry"
    folder.mkdir()
    registry = folder / "keys.json"
    issue_key(registry, seat=SEAT, key_id="seat-1", private_out=tmp_path / "k1")
    # POSIX refuses a new file in a read-only directory; Windows refuses to replace a
    # read-only file. Either is a real refusal of the registry's atomic replace.
    locked = registry if os.name == "nt" else folder
    locked.chmod(0o444 if os.name == "nt" else 0o500)
    try:
        with pytest.raises(GitSigningKeyError, match="cannot write"):
            issue_key(registry, seat="OTHER/seat", key_id="seat-2", private_out=tmp_path / "k2")
    finally:
        locked.chmod(0o600 if os.name == "nt" else 0o700)
    assert not (tmp_path / "k2").exists()
    assert [key.key_id for key in load_registry(registry)] == ["seat-1"]


def test_allowed_signers_refuses_a_destination_it_cannot_replace(tmp_path: Path) -> None:
    """A directory in the way, or a file where the parent should be, is reported."""
    (tmp_path / "taken").mkdir()
    (tmp_path / "plain").write_text("", encoding="utf-8")
    for target in (tmp_path / "taken", tmp_path / "plain" / "allowed"):
        with pytest.raises(GitSigningKeyError, match="cannot write"):
            write_allowed_signers(target, [])


def _valid_document(tmp_path: Path) -> dict[str, Any]:
    registry = tmp_path / "source.json"
    issue_key(registry, seat=SEAT, key_id="seat-1", private_out=tmp_path / "source-key", now=5)
    document = json.loads(registry.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def _entry(document: dict[str, Any]) -> dict[str, Any]:
    entry = document["keys"][0]
    assert isinstance(entry, dict)
    return entry


_RSA_KEY = (
    "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAAAgQC7vbqajDw4o6gJy8UtmIbkcpnkO3Kwc4qsEnSZp/TR+fQi62F79RHW"
    "mwKOtFmwteURgLbj7D/WGuNLGOfa/2vse3G2eHnHl5CB8ruRX9fBl/KgwCVr2JaEuUm66bBQeP5XeBotdR4cvX38uPYivC"
    "DdPjJ1QWPdspTBKcxeFbccDw=="
)
_MUTATIONS: dict[str, tuple[Callable[[dict[str, Any]], object], str]] = {
    "wrong schema": (lambda d: d.update(schema="other.v1"), "must hold exactly 'schema'"),
    "extra top field": (lambda d: d.update(extra=1), "must hold exactly 'schema'"),
    "keys not a list": (lambda d: d.update(keys={}), "must hold exactly 'schema'"),
    "entry not a mapping": (lambda d: d.update(keys=[[]]), "must have exactly the fields"),
    "missing field": (lambda d: _entry(d).pop("seat"), "must have exactly the fields"),
    "extra field": (lambda d: _entry(d).update(note="x"), "must have exactly the fields"),
    "unknown state": (lambda d: _entry(d).update(state="paused"), "unknown state 'paused'"),
    "active with an end": (lambda d: _entry(d).update(ended_at=9), "only an active key"),
    "ended without an end": (lambda d: _entry(d).update(state=RETIRED), "only an active key"),
    "negative time": (lambda d: _entry(d).update(issued_at=-1), "issued_at must be"),
    "boolean time": (lambda d: _entry(d).update(valid_before=True), "valid_before must be"),
    "text time": (lambda d: _entry(d).update(issued_at="5"), "issued_at must be"),
    "bad seat": (lambda d: _entry(d).update(seat="a b"), "seat must be"),
    "not ed25519": (lambda d: _entry(d).update(public_key=_RSA_KEY), "'ssh-ed25519 <base64>'"),
    "not text": (lambda d: _entry(d).update(public_key=7), "'ssh-ed25519 <base64>'"),
    "bad base64": (
        lambda d: _entry(d).update(public_key="ssh-ed25519 !!!"),
        "not a valid OpenSSH key",
    ),
    "non-ascii": (
        lambda d: _entry(d).update(public_key="ssh-ed25519 é"),
        "not a valid OpenSSH key",
    ),
    "type mismatch": (
        lambda d: _entry(d).update(public_key="ssh-ed25519 " + _RSA_KEY.split()[1]),
        "not a valid OpenSSH key|'ssh-ed25519 <base64>'",
    ),
    "trailing comment": (
        lambda d: _entry(d).update(public_key=_entry(d)["public_key"] + " comment"),
        "exactly 'ssh-ed25519 <base64>'",
    ),
    "key id twice": (
        lambda d: d["keys"].append(copy.deepcopy(_entry(d))),
        "appears twice in the registry",
    ),
}


@pytest.mark.parametrize("case", sorted(_MUTATIONS))
def test_an_invalid_registry_is_refused(tmp_path: Path, case: str) -> None:
    """Each malformed registry document is refused with a reason, before any use."""
    document = _valid_document(tmp_path)
    mutate, reason = _MUTATIONS[case]
    mutate(document)
    registry = tmp_path / "keys.json"
    registry.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(GitSigningKeyError, match=reason):
        load_registry(registry)


def test_registry_files_that_are_not_registries_are_refused(tmp_path: Path) -> None:
    """Missing, a directory, too large, not JSON, not UTF-8 or a duplicated JSON key."""
    with pytest.raises(GitSigningKeyError, match="does not exist"):
        load_registry(tmp_path / "missing.json")
    assert load_registry(tmp_path / "missing.json", missing_ok=True) == []
    with pytest.raises(GitSigningKeyError, match="cannot read git signing key registry"):
        load_registry(tmp_path)
    cases = {
        "large.json": (b" " * (MAX_REGISTRY_BYTES + 1), "exceeds"),
        "text.json": (b"not json", "is not JSON"),
        "latin.json": (b'{"schema": "\xe9"}', "is not JSON"),
        "twice.json": (
            f'{{"schema": "{REGISTRY_SCHEMA}", "schema": "x", "keys": []}}'.encode(),
            "duplicate JSON key 'schema'",
        ),
    }
    for name, (content, reason) in cases.items():
        (tmp_path / name).write_bytes(content)
        with pytest.raises(GitSigningKeyError, match=reason):
            load_registry(tmp_path / name)


def test_the_cli_issues_lists_ends_and_publishes_keys(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every ``synapse identity git-key`` command, through the real parser."""
    registry, allowed = str(tmp_path / "keys.json"), str(tmp_path / "allowed_signers")
    base = ["identity", "git-key"]
    assert (
        _run(
            [
                *base,
                "issue",
                "--registry",
                registry,
                "--seat",
                SEAT,
                "--key-id",
                "seat-1",
                "--private-out",
                str(tmp_path / "k1"),
                "--valid-days",
                "30",
            ]
        )
        == 0
    )
    issued = capsys.readouterr().out
    public = load_registry(registry)[0].public_key
    assert "Register this public key on GitHub as a signing key" in issued
    assert issued.splitlines()[-1] == public

    assert _run([*base, "allowed-signers", "--registry", registry, "--out", allowed]) == 0
    assert capsys.readouterr().out.strip() == f"wrote 1 signer line(s) to {allowed}"

    assert _run([*base, "list", "--registry", registry]) == 0
    assert capsys.readouterr().out.strip() == f"seat-1 seat={SEAT} principal={SEAT} state=active"
    assert _run([*base, "list", "--registry", registry, "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [entry["public_key"] for entry in listed] == [public]

    assert _run([*base, "retire", "--registry", registry, "--key-id", "seat-1"]) == 0
    assert capsys.readouterr().out.startswith("seat-1 is retired; regenerate allowed_signers")
    assert _run([*base, "revoke", "--registry", registry, "--key-id", "seat-1"]) == 0
    assert capsys.readouterr().out.startswith("seat-1 is revoked;")
    assert _run([*base, "allowed-signers", "--registry", registry, "--out", allowed]) == 0
    assert capsys.readouterr().out.strip() == f"wrote 0 signer line(s) to {allowed}"


def test_the_cli_reports_refusals_with_exit_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each command prints its own error prefix and exits 2 on a refusal."""
    missing = str(tmp_path / "missing.json")
    base = ["identity", "git-key"]
    refusals = {
        "git-key issue error": [
            *base,
            "issue",
            "--registry",
            missing,
            "--seat",
            "a b",
            "--key-id",
            "k",
            "--private-out",
            str(tmp_path / "k"),
        ],
        "git-key retire error": [*base, "retire", "--registry", missing, "--key-id", "k"],
        "git-key revoke error": [*base, "revoke", "--registry", missing, "--key-id", "k"],
        "git-key allowed-signers error": [
            *base,
            "allowed-signers",
            "--registry",
            missing,
            "--out",
            str(tmp_path / "out"),
        ],
        "git-key list error": [*base, "list", "--registry", missing],
    }
    for prefix, argv in refusals.items():
        assert _run(argv) == 2
        assert capsys.readouterr().out.startswith(f"{prefix}: ")


def test_the_installed_command_issues_a_key(tmp_path: Path) -> None:
    """The real ``synapse`` entry point reaches the git-key commands."""
    registry = tmp_path / "keys.json"
    result = run_cli(
        "identity",
        "git-key",
        "issue",
        "--registry",
        str(registry),
        "--seat",
        SEAT,
        "--key-id",
        "seat-1",
        "--private-out",
        str(tmp_path / "k"),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1] == load_registry(registry)[0].public_key
