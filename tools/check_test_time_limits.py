# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — hold the fixed time limits of tests to a recorded, falling ceiling
"""Hold the fixed time limits of tests to a recorded budget that only falls.

A test that waits five seconds for something that must happen passes on an idle
machine and fails sound code on a busy one. Such a wait belongs under the
shared guard of ``tests/hang_guard.py``, which is taken from the host that runs
the tests. This tool finds the waits that state their own number instead and
compares their count with the ceiling in ``tools/test_time_limits.toml``, for
each kind:

- ``process``: ``subprocess.run`` and its relatives, and ``communicate``;
- ``wait``: ``asyncio.wait_for`` and the methods ``wait``, ``join`` and ``result``;
- ``loop``: a loop that looks again until ``deadline = clock() + seconds``;
- ``helper``: a number that a function of the tests has as the default of a parameter
  that ends in one of the waits above, or that a test hands to such a parameter;
- ``client``: in the tests of ``clients/`` a ``Date.now() + n``, a ``timeout: n``
  (also ``testTimeout`` and ``hookTimeout``) and a block that ends with ``}, n)``, in
  milliseconds, for which ``clients/cockpit/test/hostTime.ts`` holds the guard.

A count above its ceiling fails, and so does a count below it, so a repair
lowers the ceiling in the same change. Not counted are a limit of a minute or
more, a limit under a second, which is a poll, and a wait that is expected to
expire: one inside ``pytest.raises`` or ``suppress``, one whose ``try`` handles
a timeout, and one whose result is compared with false or none. A loop that only
its deadline ends watches for that long, and a deadline of the wall clock is
data for the program; neither counts.

Usage::

    python -m tools.check_test_time_limits
    python -m tools.check_test_time_limits --list wait
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
import tomllib
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUDGET = "tools/test_time_limits.toml"
SOURCE = "tests"
KINDS = ("process", "wait", "loop", "helper", "client")
CLIENT_SOURCES = ("clients/*/test/**/*", "clients/*/e2e/**/*", "clients/*/*.config.*")
"""The client tests and the settings of their runners; installed packages are not among them."""
LONG_ENOUGH = 60.0
"""A limit from here on is a guard against a hang, whoever states it."""
POLL = 1.0
"""A limit below this looks again soon or shows that something does not happen."""

PYTHON_GUARD = "HANG_GUARD_SECONDS of tests/hang_guard.py"
CLIENT_GUARD = "HANG_GUARD_MS of clients/cockpit/test/hostTime.ts"

_RUNS = frozenset({"run", "call", "check_call", "check_output"})
_WAITS = frozenset({"wait", "join", "result"})
_EXPIRY = ("raises", "suppress")
_CLIENT_SUFFIXES = frozenset({".ts", ".tsx", ".cts", ".mts", ".js", ".mjs", ".cjs"})
_CLIENT_LIMIT = re.compile(
    r"Date\.now\(\) \+ (\d[\d_]*)"
    r"|\b(?:timeout|testTimeout|hookTimeout): (\d[\d_]*)"
    r"|^\s*\}, (\d[\d_]*)\)"
)
_CLOCK = re.compile(r"^(?!time\.time\(\)$).*(?:monotonic|perf_counter|\.time)\(\)$")

_Parents = Mapping[ast.AST, ast.AST]
_Function = ast.FunctionDef | ast.AsyncFunctionDef
_Helpers = Mapping[str, Mapping[str, int | None]]
"""The functions that wait: for each one its limits, with the position of those that have one."""


class TimeLimitError(Exception):
    """The budget or a test file cannot be read."""


@dataclass(frozen=True, slots=True)
class Limit:
    """One wait that states its own number of seconds.

    Attributes
    ----------
    path : Path
        The test file.
    line : int
        The line of the call.
    kind : str
        One of :data:`KINDS`.
    seconds : float
        The stated limit.
    """

    path: Path
    line: int
    kind: str
    seconds: float


def read_budget(path: Path) -> dict[str, int]:
    """Return the recorded ceiling of every kind that still has findings.

    Parameters
    ----------
    path : Path
        The budget file, whose ``[ceilings]`` table maps a kind to a positive count.

    Returns
    -------
    dict[str, int]
        Each kind with its ceiling.

    Raises
    ------
    TimeLimitError
        When the file or its table cannot be read, a key is not a known kind, or
        a ceiling is not a positive integer.
    """
    try:
        ceilings = tomllib.loads(path.read_text(encoding="utf-8")).get("ceilings")
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise TimeLimitError(f"cannot read {path}: {error}") from error
    if not isinstance(ceilings, dict):
        raise TimeLimitError(f"{path} has no [ceilings] table")
    for kind, ceiling in ceilings.items():
        if kind not in KINDS:
            raise TimeLimitError(f"{path}: {kind!r} is not one of {', '.join(KINDS)}")
        if type(ceiling) is not int or ceiling < 1:
            raise TimeLimitError(f"{path}: {kind} must have a positive integer ceiling")
    return ceilings


def _number(node: ast.expr | None) -> float | None:
    """Return the value of a number written in the source, or ``None``."""
    value = node.value if isinstance(node, ast.Constant) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _seconds(node: ast.expr | None, constants: Mapping[str, float]) -> float | None:
    """Return the number that is written there or that a module constant names."""
    return constants.get(node.id) if isinstance(node, ast.Name) else _number(node)


def _constants(tree: ast.Module) -> dict[str, float]:
    """Return the module's names that are bound to a plain number."""
    found: dict[str, float] = {}
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        value = _number(node.value)
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if value is not None:
            found.update({target.id: value for target in targets if isinstance(target, ast.Name)})
    return found


