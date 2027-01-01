# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — refuse a number check that a large integer leaves as an exception
"""Refuse a number check that a large integer leaves as an exception.

``isinstance(value, (int, float))`` admits an integer of any size, and
``float(value)`` and ``math.isfinite(value)`` then raise ``OverflowError`` for
one that no float can hold. A document decoded from JSON can carry such a
number. This tool finds both calls in the package when the same function only
checked their argument to be a number, or only to be no boolean. ``finite_number``
and ``finite_float`` of :mod:`synapse_channel.core.finite_numbers` answer ``None``
in that case and are the repair.

A call is right, and not reported, where a handler of its ``try`` covers
``OverflowError``, and where the tests before it leave only a float: after
``isinstance(value, float) and``, after ``isinstance(value, int) or``, in the
branch of such a test, and below a branch for integers that always leaves.

The tool reads one function at a time and compares expressions as they are
written. It does not see a second name for the same value, a check in a caller
or in an outer function, a new value under the old name, ``match`` or a
comparison of ``type(value)``. A value that the function never tested is left
to the type checker.

Usage::

    python -m tools.check_number_reads
"""

from __future__ import annotations

import argparse
import ast
import os
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "src"
_READS = frozenset({"float", "isfinite", "math.isfinite"})
_HANDLERS = frozenset({"OverflowError", "ArithmeticError", "Exception", "BaseException"})
_LEAVES = (ast.Return, ast.Raise, ast.Continue, ast.Break)
_Function = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda
_Found = Iterator[tuple[int, str, str]]


class NumberReadError(Exception):
    """A source file or a folder cannot be read, or the package holds none."""


def _names(node: ast.expr) -> frozenset[str]:
    """Return the type names in ``(int, float)``, ``int | float`` or ``int``."""
    if isinstance(node, ast.Tuple):
        return frozenset().union(*(_names(item) for item in node.elts))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _names(node.left) | _names(node.right)
    return frozenset({ast.unparse(node)})


def _tested(node: ast.AST) -> tuple[str, frozenset[str]] | None:
    """Return the value and the types of an ``isinstance`` call, or ``None``."""
    if (
        isinstance(node, ast.Call)
        and ast.unparse(node.func) == "isinstance"
        and len(node.args) == 2
    ):
        return ast.unparse(node.args[0]), _names(node.args[1])
    return None


def _floats(test: ast.expr, outcome: bool) -> frozenset[str]:
    """Return what can only be a float once ``test`` gave ``outcome``."""
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return _floats(test.operand, not outcome)
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And) == outcome:
        return frozenset().union(*(_floats(value, outcome) for value in test.values))
    found = _tested(test)
    if found is not None and found[1] == ({"float"} if outcome else {"int"}):
        return frozenset({found[0]})
    return frozenset()


def _handled(node: ast.Try) -> bool:
    """Return whether a handler of ``node`` takes ``OverflowError``."""
    return any(item.type is None or bool(_names(item.type) & _HANDLERS) for item in node.handlers)


def _block(body: Sequence[ast.stmt], floats: frozenset[str]) -> _Found:
    """Yield the open calls of a list of statements."""
    for line in body:
        yield from _open(line, floats)
        if isinstance(line, ast.If) and isinstance(line.body[-1], _LEAVES) and not line.orelse:
            floats |= _floats(line.test, outcome=False)


def _branches(node: ast.If | ast.IfExp | ast.While, floats: frozenset[str]) -> _Found:
    """Yield the open calls of a test and of both of its branches."""
    yield from _open(node.test, floats)
    for part, outcome in ((node.body, True), (node.orelse, False)):
        known = floats | _floats(node.test, outcome)
        yield from _block(part, known) if isinstance(part, list) else _open(part, known)


def _chain(node: ast.BoolOp, floats: frozenset[str]) -> _Found:
    """Yield the open calls of ``and`` or ``or``, each after the tests before it."""
    for value in node.values:
        yield from _open(value, floats)
        floats |= _floats(value, outcome=isinstance(node.op, ast.And))


