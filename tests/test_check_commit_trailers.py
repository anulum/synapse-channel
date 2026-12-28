# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — commit-message policy tests
"""Exercise the local hook and real Git history-audit boundary."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from hang_guard import HANG_GUARD_SECONDS

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOL_PATH = REPO_ROOT / "tools" / "check_commit_trailers.py"
AUTHORSHIP = "Authored by Anulum Fortis & Arcane Sapience (protoscience@anulum.li)"


def _load_tool() -> ModuleType:
    """Load the standalone tool without making ``tools`` a package."""
    spec = importlib.util.spec_from_file_location("commit_trailer_gate", TOOL_PATH)
    assert spec is not None and spec.loader is not None, f"cannot load {TOOL_PATH}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


GATE = _load_tool()


def _message(*, subject: str = "ci: enforce commit policy", seat: str = "23696") -> str:
    """Return one valid commit message."""
    return f"{subject}\n\nSeat: {seat}\n{AUTHORSHIP}\n"


def _message_file(tmp_path: Path, message: str) -> Path:
    """Write one pending commit-message fixture."""
    path = tmp_path / "COMMIT_EDITMSG"
    path.write_text(message, encoding="utf-8")
    return path


@pytest.mark.parametrize("seat", ["23696", "a7c2", "rf_01-2", "cli", "grokker"])
def test_hook_accepts_vendor_neutral_seat_suffix(tmp_path: Path, seat: str) -> None:
    assert GATE.main([str(_message_file(tmp_path, _message(seat=seat)))]) == 0


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (f"ci: enforce policy\n\n{AUTHORSHIP}\n", "Seat: <seat-suffix>"),
        (_message() + "Seat: second\n", "Seat: <seat-suffix>"),
        (_message(seat="user/terminal-23696"), "invalid vendor-neutral"),
        (_message(seat="codex-23696"), "vendor-named"),
        (_message(seat="claude-a7c2"), "vendor-named"),
        (_message(seat="grok-cli"), "vendor-named"),
        (_message(seat="Grok"), "vendor-named"),
        (_message(seat="gemini-1"), "vendor-named"),
        (_message(seat="kimi"), "vendor-named"),
        (_message(seat="openai"), "vendor-named"),
        (_message(seat="anthropic-a1"), "vendor-named"),
        (_message(seat="google"), "vendor-named"),
        (_message(seat="qwen-2"), "vendor-named"),
        (_message(seat="llama"), "vendor-named"),
        (_message(seat="openai_a1"), "vendor-named"),
        (_message(seat="seat_openai"), "vendor-named"),
        ("ci: enforce policy\n\nSeat: 23696\n", "exactly one `Authored by"),
        (_message() + f"{AUTHORSHIP}\n", "exactly one `Authored by"),
    ],
)
def test_hook_rejects_invalid_trailer_shapes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    message: str,
    expected: str,
) -> None:
    assert GATE.main([str(_message_file(tmp_path, message))]) == 1
    assert expected in capsys.readouterr().err


def test_hook_rejects_text_between_seat_and_authorship(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    message = f"ci: enforce policy\n\nSeat: 23696\nnot a trailer\n{AUTHORSHIP}\n"

    assert GATE.main([str(_message_file(tmp_path, message))]) == 1
    assert "must immediately precede" in capsys.readouterr().err


@pytest.mark.parametrize(
    "word",
    ["elite", "SUPERIOR", "ETALON", "comprehensive", "robust", "leveraging"],
)
def test_hook_rejects_forbidden_subject_language(tmp_path: Path, word: str) -> None:
    path = _message_file(tmp_path, _message(subject=f"ci: add {word} gate"))

    assert GATE.main([str(path)]) == 1


def test_hook_allows_quoted_subject_language_in_body(tmp_path: Path) -> None:
    message = _message().replace("\n\nSeat:", "\n\nThe old text said robust.\n\nSeat:")

    assert GATE.main([str(_message_file(tmp_path, message))]) == 0


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run Git in a disposable repository."""
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _commit(repo: Path, message: str, marker: str) -> str:
    """Create one deliberately hook-free history fixture commit."""
    (repo / "marker.txt").write_text(marker, encoding="utf-8")
    _git(repo, "add", "marker.txt")
    _git(repo, "commit", "--no-verify", "-m", message)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _repo(tmp_path: Path) -> Path:
    """Initialise a disposable repository with local author metadata."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Trailer Gate Test")
    _git(repo, "config", "user.email", "trailer-gate@example.invalid")
    return repo


def test_history_audit_accepts_real_clean_git_range(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    baseline = _commit(repo, "historical baseline", "base")
    _commit(repo, _message(), "clean")

    assert GATE._audit_range(f"{baseline}..HEAD", repo=repo) == 0


def test_history_audit_reports_real_bad_git_commit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    baseline = _commit(repo, "historical baseline", "base")
    bad = _commit(repo, "ci: missing trailers", "bad")

    assert GATE._audit_range(f"{baseline}..HEAD", repo=repo) == 1
    output = capsys.readouterr().out
    assert bad[:12] in output
    assert "Violations: 1" in output


def test_history_audit_accepts_only_an_exact_exempt_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _repo(tmp_path)
    baseline = _commit(repo, "historical baseline", "base")
    exempt = _commit(repo, "ci: missing trailers", "exempt")
    rejected = _commit(repo, "ci: also missing trailers", "rejected")
    monkeypatch.setattr(GATE, "HISTORY_EXEMPTIONS", {exempt: "test fixture"})

    assert GATE._audit_range(f"{baseline}..{exempt}", repo=repo) == 0
    accepted_output = capsys.readouterr().out
    assert f"{exempt[:12]}: test fixture" in accepted_output
    assert "Explicit history exemptions: 1" in accepted_output

    assert GATE._audit_range(f"{exempt}..{rejected}", repo=repo) == 1
    rejected_output = capsys.readouterr().out
    assert rejected[:12] in rejected_output
    assert "Explicit history exemptions: 0" in rejected_output


def test_history_audit_fails_closed_without_git(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PATH", "")

    assert GATE._audit_range("HEAD") == 2
    assert "git executable unavailable" in capsys.readouterr().err


def test_repository_wires_local_and_remote_trailer_gates() -> None:
    config = (REPO_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    workflow = (REPO_ROOT / ".github/workflows/commit-trailers.yml").read_text(encoding="utf-8")
    preflight = (REPO_ROOT / "tools/preflight.sh").read_text(encoding="utf-8")

    assert "default_install_hook_types: [pre-commit, commit-msg, pre-push]" in config
    assert "stages: [commit-msg]" in config
    assert "python tools/check_commit_trailers.py" in config
    assert "fetch-depth: 0" in workflow
    assert GATE.POLICY_BASELINE in workflow
    assert "tools/check_commit_trailers.py --range" in workflow
    assert "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1" in workflow
    assert "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0" in workflow
    assert "check_commit_trailers.py" in preflight


STAMPING_CONFIG = (
    "repos:\n  - repo: local\n    hooks:\n      - id: commit-trailers\n"
    "        entry: python tools/check_commit_trailers.py --stamp\n"
    "        stages: [commit-msg]\n"
)


def _install_commit_msg_hook(repo: Path) -> None:
    """Install a real commit-msg hook that runs the gate with ``--stamp``."""
    hook = repo / ".git" / "hooks" / "commit-msg"
    hook.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{TOOL_PATH}" --stamp "$1"\n', encoding="utf-8"
    )
    hook.chmod(0o755)


def _stamping_repo(tmp_path: Path) -> tuple[Path, str]:
    """A repository whose committed hook configuration already requires stamps."""
    repo = _repo(tmp_path)
    baseline = _commit(repo, "historical baseline", "base")
    (repo / ".pre-commit-config.yaml").write_text(STAMPING_CONFIG, encoding="utf-8")
    _git(repo, "add", ".pre-commit-config.yaml")
    _install_commit_msg_hook(repo)
    return repo, baseline


def test_stamp_sits_directly_above_seat_and_replaces_an_earlier_one() -> None:
    """The stamp goes directly above the Seat trailer and replaces an earlier stamp."""
    once = GATE.stamp_message(_message(), "a" * 16)
    twice = GATE.stamp_message(once, "b" * 16)

    assert once.splitlines()[-3:] == [
        "Hooks-Verified: pre-commit sha256:" + "a" * 16,
        "Seat: 23696",
        AUTHORSHIP,
    ]
    assert twice.count("Hooks-Verified:") == 1
    assert "sha256:" + "b" * 16 in twice
    assert GATE._message_violations(twice) == []


@pytest.mark.parametrize(
    ("stamp_lines", "expected"),
    [
        ("Hooks-Verified: pre-commit sha256:XYZ\n", "malformed `Hooks-Verified:` stamp"),
        (
            "Hooks-Verified: pre-commit sha256:" + "a" * 16 + "\n"
            "Hooks-Verified: pre-commit sha256:" + "b" * 16 + "\n",
            "expected at most one `Hooks-Verified:` stamp",
        ),
    ],
)
def test_malformed_or_repeated_stamps_are_rejected(stamp_lines: str, expected: str) -> None:
    """A malformed, misplaced or repeated stamp is a violation."""
    message = _message().replace("Seat:", stamp_lines + "Seat:")

    assert expected in GATE._message_violations(message)


def test_a_real_commit_through_the_hook_is_stamped_and_passes_the_audit(tmp_path: Path) -> None:
    """``git commit`` runs commit-msg after pre-commit; the stamp binds the staged config."""
    repo, baseline = _stamping_repo(tmp_path)
    (repo / "work.txt").write_text("work", encoding="utf-8")
    _git(repo, "add", "work.txt")
    _git(repo, "commit", "-q", "-m", _message())

    message = _git(repo, "show", "-s", "--format=%B", "HEAD").stdout
    digest = GATE.config_digest(STAMPING_CONFIG.encode())
    assert f"Hooks-Verified: pre-commit sha256:{digest}" in message
    assert GATE._audit_range(f"{baseline}..HEAD", repo=repo) == 0


@pytest.mark.parametrize("bypass", ["no-verify", "commit-tree"])
def test_a_commit_that_skipped_the_hooks_is_refused_by_the_audit(
    tmp_path: Path, bypass: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both bypasses that produced an unchecked commit here are caught before push."""
    repo, baseline = _stamping_repo(tmp_path)
    (repo / "work.txt").write_text("work", encoding="utf-8")
    _git(repo, "add", "work.txt")
    if bypass == "no-verify":
        _git(repo, "commit", "-q", "--no-verify", "-m", _message())
    else:
        tree = _git(repo, "write-tree").stdout.strip()
        commit = _git(repo, "commit-tree", tree, "-p", "HEAD", "-m", _message()).stdout.strip()
        _git(repo, "update-ref", "HEAD", commit)

    assert GATE._audit_range(f"{baseline}..HEAD", repo=repo) == 1
    assert "made without the pre-commit hooks" in capsys.readouterr().out


