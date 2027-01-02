# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — Core's scope and status functions answer as the Lean model does
"""Hold the Python claim-scope and task-status functions to the proved Lean model.

``formal/lean/conformance.json`` is what the Lean model computes over an exhaustive
small domain; the ``formal`` workflow rebuilds it and fails on any difference.
Here the Python functions answer the same questions, so drift on either side
fails. The last two tests tie the ``[lean]`` tags of the coordination spec to the
theorems ``formal/lean/Axioms.lean`` checks, and hold the hosted build of the
proofs to a failure on every warning.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml
from tools.check_lean_axioms import claimed_theorems

from synapse_channel.core.lifecycle import can_transition
from synapse_channel.core.scoping import normalise_paths, paths_overlap, scopes_conflict

ROOT = Path(__file__).resolve().parent.parent
LEAN = ROOT / "formal" / "lean"


def _table() -> dict[str, Any]:
    table: dict[str, Any] = json.loads((LEAN / "conformance.json").read_text(encoding="utf-8"))
    assert table["schema"] == "synapse-lean-conformance.v1"
    return table


def _bits(values: list[bool]) -> str:
    return "".join("1" if value else "0" for value in values)


def test_paths_overlap_agrees_with_the_model() -> None:
    table = _table()
    paths = table["paths"]
    assert _bits([paths_overlap(a, b) for a in paths for b in paths]) == table["paths_overlap"]


def test_scopes_conflict_agrees_with_the_model() -> None:
    table = _table()
    trees, lists = table["worktrees"], table["scope_lists"]
    answers = [
        scopes_conflict(tree_a, list_a, tree_b, list_b)
        for tree_a in trees
        for list_a in lists
        for tree_b in trees
        for list_b in lists
    ]
    assert _bits(answers) == table["scopes_conflict"]


def test_can_transition_agrees_with_the_model() -> None:
    table = _table()
    statuses = table["statuses"]
    answers = [can_transition(current, target) for current in statuses for target in statuses]
    assert _bits(answers) == table["can_transition"]


def test_an_unknown_status_is_refused_in_either_position() -> None:
    statuses = _table()["statuses"]
    assert {"unknown", "", "DONE"} <= set(statuses)
    assert can_transition("unknown", "unknown") is False
    assert can_transition("unknown", "done") is False
    assert can_transition("done", "unknown") is False
    assert can_transition("", "") is False


def test_the_domain_reaches_the_separator_and_normalisation_edges() -> None:
    paths = _table()["paths"]
    for edge in ("ab", "a/b", "a\\b", " \\a ", "a/../b", "src2/x"):
        assert edge in paths
    for space in " \t\n\r\x0b\x0c":
        assert any(path != path.strip(space) for path in paths)
    assert paths_overlap("a", "ab") is False
    assert paths_overlap("src", "src2/x") is False
    assert paths_overlap(" \\a ", "z") is True


def test_widening_a_scope_never_loses_a_conflict() -> None:
    table = _table()
    trees, lists = table["worktrees"], table["scope_lists"]
    for tree_a in trees:
        for list_a in lists:
            widened = list(normalise_paths(list_a))
            for tree_b in trees:
                for list_b in lists:
                    if scopes_conflict(tree_a, list_a, tree_b, list_b):
                        assert scopes_conflict(tree_a, [""], tree_b, list_b)
                        assert scopes_conflict(tree_a, widened, tree_b, list_b)


def test_every_lean_tag_names_theorems_the_axiom_check_covers() -> None:
    spec = (ROOT / "docs" / "coordination-spec.md").read_text(encoding="utf-8")
    tagged = {
        match.group(1)
        for match in re.finditer(
            r"^### (INV-[A-Z]{2,3}-\d+)\b(.*?)(?=^### |^## )", spec, re.M | re.S
        )
        if "`[lean]`" in match.group(2)
    }
    page = (ROOT / "docs" / "formal-verification.md").read_text(encoding="utf-8")
    rows = {
        cells[1].strip(): set(re.findall(r"`(Synapse\.[\w.]+)`", cells[2]))
        for line in page.splitlines()
        if line.startswith("| ") and len(cells := line.split("|")) > 3
    }
    documented = {name for theorems in rows.values() for name in theorems}
    claimed = set(claimed_theorems((LEAN / "Axioms.lean").read_text(encoding="utf-8")))
    assert tagged == {"INV-ME-2", "INV-ME-3", "INV-ME-4", "INV-TS-1"}
    assert tagged <= rows.keys()
    assert all(rows[invariant] for invariant in tagged)
    assert documented == claimed


def test_the_hosted_build_of_the_proofs_fails_on_a_warning() -> None:
    """Lean only warns about ``sorry``, so the build must not pass over a warning."""
    text = (ROOT / ".github" / "workflows" / "formal.yml").read_text(encoding="utf-8")
    steps = [step for job in yaml.safe_load(text)["jobs"].values() for step in job["steps"]]
    builds = [step for step in steps if "leanprover/lean-action@" in step.get("uses", "")]
    assert [step["with"]["build-args"] for step in builds] == ["--wfail"]
