# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — diff-scoped mutant gate
"""Run a diff-scoped mutant gate in a disposable worktree.

A mutant is killed only when the tests fail (exit 1). A mutant that does not
parse or compile is invalid, as is a collection or usage failure. A timeout is
unknown, never killed. The checkout's files are not modified. Where the system has
``prlimit``, the tests of a mutant get a limited amount of memory.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from synapse_channel.core import process_launch

_COMMAND_TIMEOUT_SECONDS = 120.0
"""Longest wait for one git command that names no deadline of its own."""

MEMORY_LIMIT_BYTES = 3 * 2**29
"""Address space that the tests of one mutant may take: 1.5 GiB.

A mutant can turn a loop into one that never ends and keeps what it makes. Without a
limit it fills the memory of the whole machine long before its time is over.
"""


def _run_captured(
    argv: Sequence[str],
    *,
    cwd: Path | None,
    env: dict[str, str] | None,
    capture_output: bool,
    text: Literal[True],
    timeout: float | None,
    check: bool,
) -> process_launch.CompletedProcess[str]:
    """Run one fixed command through the audited launcher, with closed input."""
    stream = process_launch.PIPE if capture_output else process_launch.INHERIT
    return process_launch.run(
        argv,
        timeout=_COMMAND_TIMEOUT_SECONDS if timeout is None else timeout,
        text=text,
        check=check,
        cwd=cwd,
        env=env,
        stdout=stream,
        stderr=stream,
    )


DEFAULT_COMMAND_RUNNER = _run_captured
"""The command runner; tests replace it to inject timeouts and failures."""

SURVIVED = "survived"
KILLED = "killed"
INVALID = "invalid"
UNKNOWN = "unknown"
EXEMPT = "exempt"

Runner = Callable[[Path, Sequence[str]], int]
Clock = Callable[[], float]


@dataclass(frozen=True)
class Mutant:
    """One line replacement inside a changed file."""

    path: str
    line: int
    replacement: str


@dataclass(frozen=True)
class Exemption:
    """An accepted equivalent mutant, anchored to a file and a line digest."""

    path: str
    line_digest: str
    reason: str
    accepted: bool


@dataclass(frozen=True)
class Outcome:
    """The gate's reading of one mutant."""

    path: str
    line: int
    status: str
    detail: str


@dataclass(frozen=True)
class GateReport:
    """Whether the gate passed, and the reading of each mutant."""

    passed: bool
    detail: str
    outcomes: tuple[Outcome, ...]
    checkout_unchanged: bool


def classify_exit(rc: int) -> str:
    """Map a pytest status to survived, killed, invalid, or unknown."""
    if rc < 0:
        return UNKNOWN
    if rc == 0:
        return SURVIVED
    if rc == 1:
        return KILLED
    if rc in {2, 3, 4, 5}:
        return INVALID
    return INVALID


def source_compiles(tree: ast.Module, path: str) -> bool:
    """Return whether ``compile`` accepts an already parsed tree."""
    try:
        compile(tree, path, "exec")
    except (SyntaxError, ValueError, TypeError):
        return False
    return True


def source_is_valid(source: str, path: str) -> bool:
    """Return whether ``source`` parses and compiles."""
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError:
        return False
    return source_compiles(tree, path)


def changed_new_lines(before: str, after: str) -> frozenset[int]:
    """Return one-based line numbers added or replaced in ``after``."""
    lines: set[int] = set()
    matcher = difflib.SequenceMatcher(a=before.splitlines(), b=after.splitlines())
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in {"replace", "insert"}:
            lines.update(range(j1 + 1, j2 + 1))
    return frozenset(lines)


