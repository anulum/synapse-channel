# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the Lean axiom check refuses anything the kernel did not prove
"""Exercise ``tools/check_lean_axioms.py`` on reports and sources, without Lean."""

from __future__ import annotations

from pathlib import Path

import pytest
from tools.check_lean_axioms import claimed_theorems, main, parse_report, problems

CLAIMS = "import SynapseFormal\n#print axioms Synapse.A.one\n#print axioms Synapse.A.two\n"
CLEAN = (
    "'Synapse.A.one' depends on axioms: [propext, Classical.choice, Quot.sound]\n"
    "'Synapse.A.two' does not depend on any axioms\n"
)


def test_a_report_of_standard_axioms_only_passes() -> None:
    assert claimed_theorems(CLAIMS) == ["Synapse.A.one", "Synapse.A.two"]
    assert parse_report(CLEAN)["Synapse.A.two"] == frozenset()
    assert problems(CLEAN, CLAIMS, {"A.lean": "theorem one : True := trivial\n"}) == []


@pytest.mark.parametrize(
    "axiom", ["sorryAx", "Lean.ofReduceBool", "Lean.trustCompiler", "Synapse.myAxiom"]
)
def test_any_other_axiom_fails(axiom: str) -> None:
    report = CLEAN.replace("[propext, Classical.choice", f"[propext, {axiom}, Classical.choice")
    assert problems(report, CLAIMS, {}) == [f"Synapse.A.one: depends on {axiom}"]


def test_a_report_split_across_lines_is_still_read() -> None:
    report = CLEAN.replace("[propext, Classical.choice", "[propext,\n  sorryAx, Classical.choice")
    assert problems(report, CLAIMS, {}) == ["Synapse.A.one: depends on sorryAx"]


def test_a_claimed_theorem_missing_from_the_report_fails() -> None:
    report = CLEAN.splitlines()[0] + "\n"
    assert problems(report, CLAIMS, {}) == ["Synapse.A.two: missing from the axiom report"]


def test_claiming_nothing_fails() -> None:
    assert problems(CLEAN, "import SynapseFormal\n", {}) == ["Axioms.lean claims no theorem"]


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("theorem t : False := by\n  sorry\n", "A.lean:2: sorry"),
        ("theorem t : False := by admit\n", "A.lean:1: admit"),
        ("theorem t : 2 + 2 = 4 := by native_decide\n", "A.lean:1: native_decide"),
        ("axiom bad : False\n", "A.lean:1: axiom"),
        ("private axiom bad : False\n", "A.lean:1: private axiom"),
    ],
    ids=["sorry", "admit", "native-decide", "axiom", "private-axiom"],
)
def test_a_source_that_skips_the_kernel_fails(source: str, found: str) -> None:
    assert problems(CLEAN, CLAIMS, {"A.lean": source}) == [found]


def test_names_that_merely_contain_the_words_pass() -> None:
    source = "theorem sorryless : True := trivial\ndef axioms_listed := 0\n"
    assert problems(CLEAN, CLAIMS, {"A.lean": source}) == []


def test_the_command_reads_the_report_and_every_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "lean"
    (root / "Pkg").mkdir(parents=True)
    (root / "Axioms.lean").write_text(CLAIMS, encoding="utf-8")
    (root / "Pkg" / "A.lean").write_text("theorem one : True := trivial\n", encoding="utf-8")
    (root / ".lake" / "packages").mkdir(parents=True)
    (root / ".lake" / "packages" / "Dep.lean").write_text("axiom ignored : False\n", "utf-8")
    report = tmp_path / "axioms.txt"
    report.write_text(CLEAN, encoding="utf-8")
    assert main(["--report", str(report), "--root", str(root)]) == 0
    assert "2 theorems, kernel axioms only" in capsys.readouterr().out
    (root / "Pkg" / "A.lean").write_text("theorem one : True := by sorry\n", encoding="utf-8")
    assert main(["--report", str(report), "--root", str(root)]) == 1
    assert "Pkg/A.lean:1: sorry" in capsys.readouterr().err