def _waits(call: ast.Call) -> tuple[str, int | None] | None:
    """Return a wait's kind and the position of its limit, or ``None`` for another call."""
    if not isinstance(call.func, ast.Attribute):
        return None
    owner, name = ast.unparse(call.func.value), call.func.attr
    if name == "communicate":
        return "process", 1
    if owner == "subprocess":
        return ("process", None) if name in _RUNS else None
    if owner == "asyncio":
        return {"wait_for": ("wait", 1), "wait": ("wait", None)}.get(name)
    return ("wait", 0) if name in _WAITS else None


def _argument(call: ast.Call, name: str, position: int | None) -> ast.expr | None:
    """Return what the call hands to one parameter, or ``None`` when it hands nothing."""
    limit = next((word.value for word in call.keywords if word.arg == name), None)
    if limit is None and position is not None and len(call.args) > position:
        limit = call.args[position]
    return limit


def _limit_names(function: _Function) -> set[str]:
    """Return the names whose value ends as the limit of a wait inside ``function``."""
    found: set[str] = set()
    for node in ast.walk(function):
        limit: ast.expr | None = None
        if isinstance(node, ast.Call):
            _, position = _waits(node) or ("", None)
            limit = _argument(node, "timeout", position)
        elif isinstance(node, ast.BinOp) and isinstance(node.right, ast.Name):
            limit = node.right if _CLOCK.match(ast.unparse(node.left)) else None
        if isinstance(limit, ast.Name):
            found.add(limit.id)
    return found


def _waiting_helpers(tree: ast.Module) -> dict[str, dict[str, int | None]]:
    """Return the functions at the top of a file that take the limit of a wait."""
    helpers: dict[str, dict[str, int | None]] = {}
    for function in tree.body:
        if not isinstance(function, _Function) or function.name.startswith("test_"):
            continue
        names, given = _limit_names(function), function.args
        places: dict[str, int | None] = {
            one.arg: place for place, one in enumerate([*given.posonlyargs, *given.args])
        }
        places.update({one.arg: None for one in given.kwonlyargs})
        if limits := {name: place for name, place in places.items() if name in names}:
            helpers[function.name] = limits
    return helpers


def _defaults(function: _Function) -> Iterator[tuple[str, ast.expr]]:
    """Yield the name and the default of every parameter that has one."""
    given = function.args
    placed = reversed([*given.posonlyargs, *given.args])
    for one, value in zip(placed, reversed(given.defaults), strict=False):
        yield one.arg, value
    for one, default in zip(given.kwonlyargs, given.kw_defaults, strict=True):
        if default is not None:
            yield one.arg, default


def _known_helpers(tree: ast.Module, shared: Mapping[str, _Helpers]) -> _Helpers:
    """Return the waiting functions a file can call by name: its own and the imported ones."""
    known: dict[str, Mapping[str, int | None]] = dict(_waiting_helpers(tree))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            helpers = shared.get(node.module.rpartition(".")[2], {})
            for one in (one for one in node.names if one.name in helpers):
                known[one.asname or one.name] = helpers[one.name]
    return known


def _default_limits(
    tree: ast.Module, constants: Mapping[str, float]
) -> Iterator[tuple[int, float]]:
    """Yield the line and the seconds of every limit that a function has as a default."""
    for function in (node for node in ast.walk(tree) if isinstance(node, _Function)):
        stated = {name: _seconds(value, constants) for name, value in _defaults(function)}
        names = _limit_names(function) if any(stated.values()) else set()
        for name, seconds in stated.items():
            if seconds is not None and name in names:
                yield function.lineno, seconds


