# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests of the one audited process-launch module
"""Prove every launch rule of :mod:`synapse_channel.core.process_launch` on real children."""

from __future__ import annotations

import errno
import math
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from _platform_caps import requires_posix_process_launch
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core import process_launch as launch

PYTHON = sys.executable


def _python(code: str) -> list[str]:
    """Return an argument vector that runs ``code`` in this interpreter."""
    return [PYTHON, "-c", code]


def _tool(directory: Path, name: str) -> Path:
    """Create a file the platform's executable search accepts under ``name``."""
    directory.mkdir(parents=True, exist_ok=True)
    tool = directory / (f"{name}.exe" if os.name == "nt" else name)
    tool.write_bytes(b"")
    tool.chmod(0o755)
    return tool


def test_importing_the_launcher_does_not_load_asyncio() -> None:
    """Command dispatch imports the launcher; asyncio loads only when async code needs it."""
    probe = (
        "import sys\n"
        "import synapse_channel.core.process_launch as launch\n"
        "assert 'asyncio' not in sys.modules\n"
        "import asyncio.subprocess\n"
        "assert launch.Process is asyncio.subprocess.Process\n"
    )
    result = launch.run(
        _python(probe), timeout=60, stdout=launch.PIPE, stderr=launch.PIPE, text=True
    )
    assert result.returncode == 0, result.stderr


def test_an_unknown_attribute_is_still_an_error() -> None:
    """Only ``Process`` resolves lazily; any other missing name raises as usual."""
    missing = "no_such_name"
    with pytest.raises(AttributeError, match=missing):
        getattr(launch, missing)


def test_one_string_is_not_an_argument_vector() -> None:
    """A string is a sequence of characters to the type system; it is refused."""
    with pytest.raises(TypeError, match="not one string"):
        launch.resolve_argv("python -c pass")


def test_an_empty_vector_or_executable_and_nul_bytes_are_refused() -> None:
    """Nothing starts for an empty vector, an empty name or an argument with NUL."""
    with pytest.raises(ValueError, match="name an executable"):
        launch.resolve_argv([])
    with pytest.raises(ValueError, match="name an executable"):
        launch.resolve_argv(["", "-c"])
    with pytest.raises(ValueError, match="NUL byte"):
        launch.resolve_argv([PYTHON, "-c", "pass\x00"])


def test_an_absolute_executable_is_kept_and_arguments_are_untouched() -> None:
    """An absolute path is the child's executable as given."""
    assert launch.resolve_argv([PYTHON, "-c", "x y"]) == [PYTHON, "-c", "x y"]


def test_a_bare_name_is_searched_on_the_path_the_child_gets(tmp_path: Path) -> None:
    """The caller's ``env['PATH']`` decides, not this process's PATH."""
    tool = _tool(tmp_path / "bin", "probe-tool")
    resolved = launch.resolve_argv(["probe-tool", "--flag"], env={"PATH": str(tool.parent)})
    assert Path(resolved[0]) == tool
    assert resolved[1:] == ["--flag"]


def test_an_environment_without_path_does_not_borrow_the_parent_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child would search the platform default path, so resolution does too."""
    tool = _tool(tmp_path / "bin", "probe-only-here")
    monkeypatch.setenv("PATH", str(tool.parent))
    assert Path(launch.resolve_argv(["probe-only-here"])[0]) == tool
    with pytest.raises(FileNotFoundError) as missing:
        launch.resolve_argv(["probe-only-here"], env={"HOME": str(tmp_path)})
    assert missing.value.errno == errno.ENOENT
    assert missing.value.filename == "probe-only-here"


def test_a_relative_path_with_a_separator_is_taken_from_the_child_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``bin/tool`` names a file below the child's working directory."""
    relative = f"bin{os.sep}tool"
    assert launch.resolve_argv([relative], cwd=tmp_path) == [str(tmp_path / "bin" / "tool")]
    monkeypatch.chdir(tmp_path)
    assert launch.resolve_argv([relative]) == [str(tmp_path / "bin" / "tool")]


