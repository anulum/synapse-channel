# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — which files the processes of this user hold
"""A file counts as used while any process has it open or mapped, and no longer."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from _platform_caps import requires_linux
from fixtures.open_files import paths_in_use
from hang_guard import HANG_GUARD_SECONDS


@requires_linux
def test_an_open_file_is_in_use_until_it_is_closed(tmp_path: Path) -> None:
    """Only the open one of two files counts, and only while it is open."""
    held, free = tmp_path / "held", tmp_path / "free"
    for path in (held, free):
        path.write_bytes(b"content")
    with held.open("rb"):
        assert paths_in_use([held, free]) == {held}
    assert paths_in_use([held, free]) == frozenset()


@requires_linux
def test_a_mapped_file_without_an_open_descriptor_is_in_use(tmp_path: Path) -> None:
    """A running program has no descriptor of its own file; the mapping alone counts."""
    shell = shutil.which("sh")
    assert shell is not None
    program = Path(shutil.copy(shell, tmp_path / "a program"))
    with subprocess.Popen(
        [program, "-c", "echo held; read line"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as child:
        assert child.stdout is not None
        assert child.stdout.readline() == "held\n"
        descriptors = [os.readlink(entry) for entry in Path(f"/proc/{child.pid}/fd").iterdir()]
        assert str(program) not in descriptors
        assert paths_in_use([program]) == {program}
        child.communicate("\n", timeout=HANG_GUARD_SECONDS)
    assert paths_in_use([program]) == frozenset()


@requires_linux
def test_a_file_held_by_another_process_is_found_through_a_link(tmp_path: Path) -> None:
    """A child holds the file; the caller names it through a symbolic link."""
    target, link = tmp_path / "target", tmp_path / "link"
    target.write_bytes(b"content")
    link.symlink_to(target)
    hold = (
        "import sys\n"
        "with open(sys.argv[1], 'rb'):\n"
        "    print('held', flush=True)\n"
        "    sys.stdin.read()\n"
    )
    with subprocess.Popen(
        [sys.executable, "-I", "-c", hold, str(target)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as child:
        assert child.stdout is not None
        assert child.stdout.readline() == "held\n"
        assert paths_in_use([link]) == {link}
        child.communicate("", timeout=HANG_GUARD_SECONDS)
    assert paths_in_use([link]) == frozenset()
