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
- ``wait``: ``asyncio.wait_for``, ``asyncio.timeout`` and the methods ``wait``, ``join``,
  ``poll``, ``result`` and ``wait_until_ready``, called or handed to ``asyncio.to_thread``;
- ``loop``: a loop that looks again until ``deadline = clock() + seconds``, or while
  ``clock() - started < seconds``;
- ``elapsed``: an ``assert`` that a measured time, ``clock() - started``, stayed below a
  number, however small the number is; processor time is not such a clock;
- ``pauses``: a loop over ``range(n)`` that looks, sleeps for a fixed time and looks again,
  however short it is: its limit is the number of its pauses times their length;
- ``helper``: a number that a function of the tests has as the default of a parameter
  that ends in one of the waits above, or that a test hands to such a parameter;
- ``keyword``: a number that any other call takes as ``timeout``, ``timeout_seconds`` or
  a name that ends with one of them, such as the limit of an HTTP client, a socket or a
  function of the package;
- ``client``: in the tests of ``clients/`` a ``Date.now() + n``, a ``timeout: n``
  (also ``testTimeout`` and ``hookTimeout``) and a block that ends with ``}, n)``, in
  milliseconds, for which ``clients/cockpit/test/hostTime.ts`` holds the guard.

A count above its ceiling fails, and so does a count below it, so a repair
lowers the ceiling in the same change. Not counted are a limit of a minute or
more, a limit under a second, which is a poll (but not under ``elapsed`` and
``pauses``), and a wait that is expected to expire: one inside ``pytest.raises`` or ``suppress``,
one whose ``try`` handles a timeout, and one whose result is compared with false
or none, unless an ``if`` then raises an error. A loop that only its deadline
ends watches for that long, and a deadline of the wall clock is data for the
program; neither counts.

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
KINDS = ("process", "wait", "loop", "elapsed", "pauses", "helper", "keyword", "client")
CLIENT_SOURCES = ("clients/*/test/**/*", "clients/*/e2e/**/*", "clients/*/*.config.*")
"""The client tests and the settings of their runners; installed packages are not among them."""
LONG_ENOUGH = 60.0
"""A limit from here on is a guard against a hang, whoever states it."""
POLL = 1.0
"""A limit below this looks again soon or shows that something does not happen."""

PYTHON_GUARD = "HANG_GUARD_SECONDS of tests/hang_guard.py"
CLIENT_GUARD = "HANG_GUARD_MS of clients/cockpit/test/hostTime.ts"

_SHORT_COUNTS = frozenset({"elapsed", "pauses"})
_RUNS = frozenset({"run", "call", "check_call", "check_output"})
_WAITS = frozenset({"wait", "join", "poll", "result", "wait_until_ready"})
_EXPIRY = ("raises", "suppress")
_LIMIT_NAMES = ("timeout", "timeout_seconds")
_CLIENT_SUFFIXES = frozenset({".ts", ".tsx", ".cts", ".mts", ".js", ".mjs", ".cjs"})
_CLIENT_LIMIT = re.compile(
    r"Date\.now\(\) \+ (\d[\d_]*)"
    r"|\b(?:timeout|testTimeout|hookTimeout): (\d[\d_]*)"
    r"|^\s*\}, (\d[\d_]*)\)"
)
_CLOCK = re.compile(r"^(?!time\.time\(\)$).*(?:monotonic|perf_counter|\.time)\(\)$")

_Parents = Mapping[ast.AST, ast.AST]
_Nodes = Sequence[ast.AST]
"""Every node of one file in the order of the walk, which is the slow part and done once."""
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
    value, name = call.func.value, call.func.attr
    owner = value.id if isinstance(value, ast.Name) else ""
    if name == "communicate":
        return "process", 1
    if owner == "subprocess":
        return ("process", None) if name in _RUNS else None
    if owner == "asyncio":
        in_thread = call.args[0] if name == "to_thread" and call.args else None
        if isinstance(in_thread, ast.Attribute) and in_thread.attr in _WAITS:
            return "wait", 1
        limited = {"wait_for": ("wait", 1), "wait": ("wait", None), "timeout": ("wait", 0)}
        return limited.get(name)
    return ("wait", 0) if name in _WAITS else None


def _argument(call: ast.Call, name: str, position: int | None) -> ast.expr | None:
    """Return what the call hands to one parameter, or ``None`` when it hands nothing."""
    limit = next((word.value for word in call.keywords if word.arg == name), None)
    if limit is None and position is not None and len(call.args) > position:
        limit = call.args[position]
    return limit


def _names_a_limit(word: ast.keyword) -> bool:
    """Return whether a call takes this argument as ``timeout`` or under a name such as that."""
    return word.arg is not None and word.arg.endswith(_LIMIT_NAMES)


