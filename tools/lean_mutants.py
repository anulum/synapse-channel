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
and a constructor without fields have one change each. A premise goes away, and so does each side
of ``++`` and what stands before ``::``. A list becomes empty, and two neighbouring alternatives
that bind the same names exchange their answers. The places are found in the text, without a
parser of Lean, so some changes are no Lean any more. Whoever builds the mutant sees that.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from itertools import accumulate
from typing import Final

_NO_CODE: Final = re.compile(
    r"/-|--[^\n]*|\"(?:\\.|[^\"\\])*\"|(?<![\w'])'(?:\\.|[^\\'\n])'", re.DOTALL
)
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
    rf"^(?:(?![\s|)\]}}\"']|where\b)|[ \t]+{_BEFORE}(?:def|abbrev|instance|inductive|structure"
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
_NEGATION: Final = re.compile(r"(?<![\w!')\]])!(?![=!])")
_NUMBER: Final = re.compile(r"(?<![\w.'])\d+(?![\w.'])")
_PROJECTION: Final = re.compile(r"(?<=[\w)'·]\.)[12](?![\w'])")
_METHOD: Final = re.compile(r"(?<=[\w)'>]\.)(?:all|any)(?![\w'])")
_CONDITION: Final = re.compile(r"\bif\s+((?:(?!\b(?:if|then)\b).)+)(?<=\s)then\b", re.DOTALL)
_CONSTRUCTOR: Final = re.compile(r"(?<![)\]}'])\.([\w']+)")

_BODY: Final = re.compile(r":=|=>|\binductive\b[^|]*\bProp\b[^|]*")
"""What stands before the first term of a definition, or before the rules of a relation."""
_BRACKET: Final = r"(?P<open>[(\[{⟨])|(?P<close>[)\]}⟩])"
_ENDS: Final = (
    r":=|=>|<\||\|>|(?<!:):(?!:)|(?<!\|)\|(?!\|)|[,;↔←↦→]"
    r"|\b(?:by|do|else|fun|have|if|in|let|match|return|show|then|with)\b"
)
"""Where a premise ends, and with it every term inside it."""
_INNER: Final = r"!=|&&|\|\||[∧∨=≠<>≤≥∈∉]"
"""A sign that binds less than a joined list and more than an arrow."""
_BRACKETS: Final = re.compile(_BRACKET)
_OPERANDS: Final[Mapping[str, re.Pattern[str]]] = {
    "→": re.compile(rf"{_BRACKET}|{_ENDS}"),
    "++": re.compile(rf"{_BRACKET}|{_ENDS}|{_INNER}|\+\+"),
    "::": re.compile(rf"{_BRACKET}|{_ENDS}|{_INNER}|\+\+|::"),
}
"""What ends an operand of each sign, from the one that binds least to the one that binds most."""
_EMPTY: Final = re.compile(r"(?:#?\[\]|\"\")(?::.*)?", re.DOTALL)
"""What a list or a text can lose, or be joined with, and stays the same; its type may follow."""
_GAP: Final = re.compile(
    rf"{_NO_CODE.pattern}|(?<=[(\[{{⟨])\s+|\s+(?=[)\]}}⟩])"
    r"|\s*(?P<sign>[-+*/^%<>=≠≤≥&|:∧∨∈∉→↔,;])\s*|(?P<space>\s+)",
    re.DOTALL,
)
"""A literal, or a gap: beside a sign and inside a bracket it says nothing."""
_LIST: Final = re.compile(r"(?<![\w)\]}'@])\[")
_SAME_NAMES: Final = re.compile(r"\|\s*[\w']*\.[\w']+\s+(\S.*?)\s*=>", re.DOTALL)
"""An alternative for one constructor; the group holds the names that it gives to the fields."""


@dataclass(frozen=True)
class LeanMutant:
    """One changed place in a definition and the whole module that has it."""

    line: int
    change: str
    source: str


def _blank(text: str) -> str:
    """Return spaces for a text and keep its line ends."""
    return re.sub(r"[^\n]", " ", text)


def _narrow(found: re.Match[str]) -> str:
    """Return the shortest gap that says the same, and a literal as it is."""
    if found[0][0] in "\"'":
        return found[0]
    return found["sign"] or (" " if found["space"] else "")


def _bare(code: str, terms: str) -> str:
    """Return a term with the shortest gaps and without the brackets around the whole of it.

    Parameters
    ----------
    code : str
        The term as the program reads it, so a bracket inside a literal counts for nothing.
    terms : str
        The same characters with the literals.

    Returns
    -------
    str
        What two equal answers have in common.
    """
    start, end = 0, len(code)
    while True:
        start += len(code[start:end]) - len(code[start:end].lstrip())
        end = start + len(code[start:end].rstrip())
        depths = list(accumulate((sign == "(") - (sign == ")") for sign in code[start:end]))
        if code[start:end][:1] != "(" or depths[-1] or 0 in depths[:-1]:
            return _GAP.sub(_narrow, terms[start:end])
        start, end = start + 1, end - 1


