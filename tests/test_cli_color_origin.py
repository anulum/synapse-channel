# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — colour refusal and same-origin HTTPS

"""Drive the shipped status and cross-repository CLIs, and the origin check."""

from __future__ import annotations

import errno
import os
import pty
import select
import subprocess
import sys
from pathlib import Path

from synapse_channel.dashboard_access_http import is_own_origin
from test_cross_repo_graph import _org

_SOURCE = str(Path(__file__).resolve().parents[1] / "src")
_HANG_GUARD_SECONDS = 20.0
"""Stop a watch that never exits. This is a hang guard, not a latency budget."""


def _environment(**overrides: str) -> dict[str, str]:
    """Return a CLI environment whose colour variables are exactly ``overrides``.

    Parameters
    ----------
    overrides : str
        Environment entries that replace the colour-capable defaults. An empty
        string keeps the variable set and empty.

    Returns
    -------
    dict[str, str]
        The environment for one shipped CLI process.
    """
    env = os.environ.copy()
    env["PYTHONPATH"] = _SOURCE
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["COLUMNS"] = "80"
    env["LINES"] = "24"
    env.pop("NO_COLOR", None)
    env["TERM"] = "xterm-256color"
    env.update(overrides)
    return env


def _status_args() -> list[str]:
    """Return one offline status watch on the shipped CLI."""
    return [
        "status",
        "--watch",
        "--count",
        "1",
        "--interval",
        "0.05",
        "--ready-timeout",
        "0.05",
        "--uri",
        "ws://127.0.0.1:1",
        "--plain",
        "--name",
        "probe",
    ]


def _cross_repo_args(root: Path) -> list[str]:
    """Return one cross-repository watch on the shipped CLI."""
    return ["cross-repo", str(root), "--watch", "--count", "1", "--interval", "0.05"]


def _run(args: list[str], env: dict[str, str], *, tty: bool) -> tuple[int, str]:
    """Run ``python -m synapse_channel.cli`` and return its code and stdout.

    Parameters
    ----------
    args : list[str]
        Arguments after the module name.
    env : dict[str, str]
        The child environment.
    tty : bool
        When true, attach a real terminal so ``isatty`` is true.

    Returns
    -------
    tuple[int, str]
        The process status and the captured standard output.
    """
    if tty:
        return _run_on_terminal(args, env)
    completed = subprocess.run(
        [sys.executable, "-m", "synapse_channel.cli", *args],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=_HANG_GUARD_SECONDS,
    )
    if completed.returncode not in (0, 1):
        raise AssertionError(completed.stderr.decode("utf-8", errors="replace"))
    return completed.returncode, completed.stdout.decode("utf-8", errors="replace")


def _read_terminal(master: int) -> bytes:
    """Read one terminal chunk. Linux reports a closed slave as ``EIO``."""
    try:
        return os.read(master, 4096)
    except OSError as exc:
        if exc.errno == errno.EIO:
            return b""
        raise


def _run_on_terminal(args: list[str], env: dict[str, str]) -> tuple[int, str]:
    """Run the CLI with its stdout on a real terminal."""
    master, slave = pty.openpty()
    process = subprocess.Popen(
        [sys.executable, "-m", "synapse_channel.cli", *args],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=slave,
        stderr=subprocess.PIPE,
        close_fds=True,
    )
    os.close(slave)
    chunks: list[bytes] = []
    try:
        while process.poll() is None:
            ready, _, _ = select.select([master], [], [], _HANG_GUARD_SECONDS)
            if not ready:
                process.kill()
                raise AssertionError("the CLI did not finish before the hang guard")
            chunk = _read_terminal(master)
            if not chunk:
                break
            chunks.append(chunk)
        while True:
            ready, _, _ = select.select([master], [], [], 0)
            if not ready:
                break
            chunk = _read_terminal(master)
            if not chunk:
                break
            chunks.append(chunk)
        code = process.wait(timeout=5)
        error = b"" if process.stderr is None else process.stderr.read()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        if process.stderr is not None:
            process.stderr.close()
        os.close(master)
    if code not in (0, 1):
        raise AssertionError(error.decode("utf-8", errors="replace"))
    return code, b"".join(chunks).decode("utf-8", errors="replace")


