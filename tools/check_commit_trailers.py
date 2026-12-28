#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — forward-only commit-message policy
"""Enforce seat, authorship, subject and hook-use rules on new commits.

With a message-file argument, this module is the local ``commit-msg`` hook.
Without one, it audits every commit after the policy baseline. CI may pass an
event-specific revision range with ``--range``. Published history before the
baseline is immutable and deliberately outside this forward-only gate.

Hook use is enforced as well. Run with ``--stamp``, the ``commit-msg`` hook
writes ``Hooks-Verified: pre-commit sha256:<16 hex>`` above the ``Seat:``
trailer: a digest of the staged ``.pre-commit-config.yaml``. Git runs
``commit-msg`` only after every ``pre-commit`` hook has passed, so the stamp
shows that the hooks ran. The audit requires the stamp, matching that
commit's own hook configuration, on every commit whose configuration already
contains this rule. A commit made with ``--no-verify``, ``git commit-tree`` or
from a worktree without installed hooks has no stamp and is refused before
push and in CI. Whoever types a stamp by hand can defeat this; it stops
accidental bypass, not a determined forger.

A message may name the work items it serves in ``Work-Item: <NS>-<N>[/<shard>]``
trailers. The closing trailers form one paragraph that ends the message, in
the order ``Work-Item:`` lines, the optional stamp, ``Seat:``, then the
authorship line.

The subject is a Conventional Commits header, ``<type>[(<scope>)][!]: <description>``.
The type is one of :data:`CONVENTIONAL_TYPES`, the scope is lower case, and the
description neither starts with a space nor ends with a full stop. A revert is
``revert: …``; Git's default ``Revert "…"`` subject is refused.

A commit message is a public surface, so its body is checked as well. It may
not carry an attribution trailer that a vendor tool injects, an agent seat
identifier, a coordination record name or a hub event citation. A record name
is any capitalised record prefix (``HANDOVER``, ``ANSWER``, ``DESIGN_NOTE``,
``R20`` and so on) joined by ``_`` to a dated stamp, in either the dashed
(``2026-11-18``) or the compact (``20261118T181923Z``) form. Review
provenance belongs in the private coordination records. Planning codes are not
matched: their set changes with every programme, so keeping them out of public
messages is left to the commit rules and the review before each commit.
Product names in prose (for example an integration's name) stay allowed. The
hook applies the current rule to every new message. The history audit applies
to each commit the rule versions that its own copy of this tool carries, and no
body or trailer-order rule when the copy carries none, so history published
under an earlier rule stays valid.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

POLICY_BASELINE = "d668a54628d974d62eed44801c65573539e302da"
DEFAULT_AUDIT_RANGE = f"{POLICY_BASELINE}..HEAD"
REQUIRED_AUTHORSHIP_LINE = "Authored by Anulum Fortis & Arcane Sapience (protoscience@anulum.li)"
HISTORY_EXEMPTIONS = {
    "872ac28c56280f959c13f804e1b8d8a08dda9406": (
        "published with literal escaped newlines joining otherwise present trailers"
    ),
    # Dependabot pull requests are landed with GitHub's squash-merge, whose commit
    # is authored by dependabot[bot] and cannot carry the seat/authorship trailer.
    # These three are already published on main and are not amendable post-merge.
    "140653aace9e626edc09476f9612c227979414c7": (
        "dependabot squash-merge (#43 cockpit-minor-patch), authored by dependabot[bot]"
    ),
    "95645ad968e44650d4874a27cdd2e8399ca2b8f2": (
        "dependabot squash-merge (#45 actions/setup-node), authored by dependabot[bot]"
    ),
    "e86aa7bd728db5986df68d50bb359928c134fed1": (
        "dependabot squash-merge (#46 github-app-minor-patch), authored by dependabot[bot]"
    ),
    "ef7c1938799debc2815cd7bd1c324b8f6f3c0250": (
        "dependabot squash-merge (#47 actions/setup-python), authored by dependabot[bot]"
    ),
    "5d3803154a8abe5a335997d5be8e173fb99b22b9": (
        "dependabot squash-merge (#48 fast-uri 3.1.4, CVE-2026-16221), authored by dependabot[bot]"
    ),
    "46928a4fcc0b3bde92b8fa730ba2ba17de722de0": (
        "dependabot squash-merge (#50 cockpit-minor-patch), authored by dependabot[bot]"
    ),
    "c5ff0ec0d5f471335814e6549e92759a820f7b23": (
        "dependabot squash-merge (#52 actions-minor-patch), authored by dependabot[bot]"
    ),
    "cea5ef2a7ca947471ff5300ef0d1a72686833662": (
        "dependabot squash-merge (#53 github-app-minor-patch), authored by dependabot[bot]"
    ),
    # The Core 0.99.80 release preparation was committed in a clone of GitHub main
    # (canonical main held unreleased local commits), so the commit-msg hook did not
    # stamp it, and its body named a seat; main is never rewritten.
    "bbb5bbd4fb05336859eb2860a61be80c96837e2f": (
        "release preparation committed outside canonical: no hooks stamp, a seat named"
    ),
    # Published before the seat rule named this vendor; main is never rewritten.
    "3ecbbdbb97d87cf79ec9c8717b6ddd68c308c23b": "published with a vendor-named Seat trailer",
    "80d831a8245dce6235b11d96d1386d7648aa0295": "published with a vendor-named Seat trailer",
    "3180c1ff0f08c9ca1a966f2477e798cca7f81bc4": "published with a vendor-named Seat trailer",
}
SEAT_PREFIX_RE = re.compile(r"^\s*Seat:")
SEAT_TRAILER_RE = re.compile(r"^Seat:\s+([A-Za-z0-9][A-Za-z0-9_-]{0,63})\s*$")
# A seat suffix may not be a vendor name or start with one followed by "-".
FORBIDDEN_SEAT_VENDORS = (
    "claude",
    "codex",
    "gemini",
    "grok",
    "kimi",
    "openai",
    "anthropic",
    "google",
    "qwen",
    "llama",
)
CONFIG_PATH = ".pre-commit-config.yaml"
STAMP_MARKER = "check_commit_trailers.py --stamp"
STAMP_PREFIX_RE = re.compile(r"^\s*hooks-verified\s*:", re.IGNORECASE)
STAMP_RE = re.compile(r"^Hooks-Verified: pre-commit sha256:([0-9a-f]{16})$")
WORK_ITEM_PREFIX_RE = re.compile(r"^\s*work-item\s*:", re.IGNORECASE)
WORK_ITEM_TRAILER_RE = re.compile(
    r"^Work-Item: (?P<ns>[A-Z]{2,8})-(?P<num>[1-9][0-9]*)(?:/[A-Za-z0-9._-]+)?$"
)
FORBIDDEN_SUBJECT_WORDS = (
    "elite",
    "superior",
    "etalon",
    "comprehensive",
    "robust",
    "leveraging",
    "world-class",
    "best-in-class",
)
FORBIDDEN_SUBJECT_RE = re.compile(
    r"\b(" + "|".join(re.escape(word) for word in FORBIDDEN_SUBJECT_WORDS) + r")\b",
    re.IGNORECASE,
)
TOOL_PATH = "tools/check_commit_trailers.py"
# The audit applies to a commit the body rules whose marker text that commit's
# own copy of this tool contains: the current marker first, then the first one.
BODY_POLICY_MARKER = "commit-body-policy-v2"
FIRST_BODY_POLICY_MARKER = "commit-body-policy-v1"
# The audit applies the ``Work-Item:`` grammar and the locked closing trailer
# order to a commit only when that commit's own copy of this tool carries this
# marker, so history published before the rule keeps its old closing lines.
TRAILER_ORDER_POLICY_MARKER = "commit-trailer-order-v1"
# The audit applies the Conventional Commits subject rule to a commit only when
# that commit's own copy of this tool carries this marker.
SUBJECT_POLICY_MARKER = "commit-subject-policy-v1"
CONVENTIONAL_TYPES = (
    "bench",
    "build",
    "chore",
    "ci",
    "docs",
    "feat",
    "fix",
    "perf",
    "refactor",
    "release",
    "revert",
    "style",
    "test",
)
CONVENTIONAL_SUBJECT_RE = re.compile(
    r"^(?P<type>[a-z]+)(?:\((?P<scope>[a-z0-9][a-z0-9._/-]*)\))?!?: (?P<description>\S.*)$"
)
INJECTED_TRAILER_RE = re.compile(
    r"^\s*(Co-Authored-By|Claude-Session|Signed-Off-By-Agent|Agent-Model|Generated with \[?Claude"
    r"|\N{ROBOT FACE} Generated with)",
    re.IGNORECASE,
)
SEAT_IDENTIFIER_RULE = (
    "agent seat identifier",
    re.compile(r"\b(?:claude|codex|grok|gemini|kimi|qwen|llama)-[0-9a-f]{4,}\b", re.I),
)
REVIEWER_NAME_RULE = ("internal reviewer name", re.compile(r"\bRIGOR\b"))
HUB_CITATION_RULE = ("hub event citation", re.compile(r"\b(?:hub|event|seq)\s+#?\d{5,}\b", re.I))
# The rules under the first marker: eight record prefixes with a dashed date only.
FIRST_BODY_TOKEN_RULES = (
    SEAT_IDENTIFIER_RULE,
    (
        "coordination record name",
        re.compile(
            r"\b(?:REVIEW|REQUEST|HANDOVER|INCIDENT|DECISION|SESSION|BROADCAST|DESIGN)"
            r"_\d{4}-\d{2}-\d{2}"
        ),
    ),
    REVIEWER_NAME_RULE,
    HUB_CITATION_RULE,
)
# The current rules: any capitalised record prefix, one or more segments joined by
# "_", then "_" and a dashed date or a compact stamp. The prefix set is open, so it
# is matched by shape instead of by a list that would fall behind the records.
BODY_TOKEN_RULES = (
    SEAT_IDENTIFIER_RULE,
    (
        "coordination record name",
        re.compile(
            r"(?<![A-Za-z0-9])[A-Z][A-Z0-9]*(?:_[A-Z][A-Z0-9]*)*"
            r"_(?:\d{4}-\d{2}-\d{2}(?:T\d{4,6}Z?)?|\d{8}T\d{4,6}Z?)"
        ),
    ),
    REVIEWER_NAME_RULE,
    HUB_CITATION_RULE,
)


def _subject(message: str) -> str:
    """Return the first non-empty commit-message line."""
    return next((line.strip() for line in message.splitlines() if line.strip()), "")


def _stamp_shape_violations(lines: list[str]) -> list[str]:
    """Return why a message's hooks stamp, if any, is malformed or repeated."""
    stamps = [line.rstrip() for line in lines if STAMP_PREFIX_RE.match(line)]
    if len(stamps) > 1:
        return ["expected at most one `Hooks-Verified:` stamp"]
    if stamps and STAMP_RE.fullmatch(stamps[0]) is None:
        return ["malformed `Hooks-Verified:` stamp"]
    return []


