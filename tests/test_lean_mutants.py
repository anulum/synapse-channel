# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests of the changed definitions of Lean modules
"""Ask which definitions of a Lean module change, and into what."""

from __future__ import annotations

from pathlib import Path

import pytest
from tools.lean_mutants import definition_lines, definitions_without_a_change, lean_mutants

ROOT = Path(__file__).resolve().parent.parent

TRUTH = "inductive Truth where\n  | yes\n  | no\n  | unknown\n  deriving DecidableEq\n\n"


def _changes(source: str) -> list[str]:
    """Return what changes in a source, in its order."""
    return [mutant.change for mutant in lean_mutants(source)]


@pytest.mark.parametrize(
    ("body", "changed"),
    [
        ("a ∈ b", ["a ∉ b"]),
        ("a ∉ b", ["a ∈ b"]),
        ("p ∧ q ∨ r", ["p ∨ q ∨ r", "p ∧ q ∧ r"]),
        ("p && q || r", ["p || q || r", "p && q && r"]),
        ("a = b", ["a ≠ b"]),
        ("a ≠ b", ["a = b"]),
        ("a == b", ["a != b"]),
        ("a != b", ["a == b"]),
        ("a < b", ["a ≤ b"]),
        ("a ≤ b", ["a < b"]),
        ("a <= b", ["a < b"]),
        ("a > b", ["a ≥ b"]),
        ("a ≥ b", ["a > b"]),
        ("a >= b", ["a > b"]),
        ("a + b - c * d", ["a - b - c * d", "a + b + c * d", "a + b - c + d"]),
        ("∀ x ∈ a, p x", ["∃ x ∈ a, p x", "∀ x ∉ a, p x"]),
        ("∃ x, p x", ["∀ x, p x"]),
        ("¬ p", [" p"]),
        ("!p x", ["p x"]),
        ("true", ["false"]),
        ("false", ["true"]),
        ("min a b", ["max a b"]),
        ("max a b", ["min a b"]),
        ("f 7", ["f 8"]),
        ("(f.1, g.2)", ["(f.2, g.2)", "(f.1, g.1)"]),
        ("a.map (·.1)", ["a.map (·.2)"]),
        ("a.all p", ["a.any p"]),
        ("a |>.any p", ["a |>.all p"]),
        ("if p x then a else b", ["if ¬ (p x) then a else b"]),
    ],
)
def test_each_kind_of_place_has_its_change(body: str, changed: list[str]) -> None:
    """The change stands in the place of the old text and nothing else differs.

    Parameters
    ----------
    body : str
        What the definition says.
    changed : list[str]
        What its mutants say.
    """
    mutants = lean_mutants(f"def f := {body}\n")
    assert [mutant.source for mutant in mutants] == [f"def f := {text}\n" for text in changed]
    assert {mutant.line for mutant in mutants} == {1}


@pytest.mark.parametrize(
    "body",
    [
        "a <+: b",
        "f <| a",
        "a ++ b",
        "a :: b",
        "h.head!",
        "x1 y_2 z'3",
        "trueish falsey minimal",
        "a.true",
        "'='",
        '"a = b"',
        '"\\" = 7"',
        "a -- b = 7",
        "a /- b = 7 /- c = 7 -/ d = 7 -/",
        "a /- b = 7 never closed",
        "a\n  termination_by a.length + 7",
        "a\ndecreasing_by exact 7 = 7",
    ],
)
def test_other_text_stays(body: str) -> None:
    """A name, another operator, a string, a comment and the proof of an end are no places.

    Parameters
    ----------
    body : str
        What the definition says.
    """
    assert _changes(f"def f := {body}\n") == []


@pytest.mark.parametrize(
    "head",
    [
        "def",
        "abbrev",
        "instance :",
        "inductive",
        "structure",
        "private def",
        "@[simp] def",
        "@[simp]\nprotected def",
        "@[simp] @[inline] noncomputable def",
    ],
)
def test_every_kind_of_definition_changes(head: str) -> None:
    """A definition is found by its first word, after what may stand before it.

    Parameters
    ----------
    head : str
        How the definition begins.
    """
    assert _changes(f"{head} f := a = b\n") == ["= -> ≠"]


