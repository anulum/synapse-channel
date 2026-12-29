# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — mutation testing of chosen modules against recorded floors
"""Test chosen modules by changing them and running their own tests.

A target names one module, the tests that must notice a change in it, and the
smallest share of changes they have to notice. Each mutant is one change of one
operator or constant, made in the syntax tree. It is written into a disposable
worktree of ``HEAD``, so the checkout is not modified and work that is not
committed is not measured.

A mutant is killed only when a test fails. It survives when the tests pass, is
invalid when they cannot run, and is unknown when they exceed the time limit.
Where the system has ``prlimit``, a mutant that never stops taking memory is
killed by its limit, before it takes the memory of the machine.
The kill rate is ``killed / (killed + survived + unknown)``. A target fails when
the rate is below its floor, or when its tests do not pass without a mutant.

Usage::

    python -m tools.mutation_gate --config tools/mutation_targets.toml --report DIR
    python -m tools.mutation_gate --config tools/mutation_targets.toml --target auth
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
import tomllib
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path

from tools.diff_mutant_gate import (
    INVALID,
    KILLED,
    SURVIVED,
    UNKNOWN,
    classify_exit,
    disposable_worktree,
    pytest_runner,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
EXCLUDED = "pragma: no cover"
"""A statement with this mark is not mutated, because no test reaches it."""

COMPARISONS: Mapping[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
}
"""Each comparison and its mutant. An order moves by its boundary, the case tests miss."""

ARITHMETIC: Mapping[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Add,
    ast.FloorDiv: ast.Mult,
    ast.LShift: ast.RShift,
    ast.RShift: ast.LShift,
    ast.BitAnd: ast.BitOr,
    ast.BitOr: ast.BitAnd,
}
"""Each arithmetic or bit operator and its mutant."""


class TargetError(ValueError):
    """The configuration does not describe targets that can be measured."""


@dataclass(frozen=True)
class Target:
    """One module, the tests that guard it, and the smallest accepted kill rate."""

    name: str
    module: str
    tests: tuple[str, ...]
    floor: Fraction
    timeout: float


@dataclass(frozen=True)
class ModuleMutant:
    """One changed operator or constant and the whole module that has it."""

    line: int
    change: str
    source: str


@dataclass(frozen=True)
class Reading:
    """What the tests made of one mutant."""

    line: int
    change: str
    status: str


@dataclass(frozen=True)
class TargetReport:
    """The readings of one target and whether it holds its floor."""

    name: str
    module: str
    passed: bool
    detail: str
    readings: tuple[Reading, ...]


@dataclass(frozen=True)
class _Edit:
    """One attribute of the tree that becomes another value."""

    line: int
    owner: ast.AST
    field: str
    value: object
    change: str


def _is_excluded(node: ast.AST, rows: Sequence[str]) -> bool:
    """Return whether ``node`` is a statement that coverage leaves out."""
    return isinstance(node, ast.stmt) and EXCLUDED in rows[node.lineno - 1]


def _behaviour(node: ast.AST, rows: Sequence[str]) -> Iterator[ast.AST]:
    """Yield the nodes that run, without type annotations and excluded statements."""
    if _is_excluded(node, rows):
        return
    yield node
    for field, value in ast.iter_fields(node):
        if field in {"annotation", "returns"}:
            continue
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, ast.AST):
                yield from _behaviour(child, rows)


def _comparison_edits(node: ast.Compare) -> Iterator[_Edit]:
    """Yield one edit for each comparison of a chain."""
    for index, operator in enumerate(node.ops):
        swapped = COMPARISONS[type(operator)]
        value = [*node.ops[:index], swapped(), *node.ops[index + 1 :]]
        change = f"{type(operator).__name__} -> {swapped.__name__}"
        yield _Edit(node.lineno, node, "ops", value, change)


def _operator_edits(node: ast.AST) -> Iterator[_Edit]:
    """Yield the edits of a boolean, negating or arithmetic operator."""
    if isinstance(node, ast.BoolOp):
        joined = ast.Or if isinstance(node.op, ast.And) else ast.And
        change = f"{type(node.op).__name__} -> {joined.__name__}"
        yield _Edit(node.lineno, node, "op", joined(), change)
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        doubled = ast.UnaryOp(op=ast.Not(), operand=node.operand)
        yield _Edit(node.lineno, node, "operand", doubled, "Not -> removed")
    elif isinstance(node, ast.BinOp | ast.AugAssign) and type(node.op) in ARITHMETIC:
        other = ARITHMETIC[type(node.op)]
        change = f"{type(node.op).__name__} -> {other.__name__}"
        yield _Edit(node.lineno, node, "op", other(), change)


def _constant_edits(node: ast.Constant) -> Iterator[_Edit]:
    """Yield the edit of a truth value or a whole number."""
    if isinstance(node.value, bool):
        yield _Edit(node.lineno, node, "value", not node.value, f"{node.value} -> {not node.value}")
    elif isinstance(node.value, int):
        raised = node.value + 1
        yield _Edit(node.lineno, node, "value", raised, f"{node.value} -> {raised}")


def _edits(node: ast.AST) -> Iterator[_Edit]:
    """Yield every edit of one node."""
    if isinstance(node, ast.Compare):
        yield from _comparison_edits(node)
    elif isinstance(node, ast.Constant):
        yield from _constant_edits(node)
    else:
        yield from _operator_edits(node)


def module_mutants(source: str) -> tuple[ModuleMutant, ...]:
    """Return every mutant of a module, in the order of its syntax tree.

    Parameters
    ----------
    source:
        Text of the module.

    Returns
    -------
    tuple[ModuleMutant, ...]
        One mutant for each operator or constant that can change. Each one
        carries the whole changed module, written back from the syntax tree.
    """
    tree = ast.parse(source)
    rows = source.splitlines()
    found: list[ModuleMutant] = []
    for edit in [edit for node in _behaviour(tree, rows) for edit in _edits(node)]:
        original = getattr(edit.owner, edit.field)
        setattr(edit.owner, edit.field, edit.value)
        found.append(ModuleMutant(edit.line, edit.change, ast.unparse(tree) + "\n"))
        setattr(edit.owner, edit.field, original)
    return tuple(found)


def _text(entry: Mapping[str, object], key: str) -> str:
    """Return a text of one target, or refuse the configuration."""
    value = entry.get(key)
    if not isinstance(value, str) or not value:
        raise TargetError(f"a target needs the text {key!r}")
    return value


def _tests(entry: Mapping[str, object], name: str) -> tuple[str, ...]:
    """Return the tests of one target, or refuse the configuration."""
    value = entry.get("tests")
    names = value if isinstance(value, list) else []
    tests = tuple(item for item in names if isinstance(item, str) and item)
    if not tests or len(tests) != len(names):
        raise TargetError(f"target {name!r} needs a list of tests")
    return tests


def _floor(entry: Mapping[str, object], name: str) -> Fraction:
    """Return the floor of one target as an exact share between 0 and 1."""
    try:
        floor = Fraction(_text(entry, "floor"))
    except (ValueError, ZeroDivisionError) as error:
        raise TargetError(f"target {name!r} needs a floor such as '41/43'") from error
    if not 0 < floor <= 1:
        raise TargetError(f"target {name!r} has a floor outside 0 to 1")
    return floor


def _target(entry: object, root: Path) -> Target:
    """Return one target after checking that its files exist."""
    if not isinstance(entry, dict):
        raise TargetError("each target is a table")
    name = _text(entry, "name")
    module = _text(entry, "module")
    tests = _tests(entry, name)
    missing = [path for path in (module, *tests) if not (root / path).is_file()]
    if missing:
        raise TargetError(f"target {name!r} names a file that does not exist: {missing[0]}")
    timeout = entry.get("timeout")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        raise TargetError(f"target {name!r} needs a timeout in whole seconds")
    return Target(name, module, tests, _floor(entry, name), float(timeout))


def load_targets(config: Path, root: Path) -> tuple[Target, ...]:
    """Read the targets from a TOML file.

    Parameters
    ----------
    config:
        File with one ``[[target]]`` table for each module.
    root:
        Repository that holds the modules and the tests.

    Returns
    -------
    tuple[Target, ...]
        The targets in the order of the file.

    Raises
    ------
    TargetError
        If the file cannot be read, names no target, repeats a name, or
        describes a target that cannot be measured.
    """
    try:
        document = tomllib.loads(config.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise TargetError(f"the configuration cannot be read: {error}") from error
    entries = document.get("target")
    if not isinstance(entries, list) or not entries:
        raise TargetError("the configuration names no target")
    targets = tuple(_target(entry, root) for entry in entries)
    repeated = [name for name, count in Counter(item.name for item in targets).items() if count > 1]
    if repeated:
        raise TargetError(f"the configuration repeats the target {repeated[0]!r}")
    return targets


def kill_rate(readings: Sequence[Reading]) -> tuple[int, int]:
    """Return the killed mutants and all mutants that count."""
    counts = Counter(reading.status for reading in readings)
    return counts[KILLED], counts[KILLED] + counts[SURVIVED] + counts[UNKNOWN]


def _judge(target: Target, readings: tuple[Reading, ...]) -> TargetReport:
    """Compare the kill rate of a target with its floor."""
    killed, counted = kill_rate(readings)
    if counted == 0:
        return TargetReport(target.name, target.module, False, "no mutant could be run", readings)
    invalid = sum(reading.status == INVALID for reading in readings)
    detail = f"killed {killed}/{counted}, floor {target.floor}, invalid {invalid}"
    passed = Fraction(killed, counted) >= target.floor
    return TargetReport(target.name, target.module, passed, detail, readings)


def run_target(checkout: Path, target: Target) -> TargetReport:
    """Run the tests of a target against each mutant of its module.

    Parameters
    ----------
    checkout:
        Git checkout whose ``HEAD`` is measured. Its files are not modified.
    target:
        Module, tests, floor and time limit.

    Returns
    -------
    TargetReport
        One reading for each mutant. It has none when the tests do not pass
        without a mutant.
    """
    with disposable_worktree(checkout) as work:
        if pytest_runner(work, target.tests, timeout=target.timeout) != 0:
            detail = "the tests do not pass without a mutant"
            return TargetReport(target.name, target.module, False, detail, ())
        module = work / target.module
        readings: list[Reading] = []
        for mutant in module_mutants(module.read_text(encoding="utf-8")):
            module.write_text(mutant.source, encoding="utf-8")
            status = classify_exit(pytest_runner(work, target.tests, timeout=target.timeout))
            readings.append(Reading(mutant.line, mutant.change, status))
    return _judge(target, tuple(readings))


def render(report: TargetReport) -> str:
    """Return the result of one target and each mutant that was not killed."""
    lines = [f"{'pass' if report.passed else 'FAIL'} {report.name}: {report.detail}"]
    lines += [
        f"  {reading.status} {report.module}:{reading.line} {reading.change}"
        for reading in report.readings
        if reading.status != KILLED
    ]
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    """Return the command line of the gate."""
    parser = argparse.ArgumentParser(description="Mutation testing against recorded floors.")
    parser.add_argument("--config", type=Path, required=True, help="TOML file with the targets")
    parser.add_argument("--target", action="append", default=[], help="run only this target")
    parser.add_argument("--report", type=Path, help="directory for one JSON report per target")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="checkout to measure")
    return parser


def _selected(targets: Sequence[Target], names: Sequence[str]) -> tuple[Target, ...]:
    """Return the named targets, or all of them when none is named."""
    unknown = sorted(set(names) - {target.name for target in targets})
    if unknown:
        raise TargetError(f"the configuration has no target {unknown[0]!r}")
    return tuple(target for target in targets if not names or target.name in names)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the chosen targets and return 0, 1 for a failed target, or 2 for a bad input."""
    arguments = _parser().parse_args(argv)
    try:
        chosen = _selected(load_targets(arguments.config, arguments.root), arguments.target)
    except TargetError as error:
        print(f"mutation gate: {error}", file=sys.stderr)
        return 2
    passed = True
    for target in chosen:
        report = run_target(arguments.root, target)
        passed = passed and report.passed
        print(render(report), flush=True)
        if arguments.report is not None:
            arguments.report.mkdir(parents=True, exist_ok=True)
            text = json.dumps(asdict(report), indent=2, ensure_ascii=False) + "\n"
            (arguments.report / f"{target.name}.json").write_text(text, encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