def _work_item_violations(lines: list[str]) -> list[str]:
    """Return why any ``Work-Item:`` trailer violates UWG v0.4 syntax."""
    violations: list[str] = []
    for line in lines:
        if not WORK_ITEM_PREFIX_RE.match(line):
            continue
        if WORK_ITEM_TRAILER_RE.fullmatch(line.rstrip()) is None:
            violations.append(f"malformed `Work-Item:` trailer: '{line.strip()}'")
    return violations


def _trailer_order_violations(
    lines: list[str],
    authorship_indices: list[int],
    seat_indices: list[int],
) -> list[str]:
    """Return why trailers violate the locked contiguous closing order."""
    stamp_indices = [index for index, line in enumerate(lines) if STAMP_PREFIX_RE.match(line)]
    work_indices = [index for index, line in enumerate(lines) if WORK_ITEM_PREFIX_RE.match(line)]
    if len(authorship_indices) != 1 or len(seat_indices) != 1 or len(stamp_indices) > 1:
        return []
    non_empty = [index for index, line in enumerate(lines) if line.strip()]
    expected_tail = [*work_indices, *stamp_indices, seat_indices[0], authorship_indices[0]]
    contiguous = expected_tail == list(
        range(expected_tail[0], expected_tail[0] + len(expected_tail))
    )
    if non_empty[-len(expected_tail) :] != expected_tail or not contiguous:
        return [
            "trailers must end the message as one contiguous paragraph in order: "
            "`Work-Item:`* -> `Hooks-Verified:`? -> `Seat:` -> authorship"
        ]
    return []