def _assert_plain(text: str, marker: str) -> None:
    """Require a finished report with no ANSI colour sequence."""
    assert marker in text
    assert "\x1b[" not in text


def _assert_colour(text: str, marker: str) -> None:
    """Require a finished report that still uses an ANSI sequence."""
    assert marker in text
    assert "\x1b[" in text


def test_no_color_strips_ansi_twice_on_the_real_clis(tmp_path: Path) -> None:
    """``NO_COLOR=1`` leaves both watches plain, on two real terminal runs."""
    root = _org(tmp_path)
    env = _environment(NO_COLOR="1")
    for _repeat in range(2):
        status_code, status_out = _run(_status_args(), env, tty=True)
        assert status_code == 1
        _assert_plain(status_out, "synapse")
        repo_code, repo_out = _run(_cross_repo_args(root), env, tty=True)
        assert repo_code == 0
        _assert_plain(repo_out, "Cross-repository dependency graph:")


def test_dumb_terminal_strips_ansi_twice_on_the_real_clis(tmp_path: Path) -> None:
    """``TERM=dumb`` leaves both watches plain, on two real terminal runs."""
    root = _org(tmp_path)
    env = _environment(TERM="dumb")
    for _repeat in range(2):
        status_code, status_out = _run(_status_args(), env, tty=True)
        assert status_code == 1
        _assert_plain(status_out, "synapse")
        repo_code, repo_out = _run(_cross_repo_args(root), env, tty=True)
        assert repo_code == 0
        _assert_plain(repo_out, "Cross-repository dependency graph:")


def test_a_capable_terminal_still_emits_ansi(tmp_path: Path) -> None:
    """Without those variables, both watches still redraw with ANSI."""
    root = _org(tmp_path)
    env = _environment()
    status_code, status_out = _run(_status_args(), env, tty=True)
    assert status_code == 1
    _assert_colour(status_out, "synapse")
    repo_code, repo_out = _run(_cross_repo_args(root), env, tty=True)
    assert repo_code == 0
    _assert_colour(repo_out, "Cross-repository dependency graph:")


def test_an_empty_no_color_keeps_colour_and_zero_refuses_it(tmp_path: Path) -> None:
    """An empty ``NO_COLOR`` keeps colour, and the value ``0`` refuses it."""
    root = _org(tmp_path)
    status_code, status_out = _run(_status_args(), _environment(NO_COLOR=""), tty=True)
    assert status_code == 1
    _assert_colour(status_out, "synapse")
    repo_code, repo_out = _run(_cross_repo_args(root), _environment(NO_COLOR="0"), tty=True)
    assert repo_code == 0
    _assert_plain(repo_out, "Cross-repository dependency graph:")


def test_a_pipe_never_emits_ansi(tmp_path: Path) -> None:
    """A captured pipe stays plain even when the environment allows colour."""
    root = _org(tmp_path)
    env = _environment()
    status_code, status_out = _run(_status_args(), env, tty=False)
    assert status_code == 1
    _assert_plain(status_out, "synapse")
    repo_code, repo_out = _run(_cross_repo_args(root), env, tty=False)
    assert repo_code == 0
    _assert_plain(repo_out, "Cross-repository dependency graph:")


def test_is_own_origin_accepts_https_and_keeps_http() -> None:
    """The shipped check accepts one HTTPS or HTTP origin and refuses the rest."""
    assert is_own_origin("Example.COM:8443", ["https://example.com:8443"]) is True
    assert is_own_origin("Example.COM", ["http://example.com"]) is True
    assert is_own_origin("h", ["HTTPS://H"]) is True
    assert is_own_origin("h", ["https://other"]) is False
    assert is_own_origin("h", ["ws://h"]) is False
    assert is_own_origin("", ["http://h"]) is False
    assert is_own_origin("h", []) is False
    assert is_own_origin("h", ["http://h", "https://h"]) is False
