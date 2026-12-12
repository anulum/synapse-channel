# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — pinned OpenCode run JSONL parser
"""Parse the source-verified OpenCode 1.18.32 ``run --format json`` stream."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

from synapse_channel.core.protocol import loads_document
from synapse_channel.participants.stream_json import StreamOutcome

OPENCODE_SCHEMA_VERSION = "1.18.32"
OPENCODE_SCHEMA_VERIFIED = True
"""True only for the source and real-process captured 1.18.32 emitter contract."""

_KNOWN_TYPES = frozenset({"step_start", "tool_use", "text", "reasoning", "step_finish", "error"})


def _nonnegative_int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _token_counts(tokens: object) -> tuple[int, int]:
    """Count only reported, nonnegative integer usage for a single step or reply."""
    if not isinstance(tokens, dict):
        return 0, 0
    return _nonnegative_int(tokens.get("input")), _nonnegative_int(tokens.get("output"))


def _total_cost(value: object, subtotal: float = 0.0) -> float | None:
    """Ignore absent and negative charges, refusing unrepresentable amounts or totals."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return subtotal
    try:
        charge = float(value)
    except OverflowError:
        return None
    if not math.isfinite(charge):
        return None
    total = subtotal + max(charge, 0.0)
    return total if math.isfinite(total) else None


def _decode_event(line: str) -> dict[str, Any] | str:
    """Read a typed session event or return its failure subtype."""
    try:
        event = loads_document(line)
    except ValueError:
        return "malformed_event"
    if not isinstance(event, dict):
        return "schema_drift"
    kind = event.get("type")
    session = event.get("sessionID")
    if not isinstance(kind, str) or kind not in _KNOWN_TYPES:
        return "schema_drift"
    if not isinstance(session, str) or not session:
        return "schema_drift"
    part = event.get("part")
    if kind in {"text", "reasoning"}:
        if not isinstance(part, dict) or not isinstance(part.get("text"), str):
            return "schema_drift"
    elif kind == "step_finish":
        if not isinstance(part, dict) or part.get("type") != "step-finish":
            return "schema_drift"
    return event


def _error_name(value: object) -> str:
    if isinstance(value, Mapping):
        name = value.get("name")
        if isinstance(name, str) and name:
            return name
    return "opencode_error"


def _turn_text(texts: list[str], reasoning: list[str], *, failed: bool) -> tuple[str, str]:
    """Publish both kinds of content only when the entire turn succeeded."""
    if failed:
        return "", ""
    return "\n".join(texts), "\n".join(reasoning)


def parse_opencode_stream(lines: Iterable[str]) -> StreamOutcome:
    """Normalize one complete OpenCode JSONL turn, failing closed on schema drift."""
    session_id = ""
    texts: list[str] = []
    reasoning: list[str] = []
    saw_finish = False
    subtype = ""
    stop_reason = ""
    input_tokens = 0
    output_tokens = 0
    cost = 0.0

    for line in lines:
        if not line.strip():
            continue
        event = _decode_event(line)
        if isinstance(event, str):
            return _response_error(event, session_id=session_id)
        current_session = event["sessionID"]
        if session_id and session_id != current_session:
            return _response_error("session_mismatch", session_id=session_id)
        session_id = current_session
        event_type = event["type"]
        if event_type in {"text", "reasoning"}:
            (texts if event_type == "text" else reasoning).append(event["part"]["text"])
        elif event_type == "step_finish":
            part = event["part"]
            saw_finish = True
            reason = part.get("reason")
            stop_reason = reason if isinstance(reason, str) else ""
            total = _total_cost(part.get("cost"), cost)
            if total is None:
                return _response_error("schema_drift", session_id=session_id)
            cost = total
            inputs, outputs = _token_counts(part.get("tokens"))
            input_tokens += inputs
            output_tokens += outputs
        elif event_type == "error":
            subtype = _error_name(event.get("error"))

    if not subtype and not saw_finish:
        subtype = "incomplete_stream"
    answer, rationale = _turn_text(texts, reasoning, failed=bool(subtype))
    return StreamOutcome(
        answer=answer,
        rationale=rationale,
        session_id=session_id,
        is_error=bool(subtype),
        subtype=subtype or "success",
        cost_usd=cost,
        num_turns=1 if saw_finish else 0,
        stop_reason=stop_reason,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def _api_text_parts(parts: list[object]) -> tuple[list[str], list[str]] | None:
    """Split assistant text and reasoning, rejecting malformed parts as a unit."""
    texts: list[str] = []
    reasoning: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            return None
        part_type = part.get("type")
        if not isinstance(part_type, str):
            return None
        if part_type in {"text", "reasoning"}:
            text = part.get("text")
            if not isinstance(text, str):
                return None
            (texts if part_type == "text" else reasoning).append(text)
    return texts, reasoning


def parse_opencode_api_response(payload: Mapping[str, Any]) -> StreamOutcome:
    """Normalize a synchronous message and reject malformed parts or unrepresentable costs."""
    info = payload.get("info")
    parts = payload.get("parts")
    if not isinstance(info, dict) or not isinstance(parts, list):
        return _response_error("schema_drift")
    session_id = info.get("sessionID")
    if not isinstance(session_id, str) or not session_id or info.get("role") != "assistant":
        return _response_error("schema_drift")
    content = _api_text_parts(parts)
    if content is None:
        return _response_error("schema_drift", session_id=session_id)
    cost = _total_cost(info.get("cost"))
    if cost is None:
        return _response_error("schema_drift", session_id=session_id)
    error = info.get("error")
    answer, rationale = _turn_text(*content, failed=error is not None)
    inputs, outputs = _token_counts(info.get("tokens"))
    finish = info.get("finish")
    return StreamOutcome(
        answer=answer,
        rationale=rationale,
        session_id=session_id,
        is_error=error is not None,
        subtype=_error_name(error) if error is not None else "success",
        cost_usd=cost,
        num_turns=1,
        stop_reason=finish if isinstance(finish, str) else "",
        input_tokens=inputs,
        output_tokens=outputs,
    )


def _response_error(subtype: str, *, session_id: str = "") -> StreamOutcome:
    """Report invalid input without publishing partial text or unreliable usage."""
    return StreamOutcome(
        answer="",
        rationale="",
        session_id=session_id,
        is_error=True,
        subtype=subtype,
        cost_usd=0.0,
        num_turns=0,
        stop_reason="",
        input_tokens=0,
        output_tokens=0,
    )