def test_a_stamp_for_another_configuration_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stamp whose digest names another hook configuration is refused."""
    repo, baseline = _stamping_repo(tmp_path)
    stale = GATE.stamp_message(_message(), "0" * 16)
    _git(repo, "commit", "-q", "--no-verify", "-m", stale)

    assert GATE._audit_range(f"{baseline}..HEAD", repo=repo) == 1
    assert "does not match this commit's hook configuration" in capsys.readouterr().out


def test_stamping_needs_a_message_file_and_a_staged_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Stamping without a message file or a staged configuration fails closed."""
    with pytest.raises(SystemExit):
        GATE.main(["--stamp"])
    repo = _repo(tmp_path)
    monkeypatch.chdir(repo)
    path = _message_file(tmp_path, _message())

    assert GATE.main(["--stamp", str(path)]) == 2
    assert "refusing to stamp" in capsys.readouterr().err
    monkeypatch.setenv("PATH", "")
    assert GATE.main(["--stamp", str(path)]) == 2
    assert path.read_text(encoding="utf-8") == _message()


def test_an_invalid_message_is_refused_before_any_stamp(tmp_path: Path) -> None:
    """A message that breaks the trailer policy is refused and never stamped."""
    path = _message_file(tmp_path, "ci: missing trailers\n")

    assert GATE.main(["--stamp", str(path)]) == 1
    assert "Hooks-Verified" not in path.read_text(encoding="utf-8")