def _handed_limits(
    tree: ast.Module, constants: Mapping[str, float], parents: _Parents, known: _Helpers
) -> Iterator[tuple[int, float]]:
    """Yield the line and the seconds of every limit that is handed to a waiting function."""
    for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
        limits = known.get(call.func.id, {}) if isinstance(call.func, ast.Name) else {}
        for name, place in limits.items():
            seconds = _seconds(_argument(call, name, place), constants)
            if seconds is not None and not _may_expire(call, parents):
                yield call.lineno, seconds


def _denied(node: ast.AST) -> bool:
    """Return whether an expression holds when the value inside it is false or none."""
    if isinstance(node, ast.UnaryOp):
        return isinstance(node.op, ast.Not)
    return isinstance(node, ast.Compare) and any(
        isinstance(other, ast.Constant) and other.value in (False, None)
        for other in node.comparators
    )


def _allows_expiry(block: ast.AST, inner: ast.AST) -> bool:
    """Return whether ``block`` expects or handles a timeout of its part ``inner``."""
    if isinstance(block, (ast.With, ast.AsyncWith)):
        managers = [ast.unparse(item.context_expr) for item in block.items]
        return any(word in manager for word in _EXPIRY for manager in managers)
    return (
        isinstance(block, ast.Try)
        and inner in block.body
        and any(
            handler.type is not None and "Timeout" in ast.unparse(handler.type)
            for handler in block.handlers
        )
    )


def _may_expire(call: ast.Call, parents: _Parents) -> bool:
    """Return whether the test expects the wait to end without what it waits for."""
    inner: ast.AST = call
    in_statement = True
    while (outer := parents.get(inner)) is not None:
        in_statement = in_statement and not isinstance(inner, ast.stmt)
        if (in_statement and _denied(outer)) or _allows_expiry(outer, inner):
            return True
        inner = outer
    return False


def _deadline(node: ast.AST, constants: Mapping[str, float]) -> tuple[str, float] | None:
    """Return the name and the seconds of ``name = clock() + seconds``, or ``None``."""
    if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.BinOp):
        return None
    target, seconds = node.targets[0], _seconds(node.value.right, constants)
    if seconds is None or not isinstance(target, ast.Name):
        return None
    started = isinstance(node.value.op, ast.Add) and _CLOCK.match(ast.unparse(node.value.left))
    return (target.id, seconds) if started else None


def _ends_early(loop: ast.While, name: str) -> bool:
    """Return whether something else than the deadline ``name`` can end a loop that uses it."""
    parts = list(ast.walk(loop))
    if not any(isinstance(part, ast.Name) and part.id == name for part in parts):
        return False
    leaves = any(isinstance(part, (ast.Break, ast.Return, ast.Raise)) for part in parts)
    window = isinstance(loop.test, ast.Compare) and name in ast.unparse(loop.test)
    return leaves or not window


def _looks_again(node: ast.AST, name: str, parents: _Parents) -> bool:
    """Return whether a loop in the function of ``node`` waits for something until ``name``."""
    scope = node
    while scope in parents and not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        scope = parents[scope]
    return any(isinstance(one, ast.While) and _ends_early(one, name) for one in ast.walk(scope))


def _loops(
    tree: ast.Module, constants: Mapping[str, float], parents: _Parents
) -> Iterator[tuple[int, float]]:
    """Yield the line and the seconds of every deadline that a waiting loop uses."""
    for node in ast.walk(tree):
        found = _deadline(node, constants)
        if isinstance(node, ast.stmt) and found and _looks_again(node, found[0], parents):
            yield node.lineno, found[1]


def _parsed(path: Path) -> ast.Module:
    """Return the syntax tree of a test file; raise ``TimeLimitError`` when it has none."""
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, UnicodeDecodeError, SyntaxError) as error:
        raise TimeLimitError(f"cannot parse {path}: {error}") from error


def limits_in(path: Path, shared: Mapping[str, _Helpers] | None = None) -> Iterator[Limit]:
    """Yield every wait in one test file that states its own number of seconds.

    Parameters
    ----------
    path : Path
        The Python file to read.
    shared : Mapping[str, Mapping[str, Mapping[str, int | None]]] | None
        The waiting functions of the modules that a test can import, by the name of
        the module; ``None`` when only the file itself is known.

    Yields
    ------
    Limit
        One counted wait, in the order of the syntax tree, loops and helpers last.

    Raises
    ------
    TimeLimitError
        When the file cannot be read or parsed.
    """
    tree = _parsed(path)
    constants = _constants(tree)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
        found = _waits(call)
        if found is None:
            continue
        kind, position = found
        seconds = _seconds(_argument(call, "timeout", position), constants)
        if seconds is None or not POLL <= seconds < LONG_ENOUGH or _may_expire(call, parents):
            continue
        yield Limit(path, call.lineno, kind, seconds)
    known = _known_helpers(tree, shared or {})
    others = [
        *(("loop", *found) for found in _loops(tree, constants, parents)),
        *(("helper", *found) for found in _default_limits(tree, constants)),
        *(("helper", *found) for found in _handed_limits(tree, constants, parents, known)),
    ]
    for kind, line, seconds in others:
        if POLL <= seconds < LONG_ENOUGH:
            yield Limit(path, line, kind, seconds)