def _parts(node: ast.AST, floats: frozenset[str]) -> _Found:
    """Yield the open calls below a node that decides nothing about a value."""
    for _, field in ast.iter_fields(node):
        if isinstance(field, ast.AST):
            yield from _open(field, floats)
        elif isinstance(field, list) and field and isinstance(field[0], ast.stmt):
            yield from _block(field, floats)
        elif isinstance(field, list):
            for item in field:
                if isinstance(item, ast.AST):
                    yield from _open(item, floats)


def _open(node: ast.AST, floats: frozenset[str]) -> _Found:
    """Yield line, text and argument of each call that nothing before it covers."""
    if isinstance(node, _Function):
        return
    if isinstance(node, (ast.If, ast.IfExp, ast.While)):
        yield from _branches(node, floats)
    elif isinstance(node, ast.BoolOp):
        yield from _chain(node, floats)
    elif isinstance(node, ast.Try) and _handled(node):
        for part in (*node.handlers, *node.orelse, *node.finalbody):
            yield from _open(part, floats)
    else:
        if isinstance(node, ast.Call) and ast.unparse(node.func) in _READS and len(node.args) == 1:
            argument = ast.unparse(node.args[0])
            if argument not in floats:
                yield node.lineno, ast.unparse(node), argument
        yield from _parts(node, floats)


def _own(scope: ast.AST) -> Iterator[ast.AST]:
    """Yield every node of ``scope`` that is not inside a function of its own."""
    waiting = list(ast.iter_child_nodes(scope))
    while waiting:
        node = waiting.pop()
        yield node
        if not isinstance(node, _Function):
            waiting.extend(ast.iter_child_nodes(node))


def number_reads(source: str) -> Iterator[tuple[int, str]]:
    """Yield the line and the text of each call that a large integer can break.

    Parameters
    ----------
    source : str
        Text of one Python module.

    Yields
    ------
    tuple[int, str]
        Line number and call, in the order of the lines.
    """
    tree = ast.parse(source)
    found: set[tuple[int, str]] = set()
    for scope in [tree, *(node for node in ast.walk(tree) if isinstance(node, _Function))]:
        tests = [test for node in _own(scope) if (test := _tested(node)) is not None]
        numbers = {value for value, kinds in tests if "int" in kinds or kinds == {"bool"}}
        calls = _parts(scope, frozenset())
        found |= {(line, call) for line, call, argument in calls if argument in numbers}
    yield from sorted(found)


def _modules(folder: Path) -> list[Path]:
    """Return every Python file below ``folder``; a folder that stays closed is an error."""

    def refuse(error: OSError) -> None:
        raise NumberReadError(f"{error.filename} cannot be read: {error}") from error

    return sorted(
        Path(place) / name
        for place, _, names in os.walk(folder, onerror=refuse)
        for name in names
        if name.endswith(".py")
    )


def check(root: Path) -> list[str]:
    """Return one line for each call found below ``root/src``.

    Parameters
    ----------
    root : Path
        Root of the repository.

    Returns
    -------
    list[str]
        ``path:line: call`` for every finding; empty when there is none.

    Raises
    ------
    NumberReadError
        When there is no module to read, a folder that stays closed, or a module
        that is not valid Python.
    """
    paths = _modules(root / SOURCE)
    if not paths:
        raise NumberReadError(f"no Python file below {root / SOURCE}")
    lines = []
    for path in paths:
        name = path.relative_to(root).as_posix()
        try:
            found = list(number_reads(path.read_text(encoding="utf-8")))
        except (OSError, SyntaxError, ValueError) as exc:
            raise NumberReadError(f"{name} cannot be read: {exc}") from exc
        lines += [f"{name}:{line}: {call}" for line, call in found]
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    """Run the check: 0 when clean, 1 with findings, 2 when it could not read.

    Parameters
    ----------
    argv : Sequence[str] | None, default=None
        Command-line arguments; the process arguments when ``None``.

    Returns
    -------
    int
        Process exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root")
    root = parser.parse_args(argv).root
    try:
        found = check(root)
    except NumberReadError as exc:
        print(f"number reads: {exc}", file=sys.stderr)
        return 2
    for line in found:
        print(line)
    if found:
        print("use finite_number or finite_float of synapse_channel.core.finite_numbers")
        return 1
    print("number reads: every checked number has an answer for a large integer")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