def test_the_repository_stamps_through_its_commit_msg_hook() -> None:
    """The repository's commit-msg hook entry runs the gate with --stamp."""
    config = (REPO_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")

    assert GATE.STAMP_MARKER in config


def test_an_unreadable_message_file_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A message file that cannot be read fails the hook."""
    assert GATE.main([str(tmp_path / "missing")]) == 2
    assert "cannot read commit message" in capsys.readouterr().err


def test_message_file_and_range_are_mutually_exclusive(tmp_path: Path) -> None:
    """A message file and a history range cannot be given together."""
    with pytest.raises(SystemExit):
        GATE.main([str(_message_file(tmp_path, _message())), "--range", "HEAD"])


def test_unknown_ranges_and_the_default_range_fail_closed_outside_this_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A range git cannot resolve, including the policy baseline in a foreign repo, is 2."""
    repo = _repo(tmp_path)
    _commit(repo, _message(), "only")

    assert GATE._audit_range("no-such-ref..HEAD", repo=repo) == 2
    assert "git rev-list failed" in capsys.readouterr().err
    monkeypatch.chdir(repo)
    assert GATE.main([]) == 2


def test_git_resolution_refuses_a_vanished_or_non_executable_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Environment failures between lookup and use: the gate finds no usable git."""
    plain = tmp_path / "git"
    plain.write_text("not a program", encoding="utf-8")
    plain.chmod(0o644)
    for candidate in (str(tmp_path / "vanished"), str(plain)):
        monkeypatch.setattr(GATE.shutil, "which", lambda _name, found=candidate: found)
        assert GATE._resolve_git() is None


def _audit(repo: Path, range_spec: str, trace: Path | None = None) -> tuple[int, str]:
    """Run the audit as the hooks run it; return its status and what it reports."""
    environment = dict(os.environ)
    if trace is not None:
        environment["GIT_TRACE"] = str(trace)
    done = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--range", range_spec],
        cwd=repo,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
    )
    return done.returncode, done.stdout + done.stderr


def test_a_commit_git_cannot_show_fails_the_audit_closed(tmp_path: Path) -> None:
    """A commit that the commit graph lists while its object is gone cannot be audited."""
    repo = _repo(tmp_path)
    baseline = _commit(repo, "historical baseline", "base")
    lost = _commit(repo, _message(), "lost")
    tip = _commit(repo, _message(), "tip")
    _git(repo, "commit-graph", "write", "--reachable")
    (repo / ".git" / "objects" / lost[:2] / lost[2:]).unlink()

    status, report = _audit(repo, f"{baseline}..{tip}")

    assert status == 2
    assert "failed:" in report and lost in report


def test_an_audit_of_an_empty_range_finds_nothing(tmp_path: Path) -> None:
    """A range without a commit is no failure and reads no other commit instead."""
    repo = _repo(tmp_path)
    _commit(repo, "ci: missing trailers", "only")

    status, report = _audit(repo, "HEAD..HEAD")

    assert status == 0
    assert "Audited 0 commit(s)" in report and "Violations: 0" in report


def test_a_longer_history_asks_git_no_more_often(tmp_path: Path) -> None:
    """The audit reads all commits together: its Git calls do not grow with the range."""
    repo = _repo(tmp_path)
    baseline = _commit(repo, "historical baseline", "base")
    commits = [_commit(repo, _message(), f"clean {number}") for number in range(9)]
    calls: list[int] = []
    for tip in (commits[0], commits[-1]):
        trace = tmp_path / f"trace-{tip}"
        assert _audit(repo, f"{baseline}..{tip}", trace)[0] == 0
        calls.append(trace.read_text(encoding="utf-8").count("trace: built-in: git"))

    assert calls[0] == calls[1] > 0


def test_the_hook_stamps_in_process_from_the_staged_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hook stamps the digest of the staged configuration it reads in process."""
    repo, _baseline = _stamping_repo(tmp_path)
    monkeypatch.chdir(repo)
    path = _message_file(tmp_path, _message())

    assert GATE.main(["--stamp", str(path)]) == 0
    digest = GATE.config_digest(STAMPING_CONFIG.encode())
    assert f"Hooks-Verified: pre-commit sha256:{digest}" in path.read_text(encoding="utf-8")


def _with_body(body: str, *, subject: str = "ci: enforce commit policy") -> str:
    """Return a valid message whose body is ``body``."""
    return f"{subject}\n\n{body}\n\nSeat: 23696\n{AUTHORSHIP}\n"


@pytest.mark.parametrize(
    "body",
    [
        "The opencode adapter and the Claude Code plugin keep their names in prose.",
        "Fixes CVE-2026-16221 and GHSA-g3hv-75wg-m249; digests stay SHA-256 and TLS 1.3.",
        "Ruff F401 and UP017 are lint rule codes, not planning codes.",
        "Published names INV-12, ML-DSA-65 and RFC 8032 stay in the message.",
        "The hub refuses an event whose sequence is not the next one.",
        "Released 2026-11-18; SYNAPSE_HOME and MAX_REQUEST_BYTES keep their meaning.",
        "The 2026-11-18 release reads SYN_INBOX_SOURCE once, at start.",
    ],
)
def test_hook_accepts_product_names_and_public_identifiers_in_the_body(
    tmp_path: Path, body: str
) -> None:
    assert GATE.main([str(_message_file(tmp_path, _with_body(body)))]) == 0


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("Co-Authored-By: Someone <someone@example.invalid>", "vendor-injected trailer"),
        ("Agent-Model: example", "vendor-injected trailer"),
        ("agent-model: example", "vendor-injected trailer"),
        ("co-authored-by: lower case form", "vendor-injected trailer"),
        ("Claude-Session: https://example.invalid/session", "vendor-injected trailer"),
        ("\N{ROBOT FACE} Generated with a tool", "vendor-injected trailer"),
        ("Reviewed by claude-5081.", "seat identifier in the message: claude-5081"),
        ("Asked codex-01a1824d.", "seat identifier in the message: codex-01a1824d"),
        ("See REVIEW_2026-10-31T085353Z for details.", "coordination record name"),
        ("Recorded in HANDOVER_2026-11-03T012903Z.", "coordination record name"),
        ("Recorded in HANDOVER_20261118T181923Z.", "HANDOVER_20261118T181923Z"),
        ("Answers ANSWER_20261118T191558Z_x.md.", "ANSWER_20261118T191558Z"),
        ("Per PROPOSAL_20261118T195300Z.", "PROPOSAL_20261118T195300Z"),
        ("From CALL_20261118T182707Z.", "CALL_20261118T182707Z"),
        ("See NOTE_2026-11-18.", "NOTE_2026-11-18"),
        ("Rows in LEDGER_20261118T194521Z.", "LEDGER_20261118T194521Z"),
        ("Counts in INVENTORY_20261118T195246Z.", "INVENTORY_20261118T195246Z"),
        ("As DESIGN_NOTE_20261118T193337Z says.", "DESIGN_NOTE_20261118T193337Z"),
        ("Evidence R20_2026-11-18T194715Z_X.json.", "R20_2026-11-18T194715Z"),
        ("Folder x/REVIEW_REQUEST_20261118T1200Z.", "REVIEW_REQUEST_20261118T1200Z"),
        ("Review: RIGOR CLEAR.", "internal reviewer name in the message: RIGOR"),
        ("Routed at hub 227079.", "hub event citation in the message: hub 227079"),
    ],
)
def test_hook_rejects_internal_identifiers_in_the_body(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], body: str, expected: str
) -> None:
    assert GATE.main([str(_message_file(tmp_path, _with_body(body)))]) == 1
    err = capsys.readouterr().err
    assert expected in err
    assert "private coordination records" in err