def client_limits_in(path: Path) -> Iterator[Limit]:
    """Yield every wait in one client test file that states its own number of milliseconds.

    Parameters
    ----------
    path : Path
        The TypeScript or JavaScript file to read.

    Yields
    ------
    Limit
        One counted wait, in the order of the lines.

    Raises
    ------
    TimeLimitError
        When the file cannot be read.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise TimeLimitError(f"cannot read {path}: {error}") from error
    for number, line in enumerate(lines, start=1):
        for match in _CLIENT_LIMIT.finditer(line):
            seconds = int(match[match.lastindex or 0].replace("_", "")) / 1000
            if POLL <= seconds < LONG_ENOUGH:
                yield Limit(path, number, "client", seconds)


def limits_of(root: Path) -> list[Limit]:
    """Return every counted wait of a repository, the Python tests first.

    Parameters
    ----------
    root : Path
        The repository root.

    Returns
    -------
    list[Limit]
        The waits, file by file in the order of the paths.

    Raises
    ------
    TimeLimitError
        When a test file cannot be read or parsed.
    """
    clients = {path for pattern in CLIENT_SOURCES for path in root.glob(pattern)}
    tests = sorted((root / SOURCE).rglob("*.py"))
    modules = [path for path in tests if not path.name.startswith("test_")]
    shared = {path.stem: _waiting_helpers(_parsed(path)) for path in modules}
    return [
        *(limit for path in tests for limit in limits_in(path, shared)),
        *(
            limit
            for path in sorted(clients)
            if path.suffix in _CLIENT_SUFFIXES
            for limit in client_limits_in(path)
        ),
    ]


def judge(counts: Mapping[str, int], budget: Mapping[str, int]) -> list[str]:
    """Return one problem for every kind whose count differs from its ceiling.

    Parameters
    ----------
    counts : Mapping[str, int]
        The measured waits of each kind.
    budget : Mapping[str, int]
        The recorded ceiling of each kind; a kind without one has a ceiling of 0.

    Returns
    -------
    list[str]
        The problems, in the order of :data:`KINDS`; empty when all counts agree.
    """
    problems: list[str] = []
    for kind in KINDS:
        found, ceiling = counts.get(kind, 0), budget.get(kind, 0)
        if found > ceiling:
            guard = CLIENT_GUARD if kind == "client" else PYTHON_GUARD
            problems.append(
                f"{kind}: {found} fixed limits exceed the ceiling of {ceiling}; use "
                f"{guard} (--list {kind} names them)"
            )
        elif found < ceiling:
            fix = f"lower its ceiling to {found}" if found else "remove its ceiling"
            problems.append(f"{kind}: {found} fixed limits, below the ceiling of {ceiling}: {fix}")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    """Run the budget check, or list the waits of one kind.

    Parameters
    ----------
    argv : Sequence[str] | None
        The command-line arguments; ``None`` reads ``sys.argv``.

    Returns
    -------
    int
        0 when every count equals its ceiling or the list was printed, 1 when a
        count differs, and 2 when the budget or a test file cannot be read.
    """
    parser = argparse.ArgumentParser(description="Hold the fixed time limits of tests to a budget.")
    parser.add_argument("--root", type=Path, default=ROOT, help="the repository root")
    parser.add_argument("--list", choices=KINDS, help="print the waits of one kind and stop")
    arguments = parser.parse_args(argv)
    root: Path = arguments.root
    try:
        limits = limits_of(root)
        budget = read_budget(root / BUDGET)
    except TimeLimitError as error:
        print(f"test time limits: {error}", file=sys.stderr)
        return 2
    if arguments.list:
        for limit in limits:
            if limit.kind == arguments.list:
                print(f"{limit.path.relative_to(root)}:{limit.line}: {limit.seconds:g} s")
        return 0
    problems = judge(Counter(limit.kind for limit in limits), budget)
    for problem in problems:
        print(f"test time limits: {problem}", file=sys.stderr)
    if not problems:
        print(f"test time limits: {len(limits)} fixed limits left, every ceiling held")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