def _message_violations(message: str) -> list[str]:
    """Return every policy violation in one commit message."""
    lines = message.splitlines()
    violations: list[str] = []

    authorship_indices = [
        index for index, line in enumerate(lines) if line.strip() == REQUIRED_AUTHORSHIP_LINE
    ]
    if len(authorship_indices) != 1:
        violations.append(f"expected exactly one `{REQUIRED_AUTHORSHIP_LINE}` line")

    seat_indices = [index for index, line in enumerate(lines) if SEAT_PREFIX_RE.match(line)]
    if len(seat_indices) != 1:
        violations.append("expected exactly one `Seat: <seat-suffix>` trailer")

    if len(seat_indices) == 1:
        seat_line = lines[seat_indices[0]].strip()
        match = SEAT_TRAILER_RE.fullmatch(seat_line)
        if match is None:
            violations.append("invalid vendor-neutral `Seat: <seat-suffix>` trailer")
        elif _vendor_seat(match.group(1)):
            violations.append("vendor-named `Seat:` trailer is forbidden")

    if len(authorship_indices) == 1 and len(seat_indices) == 1:
        seat_index = seat_indices[0]
        authorship_index = authorship_indices[0]
        between = lines[seat_index + 1 : authorship_index]
        if seat_index >= authorship_index or any(line.strip() for line in between):
            violations.append("`Seat:` must immediately precede the authorship line")

    violations += _stamp_shape_violations(lines)

    forbidden = list(
        dict.fromkeys(
            match.group(1).lower() for match in FORBIDDEN_SUBJECT_RE.finditer(_subject(message))
        )
    )
    if forbidden:
        violations.append(f"forbidden subject word(s): {', '.join(forbidden)}")
    return violations


