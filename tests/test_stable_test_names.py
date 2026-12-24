# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the name of a test is the same in every process
"""No test takes its name from the load of the host.

pytest writes a number that a parametrised test receives into the name of the test. The guard
of ``hang_guard.py`` depends on the load at the start of the process, so such a name differs
between two processes: parallel workers refuse to run together, and a failed test is not found
when it is run again by its name.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import hang_guard

TESTS = Path(__file__).resolve().parent
OF_THE_LOAD = {name for name, value in vars(hang_guard).items() if isinstance(value, float)}


def _names(tree: ast.AST) -> set[str]:
    """Return every plain name that ``tree`` reads."""
    return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}


def _unstable(source: str) -> list[int]:
    """Return the lines of the parameter lists whose values depend on the load."""
    tree = ast.parse(source)
    dependent = set(OF_THE_LOAD)
    for node in tree.body:
        if isinstance(node, ast.Assign) and _names(node.value) & dependent:
            dependent |= {target.id for target in node.targets if isinstance(target, ast.Name)}
    return [
        call.lineno
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr in {"parametrize", "fixture"}
        and not any(keyword.arg == "ids" for keyword in call.keywords)
        and any(_names(value) & dependent for value in [*call.args, *_values(call)])
    ]


def _values(call: ast.Call) -> list[ast.expr]:
    """Return the values of the keyword arguments of ``call``."""
    return [keyword.value for keyword in call.keywords]


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        ('@pytest.mark.parametrize("a", [HANG_GUARD_SECONDS])\ndef test_a(a): ...', [1]),
        ("SHORT = HUB_ANSWER_SECONDS / 2\n@pytest.fixture(params=[SHORT])\ndef a(): ...", [2]),
        ('@pytest.mark.parametrize("a", [HANG_GUARD_SECONDS], ids=["x"])\ndef test(a): ...', []),
        ('@pytest.mark.parametrize("a", [20])\ndef test(a): return HANG_GUARD_SECONDS / a', []),
    ],
    ids=["list", "derived", "named", "divisor"],
)
def test_a_value_of_the_load_is_noticed_in_a_parameter_list(source: str, lines: list[int]) -> None:
    """The rule sees the guard and what a module derives from it, unless the test is named."""
    assert _unstable(source) == lines


def test_no_test_takes_its_name_from_the_load() -> None:
    """Every parameter list of the suite gives the same names on every host."""
    found = {
        f"{path.relative_to(TESTS).as_posix()}:{line}"
        for path in sorted(TESTS.rglob("*.py"))
        for line in _unstable(path.read_text(encoding="utf-8"))
    }
    assert found == set()
