# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dashboard operator write-path: body validation + relay dispatch
"""Operator write-path for the dashboard: validate one body, relay one frame.

The dashboard handler in :mod:`synapse_channel.dashboard` keeps only the HTTP
gate chain (operator mode, bearer token, media type, rate limit); the body
validation and relay execution live here as plain functions returning
:class:`~synapse_channel.dashboard_feed_serving.FeedResponse` values, testable
without a socket. Validation is strict and specific: every malformed body is
answered with one 400 naming the field, never a stack trace, and the relay
outcome maps to an HTTP status in exactly one place (:data:`_OUTCOME_STATUS`).
"""

from __future__ import annotations

import asyncio
import io
import json
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Final

from synapse_channel.core.message_response import SEMANTIC_RESPONSE_STATUSES
from synapse_channel.core.operation_records import VERIFIER_FOR_EFFECT
from synapse_channel.core.operation_stops import OperationStopError, decode_stop_request
from synapse_channel.core.protocol import loads_document
from synapse_channel.dashboard_feed_serving import (
    FeedResponse,
    json_response,
    plain_response,
)
from synapse_channel.dashboard_operator import (
    DENIED,
    REJECTED,
    UNCONFIRMED,
    UNREACHABLE,
    OperatorRelay,
    RelayOutcome,
)

MAX_OPERATOR_BODY_BYTES: Final = 64 * 1024
"""Upper bound for one operator write body; larger requests answer 400."""

MAX_RESPONSE_NOTE_BYTES: Final = 4096
"""Maximum UTF-8 size of one optional semantic-response note."""

WRITE_ANSWER_SECONDS: Final = 10.0
"""Shortest wait for the hub's answer to a write.

A read that takes long is repeated by the next refresh. A write is not: when its
wait ends too early, the hub may record what the operator believes was lost.
"""

_OUTCOME_STATUS: Final[dict[str, HTTPStatus]] = {
    DENIED: HTTPStatus.FORBIDDEN,
    REJECTED: HTTPStatus.CONFLICT,
    UNREACHABLE: HTTPStatus.SERVICE_UNAVAILABLE,
    UNCONFIRMED: HTTPStatus.GATEWAY_TIMEOUT,
}
"""Relay-outcome to HTTP-status map; an unlisted (accepted) outcome is ``200``."""


@dataclass(frozen=True)
class RelayPlan:
    """One validated operator write, ready to run against the hub.

    Attributes
    ----------
    action : str
        Verb echoed into the response document (``message``, ``task``,
        ``task_update``).
    extra : dict[str, object]
        Action-specific fields echoed into the response document.
    run : Callable[[OperatorRelay], Coroutine[Any, Any, RelayOutcome]]
        Coroutine factory the executor awaits with a connected relay.
    """

    action: str
    extra: dict[str, object]
    run: Callable[[OperatorRelay], Coroutine[Any, Any, RelayOutcome]]


def is_json_media_type(content_type: str) -> bool:
    """Return whether a ``Content-Type`` header declares ``application/json``.

    Operator writes require this media type. A browser can send a request to
    another origin without a CORS preflight only when its content type is one
    of the three "simple" types (``text/plain``, form-encoded, or multipart);
    ``application/json`` forces a preflight, which this surface never answers
    with cross-origin allow headers, so the browser blocks the real write.
    Requiring JSON therefore turns away a cross-origin page trying to drive an
    operator action it cannot read the response of — a local CSRF. The check
    ignores any charset or boundary parameter after the media type.
    """
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type == "application/json"


def read_operator_body(
    content_length: str | None, rfile: io.BufferedIOBase
) -> dict[str, Any] | None:
    """Return the request body as a JSON object, or ``None`` when unusable.

    ``None`` covers a missing, over-large, non-JSON, or non-object body — every
    case the caller answers with one 400, never a stack trace.
    """
    try:
        length = int(content_length or "0")
    except (TypeError, ValueError):
        return None
    if length <= 0 or length > MAX_OPERATOR_BODY_BYTES:
        return None
    raw = rfile.read(length)
    try:
        parsed = loads_document(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict):
        return None
    return parsed


def _is_string_list(value: object) -> bool:
    """Return whether ``value`` is a list whose every element is a string."""
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def plan_message(body: dict[str, Any]) -> RelayPlan | str:
    """Validate a chat write; return its plan, or the 400 reason."""
    to = body.get("to")
    text = body.get("text")
    if not isinstance(to, str) or not to.strip():
        return "'to' must be a non-empty string"
    if not isinstance(text, str) or not text.strip():
        return "'text' must be a non-empty string"
    target = to.strip()
    message_text = text
    return RelayPlan(
        "message", {"to": target}, lambda relay: relay.relay_message(target, message_text)
    )


