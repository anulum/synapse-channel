# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the one audited module that starts child processes
"""Start child processes through one audited set of rules.

Every launch takes an argument vector and never a shell. By default, the launcher
resolves the executable as the child would: a bare name is searched on the
``PATH`` of the environment the child receives, a path with a separator is taken
relative to the child's working directory, and a name that resolves to nothing
raises :class:`FileNotFoundError` exactly as a failed launch does. An argument
vector given as one string, an empty vector, an empty executable name and an
argument with a NUL byte are refused before anything starts. Asynchronous
operator commands can request the platform's executable search to preserve
its native launch errors.

Standard input is closed unless the caller passes input or explicitly shares
this process's stream with :data:`INHERIT`. A non-interactive :func:`run` needs a
finite timeout; :func:`run_interactive` is the one auditable path for a child
that keeps this process's terminal and may run as long as its user wants.

The standard ``subprocess`` result, process and error types are re-exported, so
callers name them from here and no other module needs to import ``subprocess``.
This module imports nothing from the package, so any module may use it.
"""

from __future__ import annotations

import errno
import math
import os
import shutil
import subprocess  # nosec B404 # the package's single audited process-launch module
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Final, Literal, TypeAlias, overload

CompletedProcess = subprocess.CompletedProcess
Popen = subprocess.Popen
SubprocessError = subprocess.SubprocessError
TimeoutExpired = subprocess.TimeoutExpired
CalledProcessError = subprocess.CalledProcessError
PIPE: Final = subprocess.PIPE
DEVNULL: Final = subprocess.DEVNULL
STDOUT: Final = subprocess.STDOUT
CREATE_NEW_PROCESS_GROUP: Final[int] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
"""Windows creation flag for a child that leads a new process group; ``0`` elsewhere."""

__all__ = [
    "CREATE_NEW_PROCESS_GROUP",
    "DEVNULL",
    "INHERIT",
    "PIPE",
    "STDOUT",
    "CalledProcessError",
    "CompletedProcess",
    "Popen",
    "Process",
    "Stream",
    "SubprocessError",
    "TimeoutExpired",
    "resolve_argv",
    "run",
    "run_interactive",
    "spawn",
    "spawn_async",
]

if TYPE_CHECKING:
    # Match the lazy Process export without loading asyncio at startup.
    from asyncio.subprocess import Process as Process


def __getattr__(name: str) -> object:
    """Resolve ``Process`` on first use, so importing this module never loads asyncio.

    Command dispatch imports this module through every launcher caller; the
    asynchronous process type is needed only by code that already runs asyncio.
    """
    if name == "Process":
        import asyncio.subprocess

        return asyncio.subprocess.Process
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class _Inherit:
    """Marks a standard stream the child shares with this process."""

    __slots__ = ()

    def __repr__(self) -> str:
        """Return the constant's name."""
        return "INHERIT"


INHERIT: Final = _Inherit()
"""Share this process's stream with the child (the terminal, for a shell user)."""

Stream: TypeAlias = int | IO[Any] | _Inherit
"""A child stream: :data:`PIPE`, :data:`DEVNULL`, :data:`STDOUT`, a file or :data:`INHERIT`."""

PathText: TypeAlias = str | os.PathLike[str]


def _validated_argv(argv: Sequence[str]) -> list[str]:
    """Copy an argument vector and reject inputs the subprocess cannot use."""
    if isinstance(argv, (str, bytes, bytearray)):
        raise TypeError("argv must be a sequence of arguments, not one string")
    arguments = list(argv)
    if not arguments or arguments[0] == "":
        raise ValueError("argv must name an executable")
    for argument in arguments:
        if "\x00" in argument:
            raise ValueError("argv elements must not contain a NUL byte")
    return arguments


def resolve_argv(
    argv: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    cwd: PathText | None = None,
) -> list[str]:
    """Validate an argument vector and resolve its executable as the child would.

    Parameters
    ----------
    argv : Sequence[str]
        Executable name or path, then its arguments. One string is refused,
        because it would otherwise be read as a sequence of characters.
    env : Mapping[str, str] | None, default=None
        The child's environment. A bare executable name is searched on its
        ``PATH`` (or the platform default path when it has none); without an
        environment, on this process's ``PATH``.
    cwd : PathText | None, default=None
        The child's working directory. A relative executable path with a
        separator is taken relative to it; on POSIX so are empty and relative
        ``PATH`` entries, as the child searches them after changing to it.

    Returns
    -------
    list[str]
        The vector with its executable resolved.

    Raises
    ------
    TypeError
        If ``argv`` is one string or bytes, or an element is not a string.
        A non-string element fails the NUL-byte test with this error.
    ValueError
        If ``argv`` is empty, names an empty executable, or an element holds a
        NUL byte.
    FileNotFoundError
        If a bare executable name is not found on the search path.
    """
    arguments = _validated_argv(argv)
    arguments[0] = _executable(arguments[0], env=env, cwd=cwd)
    return arguments