def executable_lines(source: str) -> frozenset[int]:
    """Return lines that belong to a statement, ignoring comments and blanks."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return frozenset()
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt):
            end = node.end_lineno or node.lineno
            lines.update(range(node.lineno, end + 1))
    return frozenset(lines)


def line_anchor(source: str, line: int) -> str:
    """Return the digest of the statement that covers ``line`` and that line."""
    tree = ast.parse(source)
    chosen: ast.stmt | None = None
    span = 10**9
    for node in ast.walk(tree):
        if not isinstance(node, ast.stmt):
            continue
        end = node.end_lineno or node.lineno
        width = end - node.lineno
        if node.lineno <= line <= end and width < span:
            chosen = node
            span = width
    text = source.splitlines()[line - 1] if 0 < line <= len(source.splitlines()) else ""
    body = ast.dump(chosen) if chosen is not None else ""
    return hashlib.sha256(f"{body}\n{text}".encode()).hexdigest()


def order_tests(relative: str, tests: Sequence[str]) -> tuple[str, ...]:
    """Put the mutated module's own tests first, then the rest in given order."""
    stem = Path(relative).stem
    primary = [name for name in tests if stem in name]
    rest = [name for name in tests if stem not in name]
    return tuple(primary + rest)


def operator_mutants(source: str, lines: frozenset[int]) -> tuple[Mutant, ...]:
    """Flip one comparison or boolean on each changed executable line."""
    rows = source.splitlines()
    found: list[Mutant] = []
    for line in sorted(lines):
        if line < 1 or line > len(rows):
            continue
        text = rows[line - 1]
        if "==" in text:
            found.append(Mutant("", line, text.replace("==", "!=", 1)))
        elif "return True" in text:
            found.append(Mutant("", line, text.replace("return True", "return False", 1)))
    return tuple(found)


def snapshot(root: Path) -> dict[str, bytes]:
    """Return the bytes of every file under ``root`` except git metadata."""
    found: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if ".git" in path.parts or not path.is_file():
            continue
        found[path.relative_to(root).as_posix()] = path.read_bytes()
    return found


@dataclass
class _Output:
    """Text captured from one command."""

    returncode: int
    stdout: str
    stderr: str


def _timed_out(exc: BaseException) -> bool:
    """Return whether ``exc`` is a process timeout."""
    return type(exc).__name__ == "TimeoutExpired"