def plan_message_response(body: dict[str, Any]) -> RelayPlan | str:
    """Validate one semantic response; return its relay plan, or the 400 reason."""
    raw_seq = body.get("message_seq")
    to = body.get("to")
    status = body.get("status")
    note = body.get("note", "")
    if isinstance(raw_seq, bool) or not isinstance(raw_seq, int) or raw_seq < 1:
        return "'message_seq' must be a positive integer"
    if not isinstance(to, str) or not to.strip():
        return "'to' must be a non-empty string"
    if not isinstance(status, str) or status not in SEMANTIC_RESPONSE_STATUSES:
        return "'status' is not a recognised semantic response"
    if not isinstance(note, str):
        return "'note' must be a string when present"
    response_note = note.strip()
    if len(response_note.encode("utf-8")) > MAX_RESPONSE_NOTE_BYTES:
        return f"'note' exceeds {MAX_RESPONSE_NOTE_BYTES} UTF-8 bytes"
    target = to.strip()
    return RelayPlan(
        "message_response",
        {"message_seq": raw_seq, "to": target},
        lambda relay: relay.relay_message_response(
            raw_seq,
            target,
            status,
            note=response_note,
        ),
    )


def plan_task(body: dict[str, Any]) -> RelayPlan | str:
    """Validate a task declaration; return its plan, or the 400 reason."""
    task_id = body.get("id")
    title = body.get("title")
    depends_on = body.get("depends_on", [])
    if not isinstance(task_id, str) or not task_id.strip():
        return "'id' must be a non-empty string"
    if not isinstance(title, str) or not title.strip():
        return "'title' must be a non-empty string"
    if not _is_string_list(depends_on):
        return "'depends_on' must be a list of strings"
    task = task_id.strip()
    task_title = title
    deps = tuple(dep.strip() for dep in depends_on if dep.strip())
    return RelayPlan(
        "task", {"id": task}, lambda relay: relay.relay_task(task, task_title, depends_on=deps)
    )


def plan_task_update(body: dict[str, Any]) -> RelayPlan | str:
    """Validate a task update; return its plan, or the 400 reason.

    At least one of ``status`` or ``note`` must be present; each, when present,
    must be a non-empty string.
    """
    task_id = body.get("id")
    status_value = body.get("status")
    note = body.get("note")
    if not isinstance(task_id, str) or not task_id.strip():
        return "'id' must be a non-empty string"
    if status_value is not None and (not isinstance(status_value, str) or not status_value.strip()):
        return "'status' must be a non-empty string when present"
    if note is not None and (not isinstance(note, str) or not note.strip()):
        return "'note' must be a non-empty string when present"
    if status_value is None and note is None:
        return "a task update needs at least one of 'status' or 'note'"
    task = task_id.strip()
    new_status = status_value.strip() if isinstance(status_value, str) else None
    update_note = note
    return RelayPlan(
        "task_update",
        {"id": task},
        lambda relay: relay.relay_task_update(task, status=new_status, note=update_note),
    )


_STOP_FIELDS: Final = frozenset({"scope", "reason", "idem_key"})


def plan_operation_stop(body: dict[str, Any]) -> RelayPlan | str:
    """Validate one scope stop; return its plan, or the 400 reason.

    The body is the socket frame: ``scope``, ``reason`` and ``idem_key``. The
    scope grammar and the bounds are the handler's, so a stop the endpoint
    accepts is one the socket would journal.
    """
    unknown = sorted(set(body) - _STOP_FIELDS)
    if unknown:
        return f"unknown field '{unknown[0]}'"
    try:
        request = decode_stop_request(body, tuple(VERIFIER_FOR_EFFECT))
    except OperationStopError as exc:
        return str(exc)
    scope, reason, key = request.scope, request.reason, request.idem_key
    return RelayPlan(
        "operation_stop",
        {"scope": scope, "request_key": key},
        lambda relay: relay.relay_operation_stop(scope, reason, key),
    )


def execute_relay(
    plan: RelayPlan,
    *,
    uri: str,
    operator_name: str,
    token: str | None,
    ready_timeout: float,
    response_timeout: float,
) -> FeedResponse:
    """Run one relay plan and map its outcome to an HTTP response."""
    relay = OperatorRelay(
        uri=uri,
        operator_name=operator_name,
        token=token,
        ready_timeout=ready_timeout,
        response_timeout=response_timeout,
    )
    try:
        outcome = asyncio.run(plan.run(relay))
    except (OSError, RuntimeError) as exc:
        return plain_response(HTTPStatus.SERVICE_UNAVAILABLE, f"operator relay failed: {exc}")
    document: dict[str, object] = {
        "action": plan.action,
        **plan.extra,
        "status": outcome.status,
        "detail": outcome.detail,
        "ok": outcome.ok,
    }
    if plan.action == "operation_stop":
        live = outcome.confirm.get("live")
        document["answer"] = str(outcome.confirm.get("answer") or "")
        document["replayed"] = isinstance(live, dict) and live.get("replayed") is True
    response = json_response(document)
    status = _OUTCOME_STATUS.get(outcome.status, HTTPStatus.OK)
    return FeedResponse(status, response.body, response.content_type)
