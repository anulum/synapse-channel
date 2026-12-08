# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — versioned multiplexed dashboard live transport
"""Frame and cursor contracts for the cockpit's multiplexed NDJSON stream."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Final
from urllib.parse import parse_qs

from synapse_channel.core.protocol import loads_document
from synapse_channel.dashboard_feed_serving import FeedResponse

LIVE_TRANSPORT_PATH: Final = "/live.ndjson"
"""Authenticated same-origin endpoint for the versioned cockpit stream."""

LIVE_TRANSPORT_VERSION: Final = 1
"""Current frame-envelope version."""

LIVE_TRANSPORT_CONTENT_TYPE: Final = "application/x-ndjson"
"""Media type used for one-JSON-object-per-line delivery."""

LIVE_TRANSPORT_CHANNELS: Final = ("snapshot", "events", "receipts", "operator_actions")
"""High-frequency feeds carried by the first transport version."""

MAX_DIAGNOSTIC_CYCLES: Final = 8
"""Upper bound for the optional finite-stream diagnostic query."""


@dataclass
class LiveTransportCursor:
    """Monotonic durable-feed cursors retained for one stream connection."""

    events: int | None = None
    receipts: int = 0
    operator_actions: int = 0

    def query(self, channel: str) -> str:
        """Return the bounded query for ``channel`` and the current cursor."""
        if channel == "events":
            if self.events is None:
                return "since=latest&limit=250&history=1"
            return f"since={self.events}&limit=1000"
        if channel == "receipts":
            return f"since={self.receipts}&limit=100"
        if channel == "operator_actions":
            return f"since={self.operator_actions}&limit=100"
        raise ValueError(f"unknown live transport channel: {channel}")

    def advance(self, channel: str, document: dict[str, Any]) -> None:
        """Advance one cursor from a successfully decoded feed document."""
        raw = document.get("next_cursor")
        if not isinstance(raw, int) or isinstance(raw, bool) or raw < 0:
            return
        if channel == "events":
            current = -1 if self.events is None else self.events
            self.events = max(current, raw)
        elif channel == "receipts":
            self.receipts = max(self.receipts, raw)
        elif channel == "operator_actions":
            self.operator_actions = max(self.operator_actions, raw)


@dataclass
class LiveFrameSequence:
    """Encode strictly increasing frames for one connection id."""

    connection_id: str
    sequence: int = 0

    def encode(
        self,
        kind: str,
        *,
        sent_at: int,
        channel: str | None = None,
        status: str | None = None,
        data: object | None = None,
        detail: str | None = None,
    ) -> bytes:
        """Return one canonical UTF-8 NDJSON frame and advance the sequence."""
        self.sequence += 1
        frame: dict[str, object] = {
            "version": LIVE_TRANSPORT_VERSION,
            "connection_id": self.connection_id,
            "sequence": self.sequence,
            "kind": kind,
            "sent_at": sent_at,
        }
        if channel is not None:
            frame["channel"] = channel
        if status is not None:
            frame["status"] = status
        if data is not None:
            frame["data"] = data
        if detail is not None:
            frame["detail"] = detail
        return (
            json.dumps(frame, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"
        ).encode("utf-8")


def decode_feed_response(response: FeedResponse) -> tuple[str, object | None, str | None]:
    """Map one existing feed response into an honest stream-channel state."""
    if response.status is HTTPStatus.NOT_FOUND:
        return "absent", None, response.body.decode("utf-8", errors="replace").strip()
    if response.status is not HTTPStatus.OK:
        return "error", None, response.body.decode("utf-8", errors="replace").strip()
    try:
        document = loads_document(response.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return "error", None, "feed returned invalid JSON"
    if not isinstance(document, dict):
        return "error", None, "feed returned a non-object JSON document"
    return "live", document, None


def _seat_without_ages(seat: object) -> object:
    """Return one seat row without the parts of its reaction that grow with the clock."""
    if not isinstance(seat, dict) or not isinstance(seat.get("reaction"), dict):
        return seat
    reaction = {
        key: value
        for key, value in seat["reaction"].items()
        if key not in ("last_reaction_age", "mark")
    }
    return {**seat, "reaction": reaction}


def snapshot_fingerprint(document: dict[str, Any]) -> str:
    """Hash snapshot evidence while excluding the stamps that change on every fetch.

    Two snapshots of an unchanged hub differ only in ``fleet.generated_at`` (the
    dashboard's render time), ``state.generated_at`` (the hub's clock when it
    answered), ``state.agents[*].last_seen`` (liveness stamps, including the
    dashboard observer's own heartbeat on each fetch) and, in each seat's
    ``reaction``, ``last_reaction_age`` and the ``mark`` worded from it, which grow
    with the clock. None of them is evidence of a change in work, so all are left
    out; whether a seat is proven live stays in. ``document`` is not changed.
    """
    stable = dict(document)
    fleet = stable.get("fleet")
    if isinstance(fleet, dict):
        stable["fleet"] = {key: value for key, value in fleet.items() if key != "generated_at"}
        seats = fleet.get("seats")
        if isinstance(seats, list):
            stable["fleet"]["seats"] = [_seat_without_ages(seat) for seat in seats]
    state = stable.get("state")
    if isinstance(state, dict):
        stable["state"] = {key: value for key, value in state.items() if key != "generated_at"}
        agents = state.get("agents")
        if isinstance(agents, list):
            stable["state"]["agents"] = [
                {k: v for k, v in agent.items() if k != "last_seen"}
                if isinstance(agent, dict)
                else agent
                for agent in agents
            ]
    encoded = json.dumps(
        stable,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def parse_live_query(query: str) -> tuple[int | None, list[str]]:
    """Parse the live stream's optional ``cycles`` bound and its ``scope`` values.

    An absent ``cycles`` means an open-ended production stream; an absent
    ``scope`` means the whole hub. Any other parameter, and a duplicated, empty,
    non-decimal, zero or over-large ``cycles``, fail closed with ``ValueError``.
    The ``scope`` values are returned unparsed for
    :func:`synapse_channel.dashboard_scope.parse_scope`.
    """
    if not query:
        return None, []
    parsed = parse_qs(query, keep_blank_values=True, strict_parsing=True)
    if not set(parsed) <= {"cycles", "scope"}:
        raise ValueError("live stream accepts only the cycles and scope parameters")
    cycles = _parse_cycles(parsed["cycles"]) if "cycles" in parsed else None
    return cycles, parsed.get("scope", [])


def parse_diagnostic_cycles(query: str) -> int | None:
    """Parse an optional bounded ``cycles`` query used by diagnostics and tests.

    An absent query means an open-ended production stream. Unknown, duplicated,
    empty, non-decimal, zero, or over-large values fail closed with ``ValueError``,
    and so does a ``scope``, which only :func:`parse_live_query` accepts.
    """
    cycles, scope = parse_live_query(query)
    if scope:
        raise ValueError("diagnostic cycles accept only one cycles parameter")
    return cycles


def _parse_cycles(values: list[str]) -> int:
    """Return the one bounded ``cycles`` value, or fail closed."""
    if len(values) != 1:
        raise ValueError("live stream accepts only one cycles parameter")
    raw = values[0]
    if not raw.isdecimal():
        raise ValueError("live stream cycles must be a positive decimal integer")
    cycles = int(raw)
    if cycles < 1 or cycles > MAX_DIAGNOSTIC_CYCLES:
        raise ValueError(f"live stream cycles must be within 1..{MAX_DIAGNOSTIC_CYCLES}")
    return cycles
