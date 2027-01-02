# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — changed definitions of a Lean module for the mutation tests
"""Make every mutant of a Lean module: the module with one definition changed in one place.

A changed theorem or proof that compiles still proves what it says, so there is nothing to
find. A changed definition can pass every theorem, and then the theorems say less about it
than a reader thinks. Only definitions change here: ``def``, ``abbrev``, ``instance``,
``inductive`` and ``structure``.

A relation, a logical or arithmetic operator, a quantifier, a truth value, a whole number,
one of the two projections, ``all`` or ``any``, ``min`` or ``max``, the condition of an ``if``
and a constructor without fields have one change each. The places are found in the text, without
a parser of Lean, so some changes are no Lean any more. Whoever builds the mutant sees that.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Final

_NO_CODE: Final = re.compile(r"/-|--[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^\\'\n])'", re.DOTALL)
_COMMENT_MARK: Final = re.compile(r"/-|-/")

_BEFORE: Final = (
    r"(?:@\[[^\]]*\]\s*)*(?:(?:private|protected|public|partial|unsafe|noncomputable|nonrec"
    r"|scoped|local)\s+)*"
)
_DEFINITION: Final = re.compile(
    rf"^[ \t]*{_BEFORE}(?:def|abbrev|instance|inductive|structure)\b", re.MULTILINE
)
"""A command that defines something, in the first column or inside an indented section."""

_NEXT_COMMAND: Final = re.compile(
    rf"^(?:(?![\s|)\]}}]|where\b)|[ \t]+{_BEFORE}(?:def|abbrev|instance|inductive|structure"
    r"|theorem|lemma|example|axiom|opaque|class|namespace|section|end|variable|#\w+)\b)",
    re.MULTILINE,
)
_ITS_PROOF: Final = re.compile(r"\b(?:termination_by|decreasing_by)\b")
_ALTERNATIVE: Final = re.compile(r"(?<!\|)\|(?![|>])(?:(?!=>).)*=>", re.DOTALL)
"""The pattern of an alternative: a changed one leaves a case out, which Lean refuses."""

_ENUMERATION: Final = re.compile(r"\binductive\s[^|]*?((?:\|[^|]*)+)")
_PLAIN: Final = re.compile(r"\|\s*([\w']+)\s*(?=\||$|deriving\b)")

_OPERATORS: Final[Mapping[str, str]] = {
    "∈": "∉",
    "∉": "∈",
    "∧": "∨",
    "∨": "∧",
    "&&": "||",
    "||": "&&",
    "=": "≠",
    "≠": "=",
    "==": "!=",
    "!=": "==",
    "<": "≤",
    "≤": "<",
    "<=": "<",
    ">": "≥",
    "≥": ">",
    ">=": ">",
    "+": "-",
    "-": "+",
    "*": "+",
}
_WORDS: Final[Mapping[str, str]] = {
    "∀": "∃",
    "∃": "∀",
    "¬": "",
    "true": "false",
    "false": "true",
    "min": "max",
    "max": "min",
}
_SIGNS: Final = r"[-+*/^%<>=≠≤≥!&|:~@$∘∣←→↔⟨⟩.?]"
_OPERATOR: Final = re.compile(
    rf"(?<!{_SIGNS})(?:"
    + "|".join(sorted(map(re.escape, _OPERATORS), key=len, reverse=True))
    + rf")(?!{_SIGNS})"
)
"""An operator with or without spaces that is not a part of a longer sign such as ``:=``."""
_WORD: Final = re.compile(r"[∀∃¬]|(?<![\w.'])(?:true|false|min|max)(?![\w'])")
_NEGATION: Final = re.compile(r"(?<![\w!'])!(?![=!])")
_NUMBER: Final = re.compile(r"(?<![\w.'])\d+(?![\w.'])")
_PROJECTION: Final = re.compile(r"(?<=[\w)'·]\.)[12](?![\w'])")
_METHOD: Final = re.compile(r"(?<=[\w)'>]\.)(?:all|any)(?![\w'])")
_CONDITION: Final = re.compile(r"\bif\s+((?:(?!\b(?:if|then)\b).)+)(?<=\s)then\b", re.DOTALL)
_CONSTRUCTOR: Final = re.compile(r"(?<![)\]}'])\.([\w']+)")


@dataclass(frozen=True)
class LeanMutant:
    """One changed place in a definition and the whole module that has it."""

    line: int
    change: str
    source: str


def _blank(text: str) -> str:
    """Return spaces for a text and keep its line ends."""
    return re.sub(r"[^\n]", " ", text)


def _code(text: str) -> str:
    """Return the text with a space for each character of a comment or a string."""
    parts: list[str] = []
    place = 0
    while found := _NO_CODE.search(text, place):
        end = found.end()
        if found[0] == "/-":
            depth = 1
            while depth and (mark := _COMMENT_MARK.search(text, end)):
                depth += 1 if mark[0] == "/-" else -1
                end = mark.end()
            end = end if depth == 0 else len(text)
        parts += text[place : found.start()], _blank(text[found.start() : end])
        place = end
    return "".join(parts) + text[place:]


def _ranges(code: str) -> Iterator[tuple[int, int]]:
    """Yield where each definition begins and ends, without the proof that it ends."""
    for found in _DEFINITION.finditer(code):
        following = _NEXT_COMMAND.search(code, found.end())
        end = following.start() if following else len(code)
        proof = _ITS_PROOF.search(code, found.end(), end)
        yield found.start(), proof.start() if proof else end


def _lines(code: str) -> Iterator[range]:
    """Yield the numbers of the lines of each definition, with the line of its last character."""
    for start, end in _ranges(code):
        yield range(code.count("\n", 0, start) + 1, code.count("\n", 0, end - 1) + 2)


def definition_lines(source: str) -> frozenset[int]:
    """Return the numbers of the lines that belong to a definition.

    Parameters
    ----------
    source : str
        Text of the module.

    Returns
    -------
    frozenset[int]
        Line numbers from 1. An error of Lean in one of them says that the change is no Lean.
    """
    code = _code(source)
    return frozenset(line for lines in _lines(code) for line in lines)


def definitions_without_a_change(source: str) -> tuple[tuple[int, str], ...]:
    """Return the definitions in which this module knows nothing to change.

    Parameters
    ----------
    source : str
        Text of the module.

    Returns
    -------
    tuple[tuple[int, str], ...]
        The number and the text of the line in which each of them begins. Whoever reads that
        every change was caught has to know that these had none.
    """
    changed = {mutant.line for mutant in lean_mutants(source)}
    text = source.split("\n")
    return tuple(
        (lines[0], text[lines[0] - 1].strip())
        for lines in _lines(_code(source))
        if changed.isdisjoint(lines)
    )


def _constructors(code: str) -> dict[str, list[str]]:
    """Return the constructors that may stand in the place of each constructor without fields."""
    others: dict[str, list[str]] = {}
    for start, end in _ranges(code):
        for found in _ENUMERATION.finditer(code, start, end):
            plain = _PLAIN.findall(found[1].rstrip())
            for name, other in zip(plain, plain[1:] + plain[:1], strict=True):
                if name != other:
                    others.setdefault(name, []).append(other)
    return others


def _edits(
    code: str, source: str, others: Mapping[str, list[str]]
) -> Iterator[tuple[int, int, str]]:
    """Yield the place of each change in one definition and the text that comes there."""
    for found in _OPERATOR.finditer(code):
        yield *found.span(), _OPERATORS[found[0]]
    for found in _WORD.finditer(code):
        yield *found.span(), _WORDS[found[0]]
    for found in _NEGATION.finditer(code):
        yield *found.span(), ""
    for found in _NUMBER.finditer(code):
        yield *found.span(), str(int(found[0]) + 1)
    for found in _PROJECTION.finditer(code):
        yield *found.span(), "2" if found[0] == "1" else "1"
    for found in _METHOD.finditer(code):
        yield *found.span(), "any" if found[0] == "all" else "all"
    for found in _CONDITION.finditer(code):
        yield *found.span(1), f"¬ ({source[slice(*found.span(1))].rstrip()}) "
    for found in _CONSTRUCTOR.finditer(code):
        for other in others.get(found[1], ()):
            yield *found.span(1), other


def lean_mutants(source: str) -> tuple[LeanMutant, ...]:
    """Return every mutant of a module, in the order of its text.

    Parameters
    ----------
    source : str
        Text of the module.

    Returns
    -------
    tuple[LeanMutant, ...]
        One mutant for each place that can change. Each one carries the whole changed module,
        which differs from the source in this place alone and has the same lines.
    """
    code = _code(source)
    others = _constructors(code)
    places: set[tuple[int, int, str]] = set()
    for start, end in _ranges(code):
        body = _ALTERNATIVE.sub(lambda found: _blank(found[0]), code[start:end])
        edits = _edits(body, source[start:end], others)
        places.update((start + a, start + b, text) for a, b, text in edits)
    return tuple(
        LeanMutant(
            source.count("\n", 0, a) + 1,
            " ".join(f"{source[a:b]} -> {text or 'removed'}".split()),
            source[:a] + text + source[b:],
        )
        for a, b, text in sorted(places)
    )