def test_hook_leaves_planning_codes_to_the_commit_review(tmp_path: Path) -> None:
    """Planning codes change with every programme, so the hook does not match them."""
    body = "Closes GPT6R2-13 and GWD-PERF; D5, GWM-12, U11 and CRR-02 stay open."
    message = _with_body(body, subject="feat(runtime): finish U11")

    assert GATE.body_violations(message) == []
    assert GATE.main([str(_message_file(tmp_path, message))]) == 0


def test_body_rule_leaves_its_own_trailers_alone() -> None:
    stamped = GATE.stamp_message(_message(), "a" * 16)

    assert GATE.body_violations(stamped) == []


def _commit_tool(repo: Path, content: str) -> None:
    """Stage one copy of the gate under its repository path."""
    target = repo / "tools" / "check_commit_trailers.py"
    target.parent.mkdir(exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", "tools/check_commit_trailers.py")


def test_history_audit_applies_the_body_rule_only_where_the_commit_carries_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """History from before the rule stays valid; a commit carrying the rule is checked."""
    repo = _repo(tmp_path)
    baseline = _commit(repo, "historical baseline", "base")
    _commit_tool(repo, "# a tool copy from before the body rule\n")
    old = _commit(repo, _with_body("Reviewed by claude-5081."), "old")
    _commit_tool(repo, f"# carries {GATE.BODY_POLICY_MARKER}\n")
    new = _commit(repo, _with_body("Reviewed by claude-5081."), "new")

    assert GATE._audit_range(f"{baseline}..{old}", repo=repo) == 0
    capsys.readouterr()
    assert GATE._audit_range(f"{old}..{new}", repo=repo) == 1
    output = capsys.readouterr().out
    assert new[:12] in output
    assert "agent seat identifier in the message: claude-5081" in output


def test_the_repository_tool_carries_the_body_rule_marker() -> None:
    assert GATE.BODY_POLICY_MARKER in TOOL_PATH.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "body",
    [
        "Recorded in HANDOVER_20261118T181923Z.",
        "Answers ANSWER_20261118T191558Z.",
        "As DESIGN_NOTE_20261118T193337Z says.",
    ],
)
def test_names_the_first_rule_missed_are_caught_only_by_the_current_rule(body: str) -> None:
    message = _with_body(body)

    assert GATE.body_violations(message, GATE.FIRST_BODY_TOKEN_RULES) == []
    assert GATE.body_violations(message) != []