def subject_violations(message: str) -> list[str]:
    """Return why the subject is not a Conventional Commits header of an allowed type."""
    subject = _subject(message)
    match = CONVENTIONAL_SUBJECT_RE.fullmatch(subject)
    if match is None:
        return [
            "subject is not a Conventional Commits header "
            f"`<type>[(<scope>)][!]: <description>`: '{subject}'"
        ]
    violations: list[str] = []
    if match.group("type") not in CONVENTIONAL_TYPES:
        violations.append(f"unknown Conventional Commits type '{match.group('type')}'")
    if subject.endswith("."):
        violations.append("the subject description ends with a full stop")
    return violations


def locked_trailer_violations(message: str) -> list[str]:
    """Return why ``Work-Item:`` trailers or the closing trailer order break the locked rule."""
    lines = message.splitlines()
    authorship_indices = [
        index for index, line in enumerate(lines) if line.strip() == REQUIRED_AUTHORSHIP_LINE
    ]
    seat_indices = [index for index, line in enumerate(lines) if SEAT_PREFIX_RE.match(line)]
    return _work_item_violations(lines) + _trailer_order_violations(
        lines, authorship_indices, seat_indices
    )


_VENDOR_SEAT_RE = re.compile(
    "(?<![a-z0-9])(?:"
    + "|".join(re.escape(name) for name in FORBIDDEN_SEAT_VENDORS)
    + ")(?![a-z0-9])",
    re.I,
)


def _vendor_seat(seat: str) -> bool:
    """Return whether a seat suffix names a vendor, including after ``_`` or ``-``."""
    return _VENDOR_SEAT_RE.search(seat) is not None


def body_violations(
    message: str,
    rules: tuple[tuple[str, re.Pattern[str]], ...] = BODY_TOKEN_RULES,
) -> list[str]:
    """Return why a message body exposes injected trailers or internal identifiers.

    The ``Seat:``, authorship and ``Hooks-Verified:`` trailers are checked by
    their own rules and are skipped here. ``rules`` are the identifier rules of
    one policy version; the current ones by default.
    """
    lines = [
        line
        for line in message.splitlines()
        if not SEAT_PREFIX_RE.match(line)
        and not STAMP_PREFIX_RE.match(line)
        and line.strip() != REQUIRED_AUTHORSHIP_LINE
    ]
    violations: list[str] = []
    injected = list(
        dict.fromkeys(
            match.group(1) for line in lines if (match := INJECTED_TRAILER_RE.match(line))
        )
    )
    if injected:
        violations.append(f"vendor-injected trailer is forbidden: {', '.join(injected)}")
    text = "\n".join(lines)
    for label, pattern in rules:
        found = list(dict.fromkeys(match.group(0) for match in pattern.finditer(text)))
        if found:
            violations.append(f"{label} in the message: {', '.join(found)}")
    return violations