def _code(text: str, *, literals: bool = False) -> str:
    """Return the text with a space for each character of a comment or inside a literal.

    The quotes of a literal stay, because it has its place in a term. With ``literals`` it
    stays as a whole.
    """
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
        whole = text[found.start() : end]
        if found[0][0] not in "\"'":
            whole = _blank(whole)
        elif not literals:
            whole = whole[0] + _blank(whole[1:-1]) + whole[-1]
        parts += text[place : found.start()], whole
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


def _terms(code: str, bounds: re.Pattern[str]) -> Iterator[tuple[int, int, str, str]]:
    """Yield each term between two bounds of one level of brackets.

    Parameters
    ----------
    code : str
        The definition.
    bounds : re.Pattern[str]
        The brackets, and what else ends a term.

    Yields
    ------
    tuple[int, int, str, str]
        Where the bound before the term ends and the one behind it begins, and both bounds.
    """
    levels = [(0, "")]
    for found in bounds.finditer(code + "\n)"):
        if found["open"]:
            levels.append((found.end(), found[0]))
            continue
        begin, before = levels[-1]
        yield begin, found.start(), before, found[0]
        if found["close"] and len(levels) > 1:
            levels.pop()
        else:
            levels[-1] = (found.end(), found[0])


def _operands(code: str) -> Iterator[tuple[int, int]]:
    """Yield a premise with its arrow, an element with its ``::`` and a side with its ``++``."""
    for sign, bounds in _OPERANDS.items():
        for begin, end, before, behind in _terms(code, bounds):
            term = code[begin:end]
            if sign == "++" and _EMPTY.fullmatch(_bare(term, term)):
                continue
            if behind == sign:
                yield end - len(term.lstrip()), end + len(sign)
            if before == sign == "++":
                yield begin - len(sign), begin + len(term.rstrip())


def _contents(code: str) -> Iterator[tuple[int, int]]:
    """Yield all that a list holds."""
    for begin, end, before, _ in _terms(code, _BRACKETS):
        if before == "[" and code[begin:end].strip() and _LIST.match(code, begin - 1):
            yield begin, end


def _removals(code: str, body: str) -> Iterator[tuple[int, int, str]]:
    """Yield what can go away in the terms of one definition, and nothing of its head."""
    head = _BODY.search(code)
    for a, b in (*_operands(code), *_contents(code)) if head else ():
        if head and a >= head.end() and body[a:b] == code[a:b]:
            # Every line keeps its number, so the line ends stay.
            yield a, b, "\n" * code.count("\n", a, b)


def _exchanges(code: str, source: str, terms: str) -> Iterator[tuple[int, int, str]]:
    """Yield two neighbouring alternatives of the same names, each with the other's answer.

    The ``terms`` are the source without its comments, so that two answers which differ in a
    literal alone are two, and two which differ in a comment or a bracket are one.
    """
    every = list(_ALTERNATIVE.finditer(code))
    ends = [found.start() for found in every[1:]] + [len(code)]
    for first, second, middle, end in zip(every, every[1:], ends, ends[1:], strict=False):
        names = [_SAME_NAMES.fullmatch(found[0]) for found in (first, second)]
        if None in names or len({" ".join(found[1].split()) for found in names if found}) > 1:
            continue
        a, b = first.end(), len(code[:middle].rstrip())
        c, d = second.end(), len(code[:end].rstrip())
        if _bare(code[a:b], terms[a:b]) != _bare(code[c:d], terms[c:d]):
            yield a, d, source[c:d] + source[b:c] + source[a:b]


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
        # A line end before ``then`` stays where it is.
        a, b = found.start(1), found.start(1) + len(found[1].rstrip())
        yield a, b, f"¬ ({source[a:b]})"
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
    code, terms = _code(source), _code(source, literals=True)
    others = _constructors(code)
    places: set[tuple[int, int, str]] = set()
    for start, end in _ranges(code):
        body = _ALTERNATIVE.sub(lambda found: _blank(found[0]), code[start:end])
        edits = (
            *_edits(body, source[start:end], others),
            *_removals(code[start:end], body),
            *_exchanges(code[start:end], source[start:end], terms[start:end]),
        )
        places.update((start + a, start + b, text) for a, b, text in edits)
    return tuple(
        LeanMutant(
            source.count("\n", 0, a) + 1,
            " ".join(f"{source[a:b]} -> {text.strip() or 'removed'}".split()),
            source[:a] + text + source[b:],
        )
        for a, b, text in sorted(places)
    )