@pytest.mark.parametrize(
    "other",
    [
        "theorem t : a = b := by simp",
        "/-- The docs. -/\nexample : a = b := rfl",
        "end Model",
        "#guard f = 7",
        "variable (a : Fin 7)",
    ],
)
def test_a_definition_ends_where_the_next_command_begins(other: str) -> None:
    """A theorem and every other command stay as they are.

    Parameters
    ----------
    other : str
        What follows the definition.
    """
    source = f"def f :=\n\n  true\n\n{other}\n"
    assert _changes(source) == ["true -> false"]
    assert _changes(f"{other}\n") == []


def test_a_pattern_stays_and_its_answer_changes() -> None:
    """A changed pattern would leave a case out, which Lean refuses."""
    source = "def f : Nat → Bool\n| 0 => false\n| n + 1 => n = 7\n"
    assert _changes(source) == ["false -> true", "= -> ≠", "7 -> 8"]


def test_a_constructor_without_fields_gives_way_to_the_next_one() -> None:
    """Two types can have a constructor of one name, and then each type gives a change."""
    fact = "inductive Fact where | known (value : Nat) | absent | unknown\n\n"
    one = "inductive One where\n  | only\n\n"
    source = f"{TRUTH}{fact}{one}def f := g .yes Truth.no .unknown .only .known\n"
    assert _changes(source) == [
        "yes -> no",
        "no -> unknown",
        "unknown -> absent",
        "unknown -> yes",
    ]


def test_an_if_inside_another_one_has_a_change_of_its_own() -> None:
    """Every condition is turned round alone, over several lines as well, with its characters."""
    source = "def f :=\n  if a\n      b then c\n  else if x == '/' then d else e\n"
    mutants = lean_mutants(source)
    assert [(mutant.line, mutant.change) for mutant in mutants] == [
        (2, "a b -> ¬ (a b)"),
        (4, "x == '/' -> ¬ (x == '/')"),
        (4, "== -> !="),
    ]
    assert mutants[0].source == source.replace("if a\n      b then", "if ¬ (a\n      b) then")
    assert mutants[1].source == source.replace("x == '/'", "¬ (x == '/')")


def test_every_mutant_keeps_the_lines_of_the_module() -> None:
    """So the line of an error says whether it stands in a definition of the source."""
    source = (ROOT / "formal/lean/SynapseFormal/Lifecycle.lean").read_text(encoding="utf-8")
    mutants = lean_mutants(source)
    assert len(mutants) == len({mutant.source for mutant in mutants}) > 10
    for mutant in mutants:
        lines = mutant.source.split("\n")
        assert len(lines) == len(source.split("\n"))
        assert mutant.line in definition_lines(source)
        assert definition_lines(mutant.source) == definition_lines(source)


def test_the_lines_of_a_definition_are_those_up_to_the_next_command() -> None:
    """A theorem and the proof that a definition ends are outside, a comment after it is not."""
    source = (
        "theorem t : a := b\n"
        "def f :=\n  a\n\n"
        "/-- def x := 1 -/\ntheorem u : a := b\n"
        "def g :=\n  a\ntermination_by a\n"
    )
    assert definition_lines(source) == {2, 3, 4, 5, 7, 8}
    assert definition_lines("") == frozenset()


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        ("def f : Fin 1 := 0", {1}),
        ("def f : Fin 1 := 0\n", {1}),
        ("def f : Fin 1 :=\n  0", {1, 2}),
        ("def f : Nat := g termination_by 0", {1}),
        ("  def f := a\n  theorem t : a := b\n  @[simp] def g := a\nend\n", {1, 3}),
    ],
)
def test_the_last_line_belongs_to_a_definition_without_a_line_end(
    source: str, lines: set[int]
) -> None:
    """An error there is one of the definition, and no proof has noticed the change.

    Parameters
    ----------
    source : str
        Text of a module.
    lines : set[int]
        The lines of its definitions.
    """
    assert definition_lines(source) == lines


def test_a_definition_without_a_change_is_named() -> None:
    """Whoever reads that every change was caught sees what had none."""
    source = TRUTH + "def same (a : Nat) : Nat := a\n\n  def one := 1\n\ntheorem t : a = b := c\n"
    assert definitions_without_a_change(source) == (
        (1, "inductive Truth where"),
        (7, "def same (a : Nat) : Nat := a"),
    )