def config_digest(config: bytes) -> str:
    """Return the 16-hex digest a stamp carries for one hook configuration."""
    return hashlib.sha256(config).hexdigest()[:16]


def stamp_message(message: str, digest: str) -> str:
    """Return ``message`` with exactly one hooks stamp directly above ``Seat:``.

    Any earlier stamp, for example from an amended message, is replaced.
    """
    lines = [line for line in message.splitlines() if not STAMP_PREFIX_RE.match(line)]
    seat = next(index for index, line in enumerate(lines) if SEAT_PREFIX_RE.match(line))
    lines.insert(seat, f"Hooks-Verified: pre-commit sha256:{digest}")
    return "\n".join(lines) + "\n"


def _staged_config() -> bytes | None:
    """Return the staged hook configuration, or ``None`` when it cannot be read."""
    git = _resolve_git()
    if git is None:
        return None
    result = subprocess.run([git, "show", f":{CONFIG_PATH}"], check=False, capture_output=True)
    return result.stdout if result.returncode == 0 else None


def _check_message_file(path: Path, *, stamp: bool = False) -> int:
    """Validate one pending commit-message file and, with ``stamp``, stamp it."""
    try:
        message = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"cannot read commit message {path}: {exc}", file=sys.stderr)
        return 2
    violations = (
        _message_violations(message)
        + subject_violations(message)
        + locked_trailer_violations(message)
        + body_violations(message)
    )
    if not violations:
        if not stamp:
            return 0
        config = _staged_config()
        if config is None:
            print(f"cannot read the staged {CONFIG_PATH}; refusing to stamp", file=sys.stderr)
            return 2
        path.write_text(stamp_message(message, config_digest(config)), encoding="utf-8")
        return 0
    print("Commit message rejected:", file=sys.stderr)
    for violation in violations:
        print(f"  - {violation}", file=sys.stderr)
    print(
        "Use one vendor-neutral Synapse seat suffix, then the exact authorship line.",
        file=sys.stderr,
    )
    print(
        "Keep seat, review and planning identifiers in the private coordination records.",
        file=sys.stderr,
    )
    return 1


def _resolve_git() -> str | None:
    """Return a verified absolute Git executable path."""
    candidate = shutil.which("git")
    if candidate is None:
        return None
    try:
        resolved = Path(candidate).resolve(strict=True)
    except (OSError, ValueError):
        return None
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        return None
    return str(resolved)


def _run_git(git: str, repo: Path, *args: str, feed: str = "") -> bytes:
    """Return what one non-shell Git command prints, or raise when it fails."""
    return subprocess.run(
        [git, "-C", str(repo), *args],
        check=True,
        capture_output=True,
        input=feed.encode(),
    ).stdout


def _messages(git: str, root: Path, commits: list[str]) -> dict[str, str]:
    """Return the message of every commit, read with one Git command."""
    if not commits:
        return {}
    shown = _run_git(
        git,
        root,
        "log",
        "--stdin",
        "--no-walk=unsorted",
        "--no-show-signature",
        "-z",
        "--format=%B",
        feed="\n".join(commits),
    )
    return dict(zip(commits, shown.decode().split("\0")[:-1], strict=True))


def _versions(git: str, root: Path, commits: list[str], path: str) -> dict[str, bytes]:
    """Return the content of ``path`` in each commit that has it.

    Most commits share one version of a file, so Git is asked once for each version.
    """
    found = _run_git(
        git,
        root,
        "cat-file",
        "--batch-check=%(objectname) %(objecttype)",
        feed="".join(f"{commit}:{path}\n" for commit in commits),
    )
    lines = zip(commits, found.decode().splitlines(), strict=True)
    blobs = {commit: line.split()[0] for commit, line in lines if line.endswith(" blob")}
    contents = {blob: _run_git(git, root, "cat-file", "blob", blob) for blob in set(blobs.values())}
    return {commit: contents[blob] for commit, blob in blobs.items()}


