# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — seat-level source provenance
"""Build an offline provenance statement from commits and review digests.

The statement names a seat suffix, never a vendor or a model. A commit with no
seat trailer is unattributed. Reviews are stored only as digests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from synapse_channel.core import process_launch

_GIT_TIMEOUT_SECONDS = 60.0
"""Longest wait for one read-only git command."""


def _run_captured(
    argv: Sequence[str], *, capture_output: bool, text: Literal[True], check: bool
) -> process_launch.CompletedProcess[str]:
    """Run one fixed git command through the audited launcher, with closed input."""
    stream = process_launch.PIPE if capture_output else process_launch.INHERIT
    return process_launch.run(
        argv,
        timeout=_GIT_TIMEOUT_SECONDS,
        text=text,
        check=check,
        stdout=stream,
        stderr=stream,
    )


DEFAULT_COMMAND_RUNNER = _run_captured
"""The command runner; tests replace it to inject git outcomes."""

_VENDORS = (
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
_SEAT_RE = re.compile(r"^Seat:\s+([A-Za-z0-9][A-Za-z0-9_-]{0,63})\s*$")
_STAMP_RE = re.compile(r"^Hooks-Verified: pre-commit sha256:([0-9a-f]{16})$")
_HEX_REVIEW = re.compile(r"[0-9a-f]{64}")
_VENDOR_RE = re.compile(
    "(?<![a-z0-9])(?:" + "|".join(re.escape(name) for name in _VENDORS) + ")(?![a-z0-9])",
    re.I,
)
_HUB_RE = re.compile(r"\b(?:hub|event|seq)\s+#?\d{5,}\b", re.I)


def _git(repo: Path, *args: str) -> tuple[int, str, str]:
    """Run one git command in ``repo`` and return its code and text."""
    resolved = shutil.which("git")
    if resolved is None:
        raise RuntimeError("git is not available")
    completed = DEFAULT_COMMAND_RUNNER(
        [resolved, "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    return completed.returncode, stdout, stderr


def _revisions(repo: Path, revision: str, base: str | None) -> list[str]:
    """Return the commits to record, oldest first."""
    if base is None:
        code, out, err = _git(repo, "rev-parse", "--verify", f"{revision}^{{commit}}")
        if code != 0:
            raise RuntimeError(err.strip() or "the revision is not a commit")
        return [out.strip()]
    code, out, err = _git(repo, "rev-list", "--reverse", f"{base}..{revision}")
    if code != 0:
        raise RuntimeError(err.strip() or "the revision range is not valid")
    return [line for line in out.splitlines() if line]


def _seat_line(message: str) -> str | None:
    """Return the seat suffix written on the message, if it has one."""
    for line in message.splitlines():
        match = _SEAT_RE.fullmatch(line.strip())
        if match is not None:
            return match.group(1)
    return None


def _neutral_seat(seat: str) -> str:
    """Return a vendor-neutral suffix, or unattributed when none remains."""
    if _VENDOR_RE.search(seat) is None:
        return seat
    lowered = seat.lower()
    for name in _VENDORS:
        for separator in ("-", "_"):
            prefix = f"{name}{separator}"
            if not lowered.startswith(prefix):
                continue
            suffix = seat[len(prefix) :]
            if suffix and _VENDOR_RE.search(suffix) is None:
                return suffix
            return "unattributed"
    return "unattributed"


def _stamp(message: str) -> str | None:
    """Return the hook stamp digest, if the message carries one."""
    for line in message.splitlines():
        match = _STAMP_RE.fullmatch(line.strip())
        if match is not None:
            return match.group(1)
    return None


def _public_author(author: str) -> str:
    """Return the author, or its digest when the name is not publishable."""
    if _VENDOR_RE.search(author) is None:
        return author
    return hashlib.sha256(author.encode()).hexdigest()


def _record(repo: Path, commit: str) -> dict[str, object]:
    """Return one commit's public provenance record."""
    code, out, err = _git(
        repo,
        "log",
        "-1",
        "--format=%H%x00%T%x00%an%x00%B",
        commit,
    )
    if code != 0:
        raise RuntimeError(err.strip() or "the commit could not be read")
    digest, tree, author, message = out.split("\x00", 3)
    found = _seat_line(message)
    if found is None:
        seat = "unattributed"
    else:
        seat = _neutral_seat(found)
    return {
        "commit": digest.strip(),
        "tree": tree.strip(),
        "author": _public_author(author.strip()),
        "seat": seat,
        "hooks_verified_sha256": _stamp(message),
    }


def _reviews(digests: Sequence[str]) -> tuple[str, ...]:
    """Return unique review digests, refusing anything that is not one."""
    cleaned: list[str] = []
    for digest in digests:
        if _HEX_REVIEW.fullmatch(digest) is None:
            raise ValueError("a review digest must be 64 lowercase hex characters")
        cleaned.append(digest)
    return tuple(sorted(set(cleaned)))


def _assert_public(document: dict[str, object]) -> None:
    """Refuse a statement that names a vendor, a path, or a hub sequence."""
    text = json.dumps(document)
    if ".coordination/" in text:
        raise ValueError("the statement names a coordination path")
    if _VENDOR_RE.search(text) is not None:
        raise ValueError("the statement names a vendor or a model")
    if _HUB_RE.search(text) is not None:
        raise ValueError("the statement cites a hub sequence")


def build_statement(
    repo: Path,
    *,
    revision: str = "HEAD",
    base: str | None = None,
    review_digests: Sequence[str] = (),
) -> dict[str, object]:
    """Return the in-toto statement for ``revision`` and the review digests.

    Parameters
    ----------
    repo:
        Git checkout to read. Nothing is written.
    revision:
        Tip commit. Defaults to ``HEAD``.
    base:
        Exclusive lower bound. When omitted, only ``revision`` is recorded.
    review_digests:
        Opaque 64-character review digests. Paths and sequence numbers are refused.
    """
    reviews = _reviews(review_digests)
    commits = [_record(repo, commit) for commit in _revisions(repo, revision, base)]
    body = json.dumps({"commits": commits, "reviews": reviews}, sort_keys=True)
    digest = hashlib.sha256(body.encode()).hexdigest()
    document: dict[str, object] = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [{"name": "source", "digest": {"sha256": digest}}],
        "predicateType": "https://anulum.li/seat-provenance/v1",
        "predicate": {"commits": commits, "reviews": reviews},
    }
    _assert_public(document)
    return document


def main(argv: list[str] | None = None) -> int:
    """Print one statement as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--base", default=None)
    parser.add_argument("--review-digest", action="append", default=[])
    args = parser.parse_args(argv)
    try:
        document = build_statement(
            args.repo,
            revision=args.revision,
            base=args.base,
            review_digests=args.review_digest,
        )
    except (RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(document, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