def test_a_relative_search_entry_is_taken_from_the_directory_the_child_searches_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POSIX searches after changing to ``cwd``; Windows searches regardless of it."""
    child, parent = tmp_path / "child", tmp_path / "parent"
    in_child = _tool(child / "bin", "probe-relative")
    in_parent = _tool(parent / "bin", "probe-relative")
    monkeypatch.chdir(parent)
    resolved = launch.resolve_argv(["probe-relative"], env={"PATH": "bin"}, cwd=child)
    expected = in_child if os.name == "posix" else in_parent
    assert Path(resolved[0]).resolve() == expected.resolve()


def test_an_empty_search_entry_names_the_directory_the_child_searches_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On POSIX an empty ``PATH`` entry is the child's directory, ahead of later entries."""
    child, parent, later = tmp_path / "child", tmp_path / "parent", tmp_path / "later"
    in_child = _tool(child, "probe-empty")
    in_later = _tool(later, "probe-empty")
    parent.mkdir()
    monkeypatch.chdir(parent)
    search = os.pathsep.join(["", str(later)])
    resolved = launch.resolve_argv(["probe-empty"], env={"PATH": search}, cwd=child)
    expected = in_child if os.name == "posix" else in_later
    assert Path(resolved[0]).resolve() == expected.resolve()