def _stamp_violations(config: bytes | None, message: str) -> list[str]:
    """Return why a commit lacks a valid hooks stamp, when its configuration needs one."""
    if config is None or STAMP_MARKER.encode() not in config:
        return []
    stamps = [
        match.group(1)
        for line in message.splitlines()
        if (match := STAMP_RE.fullmatch(line.strip())) is not None
    ]
    if not stamps:
        return ["no `Hooks-Verified:` stamp: the commit was made without the pre-commit hooks"]
    if stamps[0] != config_digest(config):
        return ["`Hooks-Verified:` stamp does not match this commit's hook configuration"]
    return []


def _versioned_policy_violations(tool: bytes | None, message: str) -> list[str]:
    """Return subject, body and trailer-order violations under a commit's own tool copy."""
    if tool is None:
        return []
    violations: list[str] = []
    if SUBJECT_POLICY_MARKER.encode() in tool:
        violations += subject_violations(message)
    if TRAILER_ORDER_POLICY_MARKER.encode() in tool:
        violations += locked_trailer_violations(message)
    if BODY_POLICY_MARKER.encode() in tool:
        violations += body_violations(message)
    elif FIRST_BODY_POLICY_MARKER.encode() in tool:
        violations += body_violations(message, FIRST_BODY_TOKEN_RULES)
    return violations


def _violations(git: str, root: Path, commits: list[str]) -> list[str]:
    """Return one line for every commit that breaks the policy of its own time."""
    configs = _versions(git, root, commits, CONFIG_PATH)
    tools = _versions(git, root, commits, TOOL_PATH)
    failures: list[str] = []
    for commit, message in _messages(git, root, commits).items():
        violations = _message_violations(message)
        violations += _stamp_violations(configs.get(commit), message)
        violations += _versioned_policy_violations(tools.get(commit), message)
        if violations:
            failures.append(f"{commit[:12]}: {'; '.join(violations)}")
    return failures


def _audit_range(range_spec: str, *, repo: Path | None = None) -> int:
    """Audit commit messages in ``range_spec`` and return a CLI status code."""
    git = _resolve_git()
    if git is None:
        print("git executable unavailable", file=sys.stderr)
        return 2
    root = Path.cwd() if repo is None else repo
    try:
        commits = _run_git(git, root, "rev-list", "--reverse", range_spec).decode().splitlines()
        exemptions = [
            f"{commit[:12]}: {HISTORY_EXEMPTIONS[commit]}"
            for commit in commits
            if commit in HISTORY_EXEMPTIONS
        ]
        audited = [commit for commit in commits if commit not in HISTORY_EXEMPTIONS]
        failures = _violations(git, root, audited)
    except subprocess.CalledProcessError as error:
        detail = error.stderr.decode(errors="replace").strip()
        print(f"git {error.cmd[3]} failed: {detail}", file=sys.stderr)
        return 2

    print(f"Audited {len(commits)} commit(s) in {range_spec}")
    print(f"Explicit history exemptions: {len(exemptions)}")
    for exemption in exemptions:
        print(f"  - {exemption}")
    print(f"Violations: {len(failures)}")
    for failure in failures:
        print(f"  - {failure}")
    return 1 if failures else 0


def _parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("message_file", nargs="?", type=Path)
    parser.add_argument("--range", dest="range_spec")
    parser.add_argument(
        "--stamp", action="store_true", help="commit-msg hook: stamp a valid message"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the commit-message hook or history audit."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.message_file is not None and args.range_spec is not None:
        parser.error("message_file and --range are mutually exclusive")
    if args.stamp and args.message_file is None:
        parser.error("--stamp needs a message_file")
    if args.message_file is not None:
        return _check_message_file(args.message_file, stamp=args.stamp)
    return _audit_range(args.range_spec or DEFAULT_AUDIT_RANGE)


if __name__ == "__main__":
    raise SystemExit(main())