def _limit_names(function: _Function) -> set[str]:
    """Return the names whose value ends as the limit of a wait inside ``function``."""
    limits: list[ast.expr | None] = []
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            _, position = _waits(node) or ("", None)
            limits.append(_argument(node, "timeout", position))
            limits += [word.value for word in node.keywords if _names_a_limit(word)]
        elif isinstance(node, ast.BinOp) and _CLOCK.match(ast.unparse(node.left)):
            limits.append(node.right)
    return {limit.id for limit in limits if isinstance(limit, ast.Name)}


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


def _known_helpers(tree: ast.Module, nodes: _Nodes, shared: Mapping[str, _Helpers]) -> _Helpers:
    """Return the waiting functions a file can call by name: its own and the imported ones."""
    known: dict[str, Mapping[str, int | None]] = dict(_waiting_helpers(tree))
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and node.module:
            helpers = shared.get(node.module.rpartition(".")[2], {})
            for one in (one for one in node.names if one.name in helpers):
                known[one.asname or one.name] = helpers[one.name]
    return known


def _default_limits(nodes: _Nodes, constants: Mapping[str, float]) -> Iterator[tuple[int, float]]:
    """Yield the line and the seconds of every limit that a function has as a default."""
    for function in (node for node in nodes if isinstance(node, _Function)):
        stated = {name: _seconds(value, constants) for name, value in _defaults(function)}
        names = _limit_names(function) if any(stated.values()) else set()
        for name, seconds in stated.items():
            if seconds is not None and name in names:
                yield function.lineno, seconds


def _handed_limits(
    nodes: _Nodes, constants: Mapping[str, float], parents: _Parents, known: _Helpers
) -> Iterator[tuple[int, float]]:
    """Yield the line and the seconds of every limit that is handed to a waiting function."""
    for call in (node for node in nodes if isinstance(node, ast.Call)):
        limits = known.get(call.func.id, {}) if isinstance(call.func, ast.Name) else {}
        for name, place in limits.items():
            seconds = _seconds(_argument(call, name, place), constants)
            if seconds is not None and not _may_expire(call, parents):
                yield call.lineno, seconds


def _named_limits(
    nodes: _Nodes, constants: Mapping[str, float], parents: _Parents, known: _Helpers
) -> Iterator[tuple[int, float]]:
    """Yield the line and the seconds of every limit that another call takes by its name."""
    for call in (node for node in nodes if isinstance(node, ast.Call)):
        words = [word.value for word in call.keywords if _names_a_limit(word)]
        found = [(value.lineno, _seconds(value, constants)) for value in words]
        name = ast.unparse(call.func).rpartition(".")[2] if found else ""
        if not found or name in known or name == "TimeoutExpired" or _waits(call):
            continue
        for line, seconds in found:
            if seconds is not None and not _may_expire(call, parents):
                yield line, seconds


def _denied(node: ast.AST) -> bool:
    """Return whether an expression holds when the value inside it is false or none."""
    if isinstance(node, ast.UnaryOp):
        return isinstance(node.op, ast.Not)
    return isinstance(node, ast.Compare) and any(
        isinstance(other, ast.Constant) and (other.value is False or other.value is None)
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


def _refuses(statement: ast.AST) -> bool:
    """Return whether an ``if`` ends the test with an error of its own."""
    return isinstance(statement, ast.If) and any(
        isinstance(one, ast.Raise) for one in statement.body
    )


def _may_expire(call: ast.Call, parents: _Parents) -> bool:
    """Return whether the test expects the wait to end without what it waits for."""
    inner: ast.AST = call
    denied = False
    while (outer := parents.get(inner)) is not None:
        in_statement = not isinstance(inner, ast.stmt)
        denied = in_statement and (denied or _denied(outer))
        if denied and isinstance(outer, ast.stmt) and not _refuses(outer):
            return True
        if _allows_expiry(outer, inner):
            return True
        inner = outer
    return False


def _called_waits(
    nodes: _Nodes, constants: Mapping[str, float], parents: _Parents
) -> Iterator[tuple[str, int, float]]:
    """Yield the kind, the line and the seconds of every wait that is called with its limit."""
    for call in (node for node in nodes if isinstance(node, ast.Call)):
        kind, position = _waits(call) or ("", None)
        seconds = _seconds(_argument(call, "timeout", position), constants) if kind else None
        if seconds is not None and not _may_expire(call, parents):
            yield kind, call.lineno, seconds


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


def _elapsed(loop: ast.While, constants: Mapping[str, float]) -> float | None:
    """Return the seconds of ``while clock() - started < seconds``, or ``None``."""
    test = loop.test
    if not isinstance(test, ast.Compare) or not isinstance(test.left, ast.BinOp):
        return None
    spent, before = test.left, isinstance(test.ops[0], (ast.Lt, ast.LtE))
    counts = isinstance(spent.op, ast.Sub) and _CLOCK.match(ast.unparse(spent.left))
    return _seconds(test.comparators[0], constants) if before and counts else None


def _loops(
    nodes: _Nodes, constants: Mapping[str, float], parents: _Parents
) -> Iterator[tuple[int, float]]:
    """Yield the line and the seconds of every deadline that a waiting loop uses."""
    for loop in (node for node in nodes if isinstance(node, ast.While)):
        seconds = _elapsed(loop, constants)
        leaves = any(isinstance(one, (ast.Break, ast.Return, ast.Raise)) for one in ast.walk(loop))
        if seconds is not None and leaves:
            yield loop.lineno, seconds
    for node in nodes:
        found = _deadline(node, constants)
        if isinstance(node, ast.stmt) and found and _looks_again(node, found[0], parents):
            yield node.lineno, found[1]


def _measured_times(nodes: _Nodes) -> tuple[set[str], set[str]]:
    """Return the names bound to a reading of a clock, and those bound to a time that passed."""
    bound = [
        (node.targets[0].id, node.value)
        for node in nodes
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
    ]
    readings = {name for name, value in bound if _CLOCK.match(ast.unparse(value))}
    return readings, {name for name, value in bound if _passed(value, readings, set())}


def _passed(node: ast.expr, readings: set[str], times: set[str]) -> bool:
    """Return whether an expression is the time that passed since a moment."""
    if isinstance(node, ast.Name):
        return node.id in times
    if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Sub):
        return False
    end = ast.unparse(node.left)
    return end in readings or _CLOCK.match(end) is not None