def _executable(name: str, *, env: Mapping[str, str] | None, cwd: PathText | None) -> str:
    """Return the executable the child would start for ``name``.

    On POSIX the child changes to ``cwd`` before it searches ``PATH``, so an
    empty entry names that directory and a relative entry is taken below it,
    exactly as for a relative executable path. Windows searches without
    regard to ``cwd``.
    """
    if os.path.isabs(name):
        return name
    base = Path(cwd).absolute() if cwd is not None else Path.cwd()
    if any(separator in name for separator in (os.sep, os.altsep) if separator):
        return str(base / name)
    entries = os.get_exec_path(env)
    if os.name == "posix":
        entries = [os.path.join(base, entry) for entry in entries]
    found = shutil.which(name, path=os.pathsep.join(entries))
    if found is None:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), name)
    return found


def _stream(value: Stream) -> int | IO[Any] | None:
    """Translate :data:`INHERIT` into the standard library's ``None``."""
    return None if isinstance(value, _Inherit) else value


def _finite_timeout(timeout: float) -> float:
    """Return ``timeout`` when it is a positive finite number of seconds."""
    try:
        if not isinstance(timeout, bool) and math.isfinite(timeout) and timeout > 0:
            return float(timeout)
    except OverflowError:  # An integer beyond a float; this module imports no other of the package.
        pass
    raise ValueError("timeout must be a positive, finite number of seconds")


def _common(
    *,
    env: Mapping[str, str] | None,
    cwd: PathText | None,
    start_new_session: bool,
    process_group: int | None,
    pass_fds: Collection[int],
) -> dict[str, Any]:
    """Return the launch options every primitive shares."""
    return {
        "env": None if env is None else dict(env),
        "cwd": cwd,
        "start_new_session": start_new_session,
        "process_group": process_group,
        "pass_fds": tuple(pass_fds),
    }


@overload
def run(
    argv: Sequence[str],
    *,
    timeout: float,
    text: Literal[False] = False,
    input: bytes | None = None,
    stdin: Stream = DEVNULL,
    stdout: Stream = INHERIT,
    stderr: Stream = INHERIT,
    check: bool = False,
    env: Mapping[str, str] | None = None,
    cwd: PathText | None = None,
    start_new_session: bool = False,
    process_group: int | None = None,
    pass_fds: Collection[int] = (),
    creationflags: int = 0,
) -> CompletedProcess[bytes]: ...


@overload
def run(
    argv: Sequence[str],
    *,
    timeout: float,
    text: Literal[True],
    encoding: str | None = None,
    errors: str | None = None,
    input: str | None = None,
    stdin: Stream = DEVNULL,
    stdout: Stream = INHERIT,
    stderr: Stream = INHERIT,
    check: bool = False,
    env: Mapping[str, str] | None = None,
    cwd: PathText | None = None,
    start_new_session: bool = False,
    process_group: int | None = None,
    pass_fds: Collection[int] = (),
    creationflags: int = 0,
) -> CompletedProcess[str]: ...


