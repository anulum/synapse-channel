# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — seat-level source provenance
"""Seat provenance records a suffix, never a guessed author."""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import cast

import pytest
import tools.seat_provenance as provenance
from tools.check_commit_trailers import FORBIDDEN_SEAT_VENDORS
from tools.seat_provenance import build_statement, main

_REVIEW_A = "a" * 64
_REVIEW_B = "b" * 64
_STAMP = "0123456789abcdef"


class _Done:
    """One captured command result."""

    def __init__(self, code: int, out: str | None, err: str | None) -> None:
        self.returncode = code
        self.stdout = out
        self.stderr = err


def _git(directory: Path, *args: str, name: str = "Ada Example") -> str:
    """Run git with a fixed author and return its text."""
    completed = subprocess.run(
        [
            "git",
            "-c",
            f"user.name={name}",
            "-c",
            "user.email=ada@example.com",
            "-C",
            str(directory),
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout


def _repo(tmp_path: Path, message: str, *, name: str = "Ada Example") -> Path:
    """Create a one-commit repository whose message is ``message``."""
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "note.txt").write_text("one\n", encoding="utf-8")
    _git(root, "init")
    _git(root, "add", ".")
    note = root / "msg.txt"
    note.write_text(message, encoding="utf-8")
    _git(root, "commit", "-F", "msg.txt", name=name)
    note.unlink()
    return root


def _head(root: Path) -> str:
    """Return the current commit."""
    return _git(root, "rev-parse", "HEAD").strip()


def _predicate(document: dict[str, object]) -> dict[str, object]:
    """Return the statement predicate."""
    return cast(dict[str, object], document["predicate"])


def _row(document: dict[str, object]) -> dict[str, object]:
    """Return the first commit record."""
    commits = cast(list[dict[str, object]], _predicate(document)["commits"])
    return commits[0]


def _subject_name(document: dict[str, object]) -> object:
    """Return the statement subject name."""
    subject = cast(list[dict[str, object]], document["subject"])
    return subject[0]["name"]


def test_a_missing_seat_stays_unattributed(tmp_path: Path) -> None:
    """A commit with no seat trailer is unattributed, not named after its author."""
    root = _repo(tmp_path, "feat: note\n")
    document = build_statement(root)
    record = _row(document)
    assert record["seat"] == "unattributed"
    assert record["author"] == "Ada Example"
    assert record["commit"] == _head(root)
    assert record["hooks_verified_sha256"] is None


def test_a_seat_stamp_and_review_are_recorded(tmp_path: Path) -> None:
    """A real seat, a hook stamp, and unique review digests are kept."""
    root = _repo(
        tmp_path,
        f"feat: note\n\nSeat: seat-alpha\nHooks-Verified: pre-commit sha256:{_STAMP}\n",
    )
    document = build_statement(
        root,
        review_digests=(_REVIEW_B, _REVIEW_A, _REVIEW_B),
    )
    record = _row(document)
    text = json.dumps(document)
    assert record["seat"] == "seat-alpha"
    assert record["hooks_verified_sha256"] == _STAMP
    assert record["author"] == "Ada Example"
    assert _predicate(document)["reviews"] == (_REVIEW_A, _REVIEW_B)
    assert document["_type"] == "https://in-toto.io/Statement/v1"
    assert document["predicateType"] == "https://anulum.li/seat-provenance/v1"
    assert _subject_name(document) == "source"
    assert "seat-alpha" in text
    (root / "src" / "note.txt").write_text("two\n", encoding="utf-8")
    _git(root, "add", "src/note.txt")
    note = root / "msg.txt"
    note.write_text("feat: second\n\nSeat: seat-example\n", encoding="utf-8")
    _git(root, "commit", "-F", "msg.txt")
    note.unlink()
    ranged = build_statement(root, revision="HEAD", base="HEAD^")
    second = _row(ranged)
    assert second["seat"] == "seat-example"
    assert second["hooks_verified_sha256"] is None
    assert len(cast(list[object], _predicate(ranged)["commits"])) == 1


def test_vendor_names_stay_out_of_the_statement(tmp_path: Path) -> None:
    """A vendor seat, a prefixed seat, and a vendor author are not published."""
    bare = _repo(tmp_path / "bare", "feat: note\n\nSeat: openai\n")
    bare_text = json.dumps(build_statement(bare))
    assert "unattributed" in bare_text
    assert "openai" not in bare_text

    suffix = _repo(tmp_path / "suffix", "feat: note\n\nSeat: openai-alpha01\n")
    suffix_record = _row(build_statement(suffix))
    assert suffix_record["seat"] == "alpha01"
    assert "openai" not in json.dumps(suffix_record)

    underscored = _repo(tmp_path / "under", "feat: note\n\nSeat: openai_alpha\n")
    under_record = _row(build_statement(underscored))
    assert under_record["seat"] == "alpha"
    assert "openai" not in json.dumps(under_record)

    hidden = _repo(tmp_path / "hidden", "feat: note\n\nSeat: seat_openai\n")
    hidden_text = json.dumps(build_statement(hidden))
    assert "unattributed" in hidden_text
    assert "openai" not in hidden_text

    joined = _repo(tmp_path / "joined", "feat: note\n\nSeat: seat-alpha\n", name="ada_openai")
    joined_record = _row(build_statement(joined))
    joined_digest = hashlib.sha256(b"ada_openai").hexdigest()
    assert joined_record["author"] == joined_digest
    assert joined_record["seat"] == "seat-alpha"
    assert "openai" not in json.dumps(joined_record)

    nested = _repo(tmp_path / "nested", "feat: note\n\nSeat: openai-llama\n")
    nested_text = json.dumps(build_statement(nested))
    assert "unattributed" in nested_text
    assert "llama" not in nested_text

    empty = _repo(tmp_path / "empty", "feat: note\n\nSeat: openai-\n")
    assert _row(build_statement(empty))["seat"] == "unattributed"

    named = _repo(tmp_path / "named", "feat: note\n\nSeat: seat-alpha\n", name="Example openai")
    record = _row(build_statement(named))
    digest = hashlib.sha256(b"Example openai").hexdigest()
    assert record["author"] == digest
    assert record["seat"] == "seat-alpha"
    assert "openai" not in json.dumps(record)


def test_ranges_and_public_text_are_checked(tmp_path: Path) -> None:
    """Empty ranges, bad digests, and unsafe statement text are refused."""
    root = _repo(tmp_path, "feat: note\n\nSeat: seat-alpha\n")
    empty = build_statement(root, revision="HEAD", base="HEAD")
    assert _predicate(empty)["commits"] == []
    with pytest.raises(ValueError, match="64 lowercase hex"):
        build_statement(root, review_digests=(".coordination/reviews/note.md",))
    with pytest.raises(ValueError, match="64 lowercase hex"):
        build_statement(root, review_digests=("55690",))
    with pytest.raises(RuntimeError):
        build_statement(root, revision="not-a-commit")
    with pytest.raises(RuntimeError):
        build_statement(root, revision="HEAD", base="not-a-base")
    with pytest.raises(ValueError, match="coordination path"):
        provenance._assert_public({"path": ".coordination/reviews/note.md"})
    with pytest.raises(ValueError, match="vendor or a model"):
        provenance._assert_public({"name": "openai"})
    with pytest.raises(ValueError, match="hub sequence"):
        provenance._assert_public({"note": "seq 55690"})


def test_git_failures_are_reported(tmp_path: Path) -> None:
    """A missing git, a bad revision, and an unreadable commit are errors."""
    root = _repo(tmp_path, "feat: note\n\nSeat: seat-alpha\n")
    runner_name = "DEFAULT_COMMAND_RUNNER"
    original = getattr(provenance, runner_name)

    def blank_list(argv: Sequence[str], **_kwargs: object) -> _Done:
        if "rev-list" in argv:
            return _Done(0, "\n", "")
        return cast(_Done, original(argv, **_kwargs))

    def empty_parse(argv: Sequence[str], **_kwargs: object) -> _Done:
        if "rev-parse" in argv:
            return _Done(1, "", "   ")
        return cast(_Done, original(argv, **_kwargs))

    def empty_range(argv: Sequence[str], **_kwargs: object) -> _Done:
        if "rev-list" in argv:
            return _Done(1, None, None)
        return cast(_Done, original(argv, **_kwargs))

    def empty_log(argv: Sequence[str], **_kwargs: object) -> _Done:
        if "log" in argv:
            return _Done(1, None, "")
        return cast(_Done, original(argv, **_kwargs))

    setattr(provenance, runner_name, blank_list)
    try:
        blank = build_statement(root, revision="HEAD", base="HEAD^")
        assert _predicate(blank)["commits"] == []
        setattr(provenance, runner_name, empty_parse)
        with pytest.raises(RuntimeError, match="not a commit"):
            build_statement(root)
        setattr(provenance, runner_name, empty_range)
        with pytest.raises(RuntimeError, match="not valid"):
            build_statement(root, revision="HEAD", base="HEAD^")
        setattr(provenance, runner_name, empty_log)
        with pytest.raises(RuntimeError, match="could not be read"):
            build_statement(root)
    finally:
        setattr(provenance, runner_name, original)

    which_name = "shutil"
    holder = getattr(provenance, which_name)
    which_attr = "which"
    original_which = getattr(holder, which_attr)
    setattr(holder, which_attr, lambda _name: None)
    try:
        with pytest.raises(RuntimeError, match="git is not available"):
            build_statement(root)
    finally:
        setattr(holder, which_attr, original_which)


def test_main_prints_the_statement_or_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command prints JSON, and a bad digest or a missing git returns 2."""
    root = _repo(tmp_path, "feat: note\n\nSeat: seat-example\n")
    assert main(["--repo", str(root), "--review-digest", _REVIEW_A]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["predicate"]["commits"][0]["seat"] == "seat-example"
    assert main(["--repo", str(root), "--review-digest", "nope"]) == 2
    assert "64 lowercase hex" in capsys.readouterr().err
    which_name = "shutil"
    holder = getattr(provenance, which_name)
    which_attr = "which"
    original_which = getattr(holder, which_attr)
    setattr(holder, which_attr, lambda _name: None)
    try:
        assert main(["--repo", str(root)]) == 2
    finally:
        setattr(holder, which_attr, original_which)
    assert "git is not available" in capsys.readouterr().err


def test_the_vendor_list_matches_the_trailer_guard() -> None:
    """The provenance list and the trailer guard name the same vendors."""
    assert provenance._VENDORS == FORBIDDEN_SEAT_VENDORS