def test_history_audit_applies_each_commit_its_own_rule_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A commit under the first rule keeps it; a commit under the current rule gets it."""
    repo = _repo(tmp_path)
    baseline = _commit(repo, "historical baseline", "base")
    _commit_tool(repo, f"# carries {GATE.FIRST_BODY_POLICY_MARKER}\n")
    first = _commit(repo, _with_body("Recorded in HANDOVER_20261118T181923Z."), "first")
    first_bad = _commit(repo, _with_body("Recorded in HANDOVER_2026-11-03T012903Z."), "bad")
    _commit_tool(
        repo,
        f"# carries {GATE.FIRST_BODY_POLICY_MARKER} and {GATE.BODY_POLICY_MARKER}\n",
    )
    current = _commit(repo, _with_body("Recorded in HANDOVER_20261118T181923Z."), "current")

    assert GATE._audit_range(f"{baseline}..{first}", repo=repo) == 0
    capsys.readouterr()
    assert GATE._audit_range(f"{first}..{first_bad}", repo=repo) == 1
    assert "HANDOVER_2026-11-03" in capsys.readouterr().out
    assert GATE._audit_range(f"{first_bad}..{current}", repo=repo) == 1
    output = capsys.readouterr().out
    assert current[:12] in output
    assert "coordination record name in the message: HANDOVER_20261118T181923Z" in output


def test_history_audit_applies_the_trailer_order_only_where_the_commit_carries_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """History closed before the locked order stays valid; a commit carrying it is checked."""
    late_line = f"ci: enforce commit policy\n\nSeat: 23696\n{AUTHORSHIP}\n\nlate line\n"
    repo = _repo(tmp_path)
    baseline = _commit(repo, "historical baseline", "base")
    older = _commit(repo, late_line, "older")
    _commit_tool(repo, f"# carries {GATE.TRAILER_ORDER_POLICY_MARKER}\n")
    current = _commit(repo, late_line, "current")

    assert GATE._audit_range(f"{baseline}..{older}", repo=repo) == 0
    capsys.readouterr()
    assert GATE._audit_range(f"{older}..{current}", repo=repo) == 1
    output = capsys.readouterr().out
    assert current[:12] in output
    assert "trailers must end the message as one contiguous paragraph" in output


def test_hook_applies_the_trailer_order_to_every_new_message(tmp_path: Path) -> None:
    """The commit-msg hook needs no marker: every new message gets the locked order."""
    message = f"ci: enforce commit policy\n\nSeat: 23696\n{AUTHORSHIP}\n\nlate line\n"
    assert GATE._message_violations(message) == []
    assert GATE.main([str(_message_file(tmp_path, message))]) == 1


@pytest.mark.parametrize(
    "message",
    [
        f"feat: single work item\n\nWork-Item: AGENTIC-42\nSeat: 23696\n{AUTHORSHIP}\n",
        f"feat: new code no ceiling\n\nWork-Item: ORDNT-1\nSeat: 23696\n{AUTHORSHIP}\n",
        f"feat: trailing space\n\nWork-Item: AGENTIC-42  \nSeat: 23696\n{AUTHORSHIP}\n",
        (
            "feat: multi work items with shard and stamp\n\n"
            "Work-Item: AGENTIC-42\n"
            "Work-Item: FOUNDRY-7/pack-01\n"
            "Hooks-Verified: pre-commit sha256:0123456789abcdef\n"
            "Seat: 23696\n"
            f"{AUTHORSHIP}\n"
        ),
    ],
)
def test_hook_accepts_locked_work_item_trailer_order(tmp_path: Path, message: str) -> None:
    assert GATE.main([str(_message_file(tmp_path, message))]) == 0


@pytest.mark.parametrize(
    "message",
    [
        f"feat: seat before work item\n\nSeat: 23696\nWork-Item: AGENTIC-42\n{AUTHORSHIP}\n",
        (
            "feat: stamp before work item\n\n"
            "Hooks-Verified: pre-commit sha256:0123456789abcdef\n"
            f"Work-Item: AGENTIC-42\nSeat: 23696\n{AUTHORSHIP}\n"
        ),
        (
            "feat: stamp after seat\n\nWork-Item: AGENTIC-42\nSeat: 23696\n"
            f"Hooks-Verified: pre-commit sha256:0123456789abcdef\n{AUTHORSHIP}\n"
        ),
        (
            "feat: split by prose\n\nWork-Item: AGENTIC-1\nprose\n"
            f"Work-Item: AGENTIC-2\nSeat: 23696\n{AUTHORSHIP}\n"
        ),
        f"feat: split by blank line\n\nWork-Item: AGENTIC-1\n\nSeat: 23696\n{AUTHORSHIP}\n",
        f"feat: indented work item\n\n  Work-Item: AGENTIC-1\nSeat: 23696\n{AUTHORSHIP}\n",
        f"feat: double space work item\n\nWork-Item:  AGENTIC-1\nSeat: 23696\n{AUTHORSHIP}\n",
        f"feat: lowercase work item\n\nwork-item: BOGUS-0\nSeat: 23696\n{AUTHORSHIP}\n",
        (
            "feat: lowercase stamp\n\n"
            f"hooks-verified: pre-commit sha256:0123456789abcdef\nSeat: 23696\n{AUTHORSHIP}\n"
        ),
        f"feat: short ns\n\nWork-Item: A-1\nSeat: 23696\n{AUTHORSHIP}\n",
        f"feat: long ns\n\nWork-Item: ABCDEFGHI-1\nSeat: 23696\n{AUTHORSHIP}\n",
        f"feat: digit ns\n\nWork-Item: AB1-1\nSeat: 23696\n{AUTHORSHIP}\n",
        f"feat: zero num\n\nWork-Item: AGENTIC-0\nSeat: 23696\n{AUTHORSHIP}\n",
        f"feat: internal reviewer code\n\nWork-Item: RIGOR-5\nSeat: 23696\n{AUTHORSHIP}\n",
        f"feat: trailing prose baseline\n\nSeat: 23696\n{AUTHORSHIP}\nextra\n",
        f"feat: blank between seat and authorship\n\nSeat: 23696\n\n{AUTHORSHIP}\n",
    ],
)
def test_hook_rejects_invalid_work_item_order_grammar_and_contiguity(
    tmp_path: Path, message: str
) -> None:
    assert GATE.main([str(_message_file(tmp_path, message))]) == 1


@pytest.mark.parametrize(
    "message",
    [
        _message(),
        f"feat: blank between seat and authorship\n\nSeat: 23696\n\n{AUTHORSHIP}\n",
        f"feat: one work item\n\nWork-Item: AGENTIC-42\nSeat: 23696\n{AUTHORSHIP}\n",
    ],
)
def test_the_hook_never_stamps_a_message_the_audit_refuses(message: str) -> None:
    """Whatever the commit-msg hook accepts, its stamped form passes the locked order too."""
    accepted = not GATE._message_violations(message) and not GATE.locked_trailer_violations(message)
    stamped = GATE.stamp_message(message, "0123456789abcdef")
    if accepted:
        assert GATE.locked_trailer_violations(stamped) == []
    else:
        assert GATE.locked_trailer_violations(message) != []


def test_stamp_message_inserts_between_work_item_and_seat() -> None:
    msg = f"feat: stamped\n\nWork-Item: ORDNT-10\nSeat: 23696\n{AUTHORSHIP}\n"
    stamped = GATE.stamp_message(msg, "0123456789abcdef")
    assert stamped.splitlines()[-4:] == [
        "Work-Item: ORDNT-10",
        "Hooks-Verified: pre-commit sha256:0123456789abcdef",
        "Seat: 23696",
        AUTHORSHIP,
    ]


@pytest.mark.parametrize(
    "subject",
    [
        *(f"{kind}: change the gate" for kind in GATE.CONVENTIONAL_TYPES),
        "feat(cli): add a command",
        "fix(core/tools): keep the slash scope",
        "build(v0.99.x): keep the dotted scope",
        "feat!: break the wire format",
        "refactor(api)!: rename a public function",
    ],
)
def test_conventional_commits_subjects_are_accepted(tmp_path: Path, subject: str) -> None:
    message = _message(subject=subject)
    assert GATE.subject_violations(message) == []
    assert GATE.main([str(_message_file(tmp_path, message))]) == 0


@pytest.mark.parametrize(
    ("subject", "expected"),
    [
        ("fix the gate", "not a Conventional Commits header"),
        ("fix:", "not a Conventional Commits header"),
        ("fix:  two spaces", "not a Conventional Commits header"),
        ("fix(): empty scope", "not a Conventional Commits header"),
        ("fix(API): upper-case scope", "not a Conventional Commits header"),
        ("Fix: upper-case type", "not a Conventional Commits header"),
        ("Merge branch 'feature' into main", "not a Conventional Commits header"),
        ('Revert "fix: the gate"', "not a Conventional Commits header"),
        ("feature: an unknown type", "unknown Conventional Commits type 'feature'"),
        ("fix: ends with a full stop.", "ends with a full stop"),
    ],
    ids=[
        "no-colon",
        "empty",
        "leading-space",
        "empty-scope",
        "upper-scope",
        "upper-type",
        "merge",
        "git-revert",
        "unknown-type",
        "full-stop",
    ],
)
def test_other_subjects_are_refused_by_the_hook(
    tmp_path: Path, subject: str, expected: str, capsys: pytest.CaptureFixture[str]
) -> None:
    message = _message(subject=subject)
    violations = GATE.subject_violations(message)
    assert len(violations) == 1 and expected in violations[0]
    assert GATE.main([str(_message_file(tmp_path, message))]) == 1
    assert expected in capsys.readouterr().err


def test_history_audit_applies_the_subject_rule_only_where_the_commit_carries_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Subjects published before the rule stay valid; a commit carrying the rule is checked."""
    repo = _repo(tmp_path)
    baseline = _commit(repo, "historical baseline", "base")
    _commit_tool(repo, "# a tool copy from before the subject rule\n")
    older = _commit(repo, _message(subject="Tighten the gate"), "older")
    _commit_tool(repo, f"# carries {GATE.SUBJECT_POLICY_MARKER}\n")
    current = _commit(repo, _message(subject="Tighten the gate"), "current")

    assert GATE._audit_range(f"{baseline}..{older}", repo=repo) == 0
    capsys.readouterr()
    assert GATE._audit_range(f"{older}..{current}", repo=repo) == 1
    output = capsys.readouterr().out
    assert current[:12] in output
    assert "not a Conventional Commits header" in output


def test_the_repository_tool_carries_the_subject_rule_marker() -> None:
    assert GATE.SUBJECT_POLICY_MARKER in TOOL_PATH.read_text(encoding="utf-8")