def _time_ceilings(nodes: _Nodes, constants: Mapping[str, float]) -> Iterator[tuple[int, float]]:
    """Yield the line and the seconds of every assertion that something took less than that."""
    readings, times = _measured_times(nodes)
    asserted = [one for node in nodes if isinstance(node, ast.Assert) for one in ast.walk(node)]
    for test in (one for one in asserted if isinstance(one, ast.Compare)):
        sides = [test.left, *test.comparators]
        for order, spent, limit in zip(test.ops, sides, sides[1:], strict=False):
            seconds = _seconds(limit, constants)
            below = isinstance(order, (ast.Lt, ast.LtE)) and _passed(spent, readings, times)
            if seconds and below:
                yield test.lineno, seconds


def _own_nodes(node: ast.AST) -> Iterator[ast.AST]:
    """Yield the nodes below ``node`` without those of the functions that it defines."""
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            yield child
            yield from _own_nodes(child)


def _pause(node: ast.AST, constants: Mapping[str, float]) -> float:
    """Return the seconds of a sleep of fixed length, and zero for anything else."""
    if not isinstance(node, ast.Call) or not node.args:
        return 0.0
    sleeps = ast.unparse(node.func).rpartition(".")[2] == "sleep"
    return (_seconds(node.args[0], constants) or 0.0) if sleeps else 0.0


def _counted_pauses(nodes: _Nodes, constants: Mapping[str, float]) -> Iterator[tuple[int, float]]:
    """Yield the line and the seconds of every loop that looks again a fixed number of times."""
    for loop in (node for node in nodes if isinstance(node, ast.For)):
        turns = loop.iter
        if not isinstance(turns, ast.Call) or ast.unparse(turns.func) != "range":
            continue
        own = tuple(_own_nodes(loop))
        times = _seconds(turns.args[-1], constants) if len(turns.args) == 1 else None
        seconds = (times or 0.0) * sum(_pause(node, constants) for node in own)
        if seconds and any(isinstance(node, (ast.Break, ast.Return)) for node in own):
            yield loop.lineno, seconds


def _parsed(path: Path) -> ast.Module:
    """Return the syntax tree of a test file; raise ``TimeLimitError`` when it has none."""
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, UnicodeDecodeError, SyntaxError) as error:
        raise TimeLimitError(f"cannot parse {path}: {error}") from error


def _walked(tree: ast.Module) -> tuple[_Nodes, _Parents]:
    """Return the nodes of a file in the order of ``ast.walk``, and the node above each one."""
    nodes: list[ast.AST] = [tree]
    parents: dict[ast.AST, ast.AST] = {}
    for node in nodes:
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, ast.expr_context):
                nodes.append(child)
                parents[child] = node
    return nodes, parents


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
    nodes, parents = _walked(tree)
    constants = _constants(tree)
    known = _known_helpers(tree, nodes, shared or {})
    stated = [
        *_called_waits(nodes, constants, parents),
        *(("elapsed", *found) for found in _time_ceilings(nodes, constants)),
        *(("pauses", *found) for found in _counted_pauses(nodes, constants)),
        *(("loop", *found) for found in _loops(nodes, constants, parents)),
        *(("helper", *found) for found in _default_limits(nodes, constants)),
        *(("helper", *found) for found in _handed_limits(nodes, constants, parents, known)),
        *(("keyword", *found) for found in _named_limits(nodes, constants, parents, known)),
    ]
    for kind, line, seconds in stated:
        if (0.0 if kind in _SHORT_COUNTS else POLL) <= seconds < LONG_ENOUGH:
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