def test_a_relative_child_directory_still_yields_an_absolute_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child changes to ``cwd`` first, so a relative result would be resolved twice."""
    monkeypatch.chdir(tmp_path)
    relative = f"bin{os.sep}tool"
    assert launch.resolve_argv([relative], cwd="child") == [
        str(tmp_path / "child" / "bin" / "tool")
    ]


@pytest.mark.parametrize("timeout", [0.0, -1.0, math.inf, math.nan, 10**400, True])
def test_a_run_needs_a_positive_finite_timeout(timeout: float) -> None:
    """A non-interactive run cannot wait for ever."""
    with pytest.raises(ValueError, match="positive, finite"):
        launch.run(_python("pass"), timeout=timeout)


def test_standard_input_is_closed_unless_input_is_given() -> None:
    """The default child sees an empty, closed standard input."""
    reader = _python("import sys; sys.stdout.write(repr(sys.stdin.read()))")
    closed = launch.run(reader, timeout=HANG_GUARD_SECONDS, stdout=launch.PIPE, text=True)
    assert closed.stdout == "''"
    fed = launch.run(reader, timeout=HANG_GUARD_SECONDS, input=b"fed", stdout=launch.PIPE)
    assert fed.stdout == b"'fed'"


def test_text_mode_uses_the_given_codec_and_error_handler() -> None:
    """Undecodable output follows the caller's ``errors``."""
    writer = _python("import sys; sys.stdout.buffer.write(b'ok\\xff')")
    result = launch.run(
        writer,
        timeout=HANG_GUARD_SECONDS,
        stdout=launch.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.stdout == "ok�"


def test_a_slow_child_is_stopped_at_its_timeout() -> None:
    """The timeout kills the child and raises the standard error."""
    with pytest.raises(launch.TimeoutExpired):
        launch.run(_python("import time; time.sleep(30)"), timeout=0.5)


def test_check_raises_for_a_failed_child_and_streams_can_merge() -> None:
    """A non-zero exit raises with ``check``; standard error can join standard output."""
    with pytest.raises(launch.CalledProcessError) as failed:
        launch.run(_python("raise SystemExit(3)"), timeout=30, check=True)
    assert failed.value.returncode == 3
    merged = launch.run(
        _python("import sys; sys.stderr.write('E'); sys.stderr.flush(); print('O')"),
        timeout=HANG_GUARD_SECONDS,
        stdout=launch.PIPE,
        stderr=launch.STDOUT,
        text=True,
    )
    assert merged.stdout.replace("\r\n", "\n") == "EO\n"


def test_the_child_gets_the_given_environment_and_directory(tmp_path: Path) -> None:
    """``env`` is the child's whole environment and ``cwd`` its directory."""
    environment = {"PROBE_VALUE": "seen", "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
    result = launch.run(
        _python("import os; print(os.environ['PROBE_VALUE'], os.getcwd(), sep='|')"),
        timeout=HANG_GUARD_SECONDS,
        stdout=launch.PIPE,
        text=True,
        env=environment,
        cwd=tmp_path,
    )
    value, directory = result.stdout.strip().split("|")
    assert value == "seen"
    assert Path(directory).resolve() == tmp_path.resolve()


@pytest.fixture
def fed_standard_input() -> Iterator[None]:
    """Make descriptor 0 a pipe holding ``hello`` for the duration of a test."""
    read_end, write_end = os.pipe()
    os.write(write_end, b"hello")
    os.close(write_end)
    saved = os.dup(0)
    os.dup2(read_end, 0)
    os.close(read_end)
    try:
        yield
    finally:
        os.dup2(saved, 0)
        os.close(saved)


@requires_posix_process_launch
def test_only_an_interactive_run_shares_the_parent_standard_input(
    fed_standard_input: None,
) -> None:
    """The interactive child reads the terminal's input; a plain run reads nothing."""
    counter = _python("import sys; raise SystemExit(len(sys.stdin.read()))")
    assert launch.run(counter, timeout=HANG_GUARD_SECONDS).returncode == 0
    assert launch.run_interactive(counter).returncode == len("hello")


def test_an_interactive_run_shares_standard_output(capfd: pytest.CaptureFixture[str]) -> None:
    """Nothing is captured: the child writes straight to this process's output."""
    result = launch.run_interactive(_python("print('to the terminal')"), check=True)
    assert result.stdout is None
    assert "to the terminal" in capfd.readouterr().out


def test_the_windows_process_group_flag_is_re_exported() -> None:
    """Callers name the Windows group flag here; it is ``0`` where it does not exist."""
    assert launch.CREATE_NEW_PROCESS_GROUP == getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def test_spawn_returns_a_running_child_with_text_pipes() -> None:
    """A spawned child runs until the caller waits for it."""
    with launch.spawn(
        _python("import sys; print(sys.stdin.read().upper())"),
        stdin=launch.PIPE,
        stdout=launch.PIPE,
        text=True,
    ) as child:
        output, _ = child.communicate("piped", timeout=HANG_GUARD_SECONDS)
    assert output.strip() == "PIPED"
    assert child.returncode == 0
    assert repr(launch.INHERIT) == "INHERIT"


@requires_posix_process_launch
def test_spawn_places_the_child_in_a_new_session_or_group_and_passes_descriptors() -> None:
    """Session, process group and extra descriptors reach the child."""
    probe = "import os; print(os.getpid(), os.getsid(0), os.getpgid(0))"
    with launch.spawn(_python(probe), stdout=launch.PIPE, text=True, start_new_session=True) as led:
        pid, sid, _ = map(int, led.communicate(timeout=HANG_GUARD_SECONDS)[0].split())
    assert sid == pid
    with launch.spawn(_python(probe), stdout=launch.PIPE, text=True, process_group=0) as grouped:
        pid, _, pgid = map(int, grouped.communicate(timeout=HANG_GUARD_SECONDS)[0].split())
    assert pgid == pid
    read_end, write_end = os.pipe()
    try:
        writer = _python(f"import os; os.write({write_end}, b'through')")
        with launch.spawn(writer, pass_fds=[write_end]) as child:
            assert child.wait(timeout=HANG_GUARD_SECONDS) == 0
        os.close(write_end)
        write_end = -1
        assert os.read(read_end, 64) == b"through"
    finally:
        os.close(read_end)
        if write_end >= 0:
            os.close(write_end)


async def test_spawn_async_closes_standard_input_and_bounds_its_streams() -> None:
    """The async child sees closed input, and a line over ``limit`` is refused."""
    reader = await launch.spawn_async(
        _python("import sys; sys.stdout.write(repr(sys.stdin.read()))"), stdout=launch.PIPE
    )
    output, _ = await reader.communicate()
    assert output == b"''"
    long_line = await launch.spawn_async(
        _python("import sys; sys.stdout.write('x' * 4096)"), stdout=launch.PIPE, limit=64
    )
    assert long_line.stdout is not None
    with pytest.raises(ValueError):
        await long_line.stdout.readline()
    await long_line.stdout.read()
    assert await long_line.wait() == 0


@pytest.mark.parametrize("limit", [0, -1, True])
async def test_spawn_async_needs_a_positive_limit(limit: int) -> None:
    """A stream ceiling must be a positive number of bytes."""
    with pytest.raises(ValueError, match="positive number of bytes"):
        await launch.spawn_async(_python("pass"), limit=limit)


@requires_posix_process_launch
async def test_spawn_async_starts_a_new_session() -> None:
    """The async child can lead its own session."""
    child = await launch.spawn_async(
        _python("import os; print(os.getpid(), os.getsid(0))"),
        stdout=launch.PIPE,
        start_new_session=True,
    )
    output, _ = await child.communicate()
    pid, sid = map(int, output.split())
    assert sid == pid
