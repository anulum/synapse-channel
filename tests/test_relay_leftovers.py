# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a hub removes what a killed trim left beside its relay log
"""Prove which files a relay mirror takes away beside its log, and which it leaves."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from _platform_caps import requires_posix_mode_bits
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.hub_relay import RelayMirror
from synapse_channel.core.owner_only_output import (
    UNFINISHED_AFTER_SECONDS,
    remove_unfinished_beside,
)

STAGED = ".private-0123456789abcdef.tmp"
FORMER = "feed.ndjson.8vie2cv8.tmp"

KILLED_WRITER = """
import sys
from collections.abc import Iterator
from pathlib import Path

from synapse_channel.core.owner_only_output import replace_owner_only


def parts() -> Iterator[bytes]:
    yield b"x" * 100_000
    print("half", flush=True)
    sys.stdin.read()


replace_owner_only(Path(sys.argv[1]), parts())
"""

SEARCH_WHILE_ONE_VANISHES = """
import os
import sys
from pathlib import Path

from synapse_channel.core.owner_only_output import remove_unfinished_beside

log, vanishing = Path(sys.argv[1]), sys.argv[2]


def finish_the_next(event: str, _arguments: tuple[object, ...]) -> None:
    if event == "os.remove" and os.path.exists(vanishing):
        os.rename(vanishing, vanishing + "-finished")


sys.addaudithook(finish_the_next)
print(*(file.name for file in remove_unfinished_beside(log, now=float(sys.argv[3]))))
"""


def _aged(file: Path, seconds: float) -> Path:
    """Write a file that nobody has touched for ``seconds``."""
    file.write_bytes(b"unfinished")
    then = time.time() - seconds
    os.utime(file, (then, then))
    return file


def _names(folder: Path) -> list[str]:
    return sorted(file.name for file in folder.iterdir())


def test_the_file_of_a_killed_writer_goes_a_day_later(tmp_path: Path) -> None:
    """The name comes from a writer that was really killed, not from this test."""
    log = tmp_path / "feed.ndjson"
    log.write_bytes(b"{}\n")
    with subprocess.Popen(
        [sys.executable, "-c", KILLED_WRITER, str(log)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as writer:
        assert writer.stdout is not None
        assert writer.stdout.readline().strip() == b"half"
        writer.kill()
    (left,) = (file for file in tmp_path.iterdir() if file != log)
    written = left.stat().st_mtime

    assert remove_unfinished_beside(log, now=written + UNFINISHED_AFTER_SECONDS - 1) == []
    assert remove_unfinished_beside(log, now=written + UNFINISHED_AFTER_SECONDS) == [left]
    assert _names(tmp_path) == ["feed.ndjson"]
    assert log.read_bytes() == b"{}\n"


def test_the_first_line_of_a_mirror_removes_both_kinds_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A later line does not search the folder again."""
    caplog.set_level(logging.INFO, logger="synapse.hub")
    log = tmp_path / "feed.ndjson"
    mirror = RelayMirror(log, 100)
    _aged(tmp_path / STAGED, 2 * UNFINISHED_AFTER_SECONDS)
    _aged(tmp_path / FORMER, 2 * UNFINISHED_AFTER_SECONDS)

    mirror.mirror({"type": "chat", "payload": "one"})
    assert _names(tmp_path) == ["feed.ndjson"]
    assert [record.getMessage().count("unfinished") for record in caplog.records] == [1, 1]

    _aged(tmp_path / STAGED, 2 * UNFINISHED_AFTER_SECONDS)
    mirror.mirror({"type": "chat", "payload": "two"})
    assert _names(tmp_path) == [STAGED, "feed.ndjson"]


def test_every_other_file_stays(tmp_path: Path) -> None:
    """Names that only resemble ours, a file in work and a folder are not touched."""
    log = tmp_path / "feed.ndjson"
    log.write_bytes(b"{}\n")
    for name in (
        *("other.ndjson.8vie2cv8.tmp", "feed.ndjson.8vie2cv.tmp", "feedxndjson.8vie2cv8.tmp"),
        *("feed.ndjson.8-ie2cv8.tmp", ".private-0123.tmp", "x.private-0123456789abcdef.tmp"),
    ):
        _aged(tmp_path / name, 2 * UNFINISHED_AFTER_SECONDS)
    _aged(tmp_path / STAGED, UNFINISHED_AFTER_SECONDS / 2)
    folder = tmp_path / FORMER
    folder.mkdir()
    long_ago = time.time() - 2 * UNFINISHED_AFTER_SECONDS
    os.utime(folder, (long_ago, long_ago))
    before = _names(tmp_path)

    assert remove_unfinished_beside(log, now=time.time()) == []
    assert _names(tmp_path) == before


def test_a_file_that_vanishes_meanwhile_does_not_end_the_search(tmp_path: Path) -> None:
    """Another writer finishes the second of three files while the first one is removed."""
    log = tmp_path / "feed.ndjson"
    log.write_bytes(b"{}\n")
    first, second, third = (f".private-{digit * 16}.tmp" for digit in "012")
    for name in (first, second, third):
        _aged(tmp_path / name, 2 * UNFINISHED_AFTER_SECONDS)
    arguments = [str(log), str(tmp_path / second), str(time.time())]
    search = subprocess.run(
        [sys.executable, "-c", SEARCH_WHILE_ONE_VANISHES, *arguments],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert (search.stdout.split(), search.stderr) == ([first, third], "")
    assert _names(tmp_path) == [f"{second}-finished", "feed.ndjson"]


@requires_posix_mode_bits
def test_a_link_and_the_files_beside_a_log_of_another_account_stay(tmp_path: Path) -> None:
    """A link is judged itself, and the owner of the log decides whose files may go."""
    log = tmp_path / "feed.ndjson"
    log.write_bytes(b"{}\n")
    aim = _aged(tmp_path / "aim", 2 * UNFINISHED_AFTER_SECONDS)
    link = tmp_path / STAGED
    link.symlink_to(aim)
    then = time.time() - 2 * UNFINISHED_AFTER_SECONDS
    os.utime(link, (then, then), follow_symlinks=False)
    assert remove_unfinished_beside(log, now=time.time()) == []

    link.unlink()
    left = _aged(link, 2 * UNFINISHED_AFTER_SECONDS)
    log.unlink()
    log.symlink_to("/")
    assert remove_unfinished_beside(log, now=time.time()) == (
        [left] if os.stat("/").st_uid == left.stat().st_uid else []
    )


def test_without_a_log_nothing_is_searched(tmp_path: Path) -> None:
    """Whose files may go is read from the log itself, so a missing one leaves everything."""
    _aged(tmp_path / STAGED, 2 * UNFINISHED_AFTER_SECONDS)

    assert remove_unfinished_beside(tmp_path / "feed.ndjson", now=time.time()) == []
    assert _names(tmp_path) == [STAGED]
