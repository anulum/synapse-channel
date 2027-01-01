# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — REMANENTIA recall response dialects
"""Read REMANENTIA ``POST /recall`` responses in an explicitly named dialect.

REMANENTIA serves two response shapes. The stdlib server returns a ``results``
list of ``{name, type, snippet, score}`` entries. The FastAPI server returns a
summary: the best trace (``trace``, ``score``, ``snippet``) and a list of
``semantic_memories`` with ``path`` and ``key_point``. A client names the shape it
expects; it never guesses from the payload, so a server that changes shape is
refused instead of read in another dialect.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, cast

from synapse_channel.core.finite_numbers import finite_float

RecallDialect = Literal["stdlib", "fastapi"]
DIALECTS: frozenset[str] = frozenset({"stdlib", "fastapi"})
CUSTODY_FIELDS = ("recall_contract", "recall_recording", "recall_binding")


@dataclass(frozen=True)
class RecalledEntry:
    """One entry of a served recall response, before any rights check.

    Attributes
    ----------
    source : str
        The server's label for the entry: a trace name or a memory path.
    kind : str
        ``"trace"`` or ``"semantic"`` for the FastAPI dialect; the stdlib ``type``.
    snippet : str
        The served text of the entry.
    score : float | None
        The served relevance score, absent when the server sent none.
    """

    source: str
    kind: str
    snippet: str
    score: float | None


def _required_string(entry: dict[str, object], key: str) -> str:
    """Return one required non-empty response string."""
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("memory service returned a malformed result")
    return value


def _score(value: object) -> float | None:
    """Return a served score, refusing booleans and non-numbers."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("memory service returned a malformed score")
    return finite_float(value)


def _stdlib_entries(payload: dict[str, object]) -> list[RecalledEntry]:
    """Read the stdlib ``results`` list; every entry must be complete."""
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise ValueError("memory service returned a malformed results list")
    entries: list[RecalledEntry] = []
    for value in raw_results:
        if not isinstance(value, dict):
            raise ValueError("memory service returned a malformed result")
        entry = cast(dict[str, object], value)
        entries.append(
            RecalledEntry(
                source=_required_string(entry, "name"),
                kind=_required_string(entry, "type"),
                snippet=_required_string(entry, "snippet"),
                score=_score(entry.get("score")),
            )
        )
    return entries


def _trace_entry(payload: dict[str, object]) -> RecalledEntry | None:
    """Read the FastAPI summary's best trace, or ``None`` when it has no text."""
    trace = payload.get("trace")
    if trace is None:
        return None
    snippet = payload.get("snippet")
    if not isinstance(trace, str) or not isinstance(snippet, str):
        raise ValueError("memory service returned a malformed trace")
    if not trace.strip() or not snippet.strip():
        return None
    return RecalledEntry(
        source=trace, kind="trace", snippet=snippet, score=_score(payload.get("score"))
    )


def _fastapi_entries(payload: dict[str, object]) -> list[RecalledEntry]:
    """Read the FastAPI summary: the trace, then each semantic memory.

    The server sends an empty snippet or key point when it has no text for an
    item; such an item carries nothing to present and is left out.
    """
    if "context" in payload:
        raise ValueError("memory service returned the context format, which carries no hits")
    trace = _trace_entry(payload)
    entries: list[RecalledEntry] = [] if trace is None else [trace]
    memories = payload.get("semantic_memories")
    if not isinstance(memories, list):
        raise ValueError("memory service returned a malformed semantic memory list")
    for value in memories:
        if not isinstance(value, dict):
            raise ValueError("memory service returned a malformed semantic memory")
        memory = cast(dict[str, object], value)
        path = _required_string(memory, "path")
        key_point = memory.get("key_point")
        if not isinstance(key_point, str):
            raise ValueError("memory service returned a malformed semantic memory")
        if key_point.strip():
            entries.append(
                RecalledEntry(source=path, kind="semantic", snippet=key_point, score=None)
            )
    return entries


def served_entries(
    payload: object, query: str, dialect: RecallDialect
) -> tuple[RecalledEntry, ...]:
    """Return the entries of one recall response read in ``dialect``.

    Parameters
    ----------
    payload : object
        The decoded JSON response of ``POST /recall``.
    query : str
        The exact query the request carried; the response must echo it.
    dialect : RecallDialect
        The response shape the client was configured to expect: ``"stdlib"`` or
        ``"fastapi"``.

    Returns
    -------
    tuple[RecalledEntry, ...]
        Every served entry, in the server's order.

    Raises
    ------
    ValueError
        If the response is not an object, echoes another query, or does not match
        the named dialect.
    """
    if not isinstance(payload, dict) or payload.get("query") != query:
        raise ValueError("memory service returned a mismatched response")
    response = cast(dict[str, object], payload)
    if dialect == "stdlib":
        return tuple(_stdlib_entries(response))
    return tuple(_fastapi_entries(response))


def served_view(payload: dict[str, object]) -> dict[str, object]:
    """Return the response as the server selected it, without its custody fields.

    REMANENTIA records this selected response as the event's ``served_response``
    and then adds ``recall_contract``, ``recall_recording`` and ``recall_binding``.

    Parameters
    ----------
    payload : dict[str, object]
        The decoded JSON response of ``POST /recall``.

    Returns
    -------
    dict[str, object]
        A copy of ``payload`` without the three custody fields.
    """
    return {key: value for key, value in payload.items() if key not in CUSTODY_FIELDS}