def run(
    argv: Sequence[str],
    *,
    timeout: float,
    text: bool = False,
    encoding: str | None = None,
    errors: str | None = None,
    input: bytes | str | None = None,
    stdin: Stream = DEVNULL,
    stdout: Stream = INHERIT,
    stderr: Stream = INHERIT,
    check: bool = False,
    env: Mapping[str, str] | None = None,
    cwd: PathText | None = None,
    start_new_session: bool = False,
    process_group: int | None = None,
    pass_fds: Collection[int] = (),
    creationflags: int = 0,
) -> CompletedProcess[Any]:
    """Run a child to completion under a finite timeout.

    Parameters
    ----------
    argv : Sequence[str]
        Executable and arguments; see :func:`resolve_argv`.
    timeout : float
        Positive, finite seconds before the child is killed and
        :class:`TimeoutExpired` is raised.
    text : bool, default=False
        Exchange ``str`` instead of ``bytes``, decoded with ``encoding`` and
        ``errors`` (the locale's encoding and ``"strict"`` by default).
    encoding : str | None, default=None
        Text codec, only with ``text=True``; the locale's by default.
    errors : str | None, default=None
        Text error handler, only with ``text=True``; ``strict`` by default.
    input : bytes | str | None, default=None
        Data written to the child's standard input; then ``stdin`` is ignored.
    stdin : Stream, default=DEVNULL
        Child's standard input; closed by default.
    stdout : Stream, default=INHERIT
        Child's standard output; shared with this process unless captured with
        :data:`PIPE`.
    stderr : Stream, default=INHERIT
        Child's standard error; shared with this process unless captured with
        :data:`PIPE`.
    check : bool, default=False
        Raise :class:`CalledProcessError` for a non-zero exit status.
    env : Mapping[str, str] | None, default=None
        The child's complete environment; this process's when ``None``.
    cwd : PathText | None, default=None
        The child's working directory.
    start_new_session : bool, default=False
        Start the child in a new session.
    process_group : int | None, default=None
        Start the child in this process group, ``0`` for a new group it leads;
        ``None`` keeps this process's group.
    pass_fds : Collection[int], default=()
        Descriptors the child keeps open besides its standard streams.
    creationflags : int, default=0
        Windows process-creation flags; must be ``0`` elsewhere.

    Returns
    -------
    CompletedProcess[Any]
        The exit status and any captured output.
    """
    options = _common(
        env=env,
        cwd=cwd,
        start_new_session=start_new_session,
        process_group=process_group,
        pass_fds=pass_fds,
    )
    if text:
        options.update(text=True, encoding=encoding, errors=errors)
    return _run(
        resolve_argv(argv, env=env, cwd=cwd),
        timeout=_finite_timeout(timeout),
        input=input,
        stdin=None if input is not None else _stream(stdin),
        stdout=_stream(stdout),
        stderr=_stream(stderr),
        check=check,
        creationflags=creationflags,
        **options,
    )


def run_interactive(
    argv: Sequence[str],
    *,
    check: bool = False,
    env: Mapping[str, str] | None = None,
    cwd: PathText | None = None,
) -> CompletedProcess[bytes]:
    """Run a child that keeps this process's terminal until its user ends it.

    This is the one launch without a timeout and with every standard stream
    shared, for terminal sessions such as attaching to a tmux session.

    Parameters
    ----------
    argv : Sequence[str]
        Executable and arguments; see :func:`resolve_argv`.
    check : bool, default=False
        Raise :class:`CalledProcessError` for a non-zero exit status.
    env : Mapping[str, str] | None, default=None
        The child's complete environment; this process's when ``None``.
    cwd : PathText | None, default=None
        The child's working directory.

    Returns
    -------
    CompletedProcess[bytes]
        The exit status; nothing is captured.
    """
    arguments = resolve_argv(argv, env=env, cwd=cwd)
    return _run(
        arguments,
        timeout=None,
        input=None,
        stdin=None,
        stdout=None,
        stderr=None,
        check=check,
        creationflags=0,
        **_common(env=env, cwd=cwd, start_new_session=False, process_group=None, pass_fds=()),
    )


def _run(arguments: list[str], **options: Any) -> CompletedProcess[Any]:
    """Start a resolved, validated vector with ``subprocess.run``; never a shell."""
    return subprocess.run(  # nosec B603 # resolved argv, never a shell
        arguments, shell=False, close_fds=True, **options
    )


@overload
def spawn(
    argv: Sequence[str],
    *,
    text: Literal[False] = False,
    stdin: Stream = DEVNULL,
    stdout: Stream = INHERIT,
    stderr: Stream = INHERIT,
    env: Mapping[str, str] | None = None,
    cwd: PathText | None = None,
    start_new_session: bool = False,
    process_group: int | None = None,
    pass_fds: Collection[int] = (),
    creationflags: int = 0,
) -> Popen[bytes]: ...


@overload
def spawn(
    argv: Sequence[str],
    *,
    text: Literal[True],
    encoding: str | None = None,
    errors: str | None = None,
    stdin: Stream = DEVNULL,
    stdout: Stream = INHERIT,
    stderr: Stream = INHERIT,
    env: Mapping[str, str] | None = None,
    cwd: PathText | None = None,
    start_new_session: bool = False,
    process_group: int | None = None,
    pass_fds: Collection[int] = (),
    creationflags: int = 0,
) -> Popen[str]: ...


