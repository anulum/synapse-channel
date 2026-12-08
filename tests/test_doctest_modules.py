# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the documented examples in the source run and stay true
"""Run every documented example in ``src/`` as a doctest and keep the list complete.

``tools/doctest_modules.txt`` lists the modules whose docstrings carry ``>>>``
examples. Each listed module's examples must exist and pass; a module that gains
an example without being listed fails here, so no example goes unchecked. The CI
lint job runs the same list through ``pytest --doctest-modules`` as well.
"""

from __future__ import annotations

import ast
import doctest
import importlib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LISTING = ROOT / "tools" / "doctest_modules.txt"


def _listed() -> list[str]:
    lines = LISTING.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line and not line.startswith("#")]


def _module_name(path: str) -> str:
    return path.removeprefix("src/").removesuffix(".py").replace("/", ".")


@pytest.mark.parametrize("path", _listed())
def test_every_listed_example_runs_and_holds(path: str) -> None:
    module = importlib.import_module(_module_name(path))
    result = doctest.testmod(module, optionflags=doctest.ELLIPSIS, verbose=False)
    assert result.attempted > 0, f"{path} is listed but has no example"
    assert result.failed == 0


def _has_example(source: str) -> bool:
    """Return whether any docstring in ``source`` holds a ``>>>`` example line."""
    tree = ast.parse(source)
    nodes = [tree] + [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    ]
    return any(
        line.lstrip().startswith(">>> ")
        for node in nodes
        if (docstring := ast.get_docstring(node, clean=False))
        for line in docstring.splitlines()
    )


def test_every_module_with_an_example_is_listed() -> None:
    with_examples = {
        str(path.relative_to(ROOT))
        for path in (ROOT / "src").rglob("*.py")
        if _has_example(path.read_text(encoding="utf-8"))
    }
    assert with_examples == set(_listed())
    assert _listed() == sorted(_listed())


def test_a_prompt_inside_a_plain_string_is_not_an_example() -> None:
    assert _has_example('def f() -> None:\n    """Show.\n\n    >>> f()\n    """\n')
    assert not _has_example('PROMPT = ">>> "\n')


def test_the_ci_lint_job_runs_the_listed_doctests() -> None:
    """The step exists in the lint job exactly as written: named, unconditional, the whole list."""
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = re.search(r"\n  lint:\n(.*?)(?=\n  [a-z0-9_-]+:\n)", workflow, re.DOTALL)
    assert job is not None
    step = (
        "      - name: Doctests of the documented examples\n"
        "        run: |\n"
        "          mapfile -t modules < <(grep -v '^#' tools/doctest_modules.txt)\n"
        '          [ "${#modules[@]}" -gt 0 ] || '
        '{ echo "::error::tools/doctest_modules.txt lists no module"; exit 1; }\n'
        "          python -m pytest --doctest-modules -p no:cacheprovider -o addopts= "
        '"${modules[@]}"\n'
        "      - "
    )
    assert step in job.group(1)
