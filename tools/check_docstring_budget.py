# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — pydoclint docstring consistency budget
"""Hold the package's pydoclint findings to the ceilings recorded per rule.

Ruff's pydocstyle rules already require a docstring on every public object.
pydoclint checks that each docstring agrees with its signature: the documented
arguments, returns, yields, raised exceptions and class attributes. This tool
counts its findings over ``src`` for each rule and compares every count with
the ceiling in ``tools/docstring_budget.toml``. A count above its ceiling fails,
and so does a count below it, so a fix lowers the ceiling in the same change and
the budget only ever falls. There is no list of excused findings.

The checker options come from ``[tool.pydoclint]`` in ``pyproject.toml``, the
same table the ``pydoclint`` command reads.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
import tomllib
from collections import Counter
from collections.abc import Mapping, Sequence
from importlib import import_module
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUDGET = "tools/docstring_budget.toml"
SOURCE = "src"
_RULE = re.compile(r"DOC[0-9]{3}")


class DocstringBudgetError(Exception):
    """The budget, the checker configuration or a source file cannot be read."""


def _toml(path: Path) -> dict[str, object]:
    """Return the parsed TOML document at ``path``.

    Parameters
    ----------
    path : Path
        The TOML file to read.

    Returns
    -------
    dict[str, object]
        The document's top-level table.

    Raises
    ------
    DocstringBudgetError
        When the file is missing or is not valid TOML.
    """
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise DocstringBudgetError(f"cannot read {path}: {error}") from error


def checker_options(pyproject: Path) -> dict[str, object]:
    """Return pydoclint's visitor options from the ``[tool.pydoclint]`` table.

    Each option is written in the command's kebab case, such as
    ``skip-checking-short-docstrings``, and passed to the visitor in camel case.

    Parameters
    ----------
    pyproject : Path
        The project's ``pyproject.toml``.

    Returns
    -------
    dict[str, object]
        The visitor's keyword arguments.

    Raises
    ------
    DocstringBudgetError
        When the table is missing or is not a table.
    """
    tool = _toml(pyproject).get("tool")
    table = tool.get("pydoclint") if isinstance(tool, dict) else None
    if not isinstance(table, dict) or not table:
        raise DocstringBudgetError(f"{pyproject} has no [tool.pydoclint] table")
    options: dict[str, object] = {}
    for key, value in table.items():
        first, *rest = key.split("-")
        options[first + "".join(part.capitalize() for part in rest)] = value
    return options


def read_budget(path: Path) -> dict[str, int]:
    """Return the recorded ceiling of every rule with findings.

    Parameters
    ----------
    path : Path
        The budget file, whose ``[ceilings]`` table maps a rule code to a
        positive count.

    Returns
    -------
    dict[str, int]
        Each rule code with its ceiling.

    Raises
    ------
    DocstringBudgetError
        When the table is missing, a key is not a pydoclint rule code, or a
        ceiling is not a positive integer.
    """
    ceilings = _toml(path).get("ceilings")
    if not isinstance(ceilings, dict):
        raise DocstringBudgetError(f"{path} has no [ceilings] table")
    budget: dict[str, int] = {}
    for rule, ceiling in ceilings.items():
        if not _RULE.fullmatch(rule):
            raise DocstringBudgetError(f"{path}: {rule!r} is not a pydoclint rule code")
        if isinstance(ceiling, bool) or not isinstance(ceiling, int) or ceiling < 1:
            # A rule with no findings has no entry, so every ceiling is positive.
            raise DocstringBudgetError(f"{path}: {rule} must have a positive integer ceiling")
        budget[rule] = ceiling
    return budget


def measure(source: Path, options: Mapping[str, object]) -> Counter[str]:
    """Count pydoclint's findings per rule in every Python file under ``source``.

    Parameters
    ----------
    source : Path
        The directory whose ``.py`` files are checked.
    options : Mapping[str, object]
        The visitor's keyword arguments, from :func:`checker_options`.

    Returns
    -------
    Counter[str]
        The number of findings of each rule code.

    Raises
    ------
    DocstringBudgetError
        When a file cannot be read or parsed, or pydoclint refuses an option.
    """
    visitor_class = import_module("pydoclint.visitor").Visitor
    counts: Counter[str] = Counter()
    for path in sorted(source.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, UnicodeDecodeError, SyntaxError) as error:
            raise DocstringBudgetError(f"cannot parse {path}: {error}") from error
        try:
            visitor = visitor_class(**options)
        except TypeError as error:
            raise DocstringBudgetError(f"pydoclint refused an option: {error}") from error
        visitor.visit(tree)
        counts.update(str(violation.fullErrorCode) for violation in visitor.violations)
    return counts


def judge(counts: Mapping[str, int], budget: Mapping[str, int]) -> list[str]:
    """Return one problem for every rule whose count differs from its ceiling.

    Parameters
    ----------
    counts : Mapping[str, int]
        The measured findings per rule.
    budget : Mapping[str, int]
        The recorded ceiling per rule; a rule without one has a ceiling of 0.

    Returns
    -------
    list[str]
        The problems, in rule order; empty when every count equals its ceiling.
    """
    problems: list[str] = []
    for rule in sorted(set(counts) | set(budget)):
        found = counts.get(rule, 0)
        ceiling = budget.get(rule, 0)
        if found > ceiling:
            problems.append(f"{rule}: {found} findings exceed the ceiling of {ceiling}")
        elif found < ceiling:
            fix = f"lower its ceiling to {found}" if found else "remove its ceiling"
            problems.append(f"{rule}: {found} findings, below the ceiling of {ceiling}: {fix}")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    """Run the budget check and report the result.

    Parameters
    ----------
    argv : Sequence[str] | None
        The command-line arguments; ``None`` reads ``sys.argv``.

    Returns
    -------
    int
        0 when every count equals its ceiling, 1 when one differs, and 2 when
        the budget, the configuration or a source file cannot be read.
    """
    parser = argparse.ArgumentParser(
        description="Hold the package's pydoclint findings to their recorded ceilings."
    )
    parser.add_argument("--root", type=Path, default=ROOT, help="the repository root")
    arguments = parser.parse_args(argv)
    root: Path = arguments.root
    try:
        options = checker_options(root / "pyproject.toml")
        budget = read_budget(root / BUDGET)
        counts = measure(root / SOURCE, options)
    except DocstringBudgetError as error:
        print(f"docstring budget: {error}", file=sys.stderr)
        return 2
    problems = judge(counts, budget)
    for problem in problems:
        print(f"docstring budget: {problem}", file=sys.stderr)
    if problems:
        return 1
    total = sum(counts.values())
    print(f"docstring budget: {total} findings in {len(counts)} rules, every ceiling held")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