def _command(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> _Output:
    """Run one command from a resolved path and capture its text."""
    program = argv[0]
    if program == "git":
        resolved = shutil.which("git")
        if resolved is None:
            return _Output(127, "", "")
        program = resolved
    try:
        completed = DEFAULT_COMMAND_RUNNER(
            [program, *argv[1:]],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception as exc:
        if _timed_out(exc):
            return _Output(-1, "", "")
        raise
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    return _Output(completed.returncode, stdout, stderr)


def _with_memory_limit(argv: Sequence[str]) -> list[str]:
    """Return ``argv`` behind ``prlimit``, or as it is on a system without that program."""
    limiter = shutil.which("prlimit")
    return [limiter, f"--as={MEMORY_LIMIT_BYTES}", *argv] if limiter else list(argv)


def pytest_runner(work: Path, tests: Sequence[str], *, timeout: float = 60.0) -> int:
    """Run pytest in ``work`` and return its status, or -1 on timeout.

    The run stops at the first failure, because one failed test decides it. A test that
    asks for more memory than ``MEMORY_LIMIT_BYTES`` fails with ``MemoryError``. When the
    program keeps what it took, pytest itself may find no memory to report that failure and
    end with an internal error of the same name. Such a run counts as a failed test.

    Parameters
    ----------
    work:
        Disposable worktree whose tests are collected.
    tests:
        Pytest node ids, in the order the caller chose.
    timeout:
        Seconds granted to the test process. The default is one minute.
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = str(work / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    pytest = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-o", "addopts="]
    completed = _command(
        _with_memory_limit([*pytest, "--no-cov", "-q", "-x", *tests]),
        cwd=work,
        env=env,
        timeout=timeout,
    )
    internal = "INTERNALERROR> MemoryError"
    unreported = any(line.startswith(internal) for line in completed.stdout.splitlines())
    return 1 if unreported else completed.returncode


def _show(checkout: Path, base: str, relative: str) -> str | None:
    """Return the base blob, or None when the path is new."""
    completed = _command(["git", "-C", str(checkout), "show", f"{base}:{relative}"])
    if completed.returncode != 0:
        return None
    return completed.stdout


def _scope(checkout: Path, base: str, relative: str, current: str) -> frozenset[int]:
    """Return changed executable lines of ``relative``."""
    previous = _show(checkout, base, relative)
    if previous is None:
        return executable_lines(current)
    return changed_new_lines(previous, current) & executable_lines(current)


def _exempt(mutant: Mutant, source: str, exemptions: Sequence[Exemption]) -> bool:
    """Return whether an accepted exemption still matches this line."""
    digest = line_anchor(source, mutant.line)
    return any(
        item.accepted and item.path == mutant.path and item.line_digest == digest and item.reason
        for item in exemptions
    )


def plant(root: Path, relative: str, line: int, replacement: str) -> str:
    """Replace one line under ``root`` and return the new source."""
    path = root / relative
    rows = path.read_text(encoding="utf-8").splitlines()
    rows[line - 1] = replacement
    text = "\n".join(rows) + "\n"
    path.write_text(text, encoding="utf-8")
    return text


def _files_visible(path: Path) -> bool:
    """Return whether ``path`` is a clean checkout of its HEAD."""
    completed = _command(["git", "-C", str(path), "status", "--porcelain"])
    return completed.returncode == 0 and completed.stdout == ""


def _wait_until_visible(path: Path) -> bool:
    """Give a slow filesystem time to show the worktree files."""
    for _attempt in range(40):
        if _files_visible(path):
            return True
        time.sleep(0.05)
    return False


def _add_worktree(checkout: Path) -> Path:
    """Create a detached worktree of ``HEAD`` and return its path."""
    path = Path(tempfile.mkdtemp(prefix="mutant-gate-"))
    completed = _command(
        ["git", "-C", str(checkout), "worktree", "add", "--detach", str(path), "HEAD"]
    )
    if completed.returncode != 0 or not _wait_until_visible(path):
        shutil.rmtree(path, ignore_errors=True)
        raise RuntimeError(completed.stderr.strip() or "the worktree could not be created")
    return path


def _drop_worktree(checkout: Path, path: Path) -> None:
    """Remove a worktree without touching the checkout's source files."""
    _command(["git", "-C", str(checkout), "worktree", "remove", "--force", str(path)])
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


@contextmanager
def disposable_worktree(checkout: Path) -> Iterator[Path]:
    """Yield a detached worktree of ``HEAD`` and remove it afterwards.

    Parameters
    ----------
    checkout:
        Git checkout whose ``HEAD`` the worktree holds.

    Yields
    ------
    Path
        Root of the worktree.

    Raises
    ------
    RuntimeError
        If git cannot create the worktree.
    """
    path = _add_worktree(checkout)
    try:
        yield path
    finally:
        _drop_worktree(checkout, path)


def _run(
    runner: Runner,
    work: Path,
    tests: Sequence[str],
    *,
    timeout: float,
    clock: Clock,
) -> str:
    """Run tests once and classify the status, including a late clock."""
    started = clock()
    try:
        rc = runner(work, tests)
    except TimeoutError:
        return UNKNOWN
    if clock() - started > timeout:
        return UNKNOWN
    return classify_exit(rc)


def _one_mutant(
    checkout: Path,
    work: Path,
    mutant: Mutant,
    tests: Sequence[str],
    *,
    runner: Runner,
    timeout: float,
    clock: Clock,
) -> Outcome:
    """Validate, plant, and run one mutant. Invalid mutants are not executed."""
    current = (checkout / mutant.path).read_text(encoding="utf-8")
    rows = current.splitlines()
    if mutant.line < 1 or mutant.line > len(rows):
        return Outcome(mutant.path, mutant.line, INVALID, "the line is outside the file")
    rows[mutant.line - 1] = mutant.replacement
    mutated = "\n".join(rows) + "\n"
    if not source_is_valid(mutated, mutant.path):
        return Outcome(mutant.path, mutant.line, INVALID, "the mutant does not compile")
    plant(work, mutant.path, mutant.line, mutant.replacement)
    status = _run(runner, work, order_tests(mutant.path, tests), timeout=timeout, clock=clock)
    if status == KILLED:
        detail = "a test failed"
    elif status == SURVIVED:
        detail = "the tests stayed green"
    elif status == UNKNOWN:
        detail = "the run timed out"
    else:
        detail = "the tests did not run"
    return Outcome(mutant.path, mutant.line, status, detail)


def _apply_mutants(
    checkout: Path,
    work: Path,
    mutants: Sequence[Mutant],
    tests: Sequence[str],
    *,
    base: str,
    budget: int,
    exemptions: Sequence[Exemption],
    runner: Runner,
    timeout: float,
    clock: Clock,
) -> tuple[Path, tuple[Outcome, ...], bool, str]:
    """Run in-scope mutants up to the budget and return the latest worktree."""
    outcomes: list[Outcome] = []
    passed = True
    detail = ""
    ran = 0
    for mutant in mutants:
        source = (checkout / mutant.path).read_text(encoding="utf-8")
        if _exempt(mutant, source, exemptions):
            outcomes.append(
                Outcome(
                    mutant.path,
                    mutant.line,
                    EXEMPT,
                    "an equivalent mutant is accepted",
                )
            )
            continue
        scope = _scope(checkout, base, mutant.path, source)
        if mutant.line not in scope:
            outcomes.append(
                Outcome(
                    mutant.path,
                    mutant.line,
                    INVALID,
                    "the line is not a changed statement",
                )
            )
            continue
        if ran >= budget:
            break
        ran += 1
        _drop_worktree(checkout, work)
        work = _add_worktree(checkout)
        outcome = _one_mutant(
            checkout,
            work,
            mutant,
            tests,
            runner=runner,
            timeout=timeout,
            clock=clock,
        )
        outcomes.append(outcome)
        if outcome.status in {SURVIVED, UNKNOWN}:
            passed = False
            detail = outcome.detail
    return work, tuple(outcomes), passed, detail


def run_gate(
    checkout: Path,
    mutants: Sequence[Mutant],
    tests: Sequence[str],
    *,
    base: str = "HEAD^",
    budget: int = 20,
    timeout: float = 30.0,
    exemptions: Sequence[Exemption] = (),
    runner: Runner | None = None,
    clock: Clock | None = None,
) -> GateReport:
    """Run the baseline, then each in-scope mutant, without writing the checkout.

    A survivor or an unknown result fails the gate. An invalid mutant does not.
    """
    active = runner or (lambda work, selected: pytest_runner(work, selected, timeout=timeout))
    now = clock or time.monotonic
    before = snapshot(checkout)
    outcomes: tuple[Outcome, ...] = ()
    detail = ""
    passed = True
    try:
        work = _add_worktree(checkout)
        try:
            baseline = _run(active, work, tests, timeout=timeout, clock=now)
            if baseline != SURVIVED:
                return GateReport(
                    False,
                    "the baseline is not green",
                    (),
                    before == snapshot(checkout),
                )
            work, outcomes, passed, detail = _apply_mutants(
                checkout,
                work,
                mutants,
                tests,
                base=base,
                budget=budget,
                exemptions=exemptions,
                runner=active,
                timeout=timeout,
                clock=now,
            )
        finally:
            _drop_worktree(checkout, work)
    except RuntimeError as exc:
        return GateReport(False, str(exc), outcomes, snapshot(checkout) == before)
    unchanged = snapshot(checkout) == before
    if not unchanged:
        passed = False
        detail = "the gate wrote into the checkout"
    return GateReport(passed, detail, outcomes, unchanged)