def spawn(
    argv: Sequence[str],
    *,
    text: bool = False,
    encoding: str | None = None,
    errors: str | None = None,
    stdin: Stream = DEVNULL,
    stdout: Stream = INHERIT,
    stderr: Stream = INHERIT,
    env: Mapping[str, str] | None = None,
    cwd: PathText | None = None,
    start_new_session: bool = False,
    process_group: int | None = None,
    pass_fds: Collection[int] = (),
    creationflags: int = 0,
) -> Popen[Any]:
    """Start a child and return without waiting for it.

    Parameters
    ----------
    argv : Sequence[str]
        Executable and arguments; see :func:`resolve_argv`.
    text : bool, default=False
        Exchange ``str`` through pipes, as for :func:`run`.
    encoding : str | None, default=None
        Text codec, only with ``text=True``.
    errors : str | None, default=None
        Text error handler, only with ``text=True``.
    stdin : Stream, default=DEVNULL
        Child's standard input; closed unless it is a pipe, a file or
        :data:`INHERIT`.
    stdout : Stream, default=INHERIT
        Child's standard output; shared with this process unless captured with
        :data:`PIPE`.
    stderr : Stream, default=INHERIT
        Child's standard error; shared with this process unless captured with
        :data:`PIPE`.
    env : Mapping[str, str] | None, default=None
        The child's complete environment; this process's when ``None``.
    cwd : PathText | None, default=None
        The child's working directory; this process's when ``None``.
    start_new_session : bool, default=False
        Start the child in a new session.
    process_group : int | None, default=None
        Start the child in this process group, ``0`` for a new group it leads;
        ``None`` keeps this process's group.
    pass_fds : Collection[int], default=()
        Descriptors the child keeps open besides its standard streams.
    creationflags : int, default=0
        Windows process-creation flags; must be ``0`` elsewhere.

    Returns
    -------
    Popen[Any]
        The running child. The caller waits for it and closes its pipes.
    """
    arguments = resolve_argv(argv, env=env, cwd=cwd)
    options = _common(
        env=env,
        cwd=cwd,
        start_new_session=start_new_session,
        process_group=process_group,
        pass_fds=pass_fds,
    )
    if text:
        options.update(text=True, encoding=encoding, errors=errors)
    return subprocess.Popen(  # nosec B603 # resolved argv, never a shell
        arguments,
        shell=False,
        close_fds=True,
        stdin=_stream(stdin),
        stdout=_stream(stdout),
        stderr=_stream(stderr),
        creationflags=creationflags,
        **options,
    )


async def spawn_async(
    argv: Sequence[str],
    *,
    stdin: Stream = DEVNULL,
    stdout: Stream = INHERIT,
    stderr: Stream = INHERIT,
    env: Mapping[str, str] | None = None,
    cwd: PathText | None = None,
    start_new_session: bool = False,
    process_group: int | None = None,
    pass_fds: Collection[int] = (),
    limit: int | None = None,
    native_executable_search: bool = False,
) -> Process:
    """Start a child on the running event loop and return without waiting.

    Parameters
    ----------
    argv : Sequence[str]
        Executable and arguments; see :func:`resolve_argv`.
    stdin : Stream, default=DEVNULL
        Child's standard input, as for :func:`spawn`; a pipe becomes an asyncio
        stream.
    stdout : Stream, default=INHERIT
        Child's standard output, as for :func:`spawn`; a pipe becomes an
        asyncio stream.
    stderr : Stream, default=INHERIT
        Child's standard error, as for :func:`spawn`; a pipe becomes an asyncio
        stream.
    env : Mapping[str, str] | None, default=None
        The child's complete environment; this process's when ``None``.
    cwd : PathText | None, default=None
        The child's working directory; this process's when ``None``.
    start_new_session : bool, default=False
        Start the child in a new session.
    process_group : int | None, default=None
        Start the child in this process group, ``0`` for a new group it leads;
        ``None`` keeps this process's group.
    pass_fds : Collection[int], default=()
        Descriptors the child keeps open besides its standard streams.
    limit : int | None, default=None
        Byte ceiling of each piped stream's buffer (asyncio's default when
        ``None``); a longer line raises when read.
    native_executable_search : bool, default=False
        Let the platform resolve the validated executable. Operator commands
        use this to preserve native launch errors such as permission denied.

    Returns
    -------
    Process
        The running child. The caller waits for it.

    Raises
    ------
    ValueError
        If ``limit`` is not a positive number of bytes.
    """
    arguments = (
        _validated_argv(argv) if native_executable_search else resolve_argv(argv, env=env, cwd=cwd)
    )
    options = _common(
        env=env,
        cwd=cwd,
        start_new_session=start_new_session,
        process_group=process_group,
        pass_fds=pass_fds,
    )
    if limit is not None:
        if isinstance(limit, bool) or limit <= 0:
            raise ValueError("limit must be a positive number of bytes")
        options["limit"] = limit
    import asyncio.subprocess

    return await asyncio.create_subprocess_exec(
        *arguments,
        stdin=_stream(stdin),
        stdout=_stream(stdout),
        stderr=_stream(stderr),
        close_fds=True,
        **options,
    )
