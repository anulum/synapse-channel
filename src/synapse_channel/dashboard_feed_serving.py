# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — read-side dashboard feed serving (pure responses)
"""Read-side dashboard feeds computed as plain response values.

Every function here answers one dashboard GET route and returns a
:class:`FeedResponse` instead of writing to a socket, so the feed logic is
testable without an HTTP server and the handler in
:mod:`synapse_channel.dashboard` stays a thin shell. The uniform store-feed
posture lives in one place (:func:`_store_feed`): 404 when the backing store
is not configured (the cockpit panel states the feed is absent), 503 when
the store exists but cannot be read (fail-visible, never an empty document
pretending quiet), and 400 for a malformed query parameter.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any, Final
from urllib.parse import parse_qs

from synapse_channel.core.reliability import reliability_to_json, run_reliability_report
from synapse_channel.dashboard_operations_feed import (
    DEFAULT_OPERATIONS_LIMIT,
    MAX_OPERATION_ID_LENGTH,
    build_operation_chain_feed,
    build_operations_feed,
)
from synapse_channel.dashboard_postmortem_feed import (
    MAX_POSTMORTEM_TASK_ID_LENGTH,
    build_postmortem_feed,
)
from synapse_channel.dashboard_scope_groups import SCOPE_GROUPS_FLAG
from synapse_channel.dashboard_store_feeds import (
    DEFAULT_EVENTS_LIMIT,
    DEFAULT_FINDINGS_LIMIT,
    MAX_EVENTS_LIMIT,
    DashboardCausalityInputError,
    DashboardCausalityTaskNotFoundError,
    build_causality_feed,
    build_events_tail,
    build_federation_feed,
    build_findings_feed,
    build_health_anomalies_feed,
    build_merkle_proof_feed,
    build_metrics_feed,
    build_operator_actions_feed,
    build_receipts_feed,
    build_sessions_feed,
    build_state_at_feed,
    build_waits_feed,
    latest_cursor,
)

_LOGGER = logging.getLogger(__name__)
_FEED_UNAVAILABLE = "dashboard feed unavailable; check server diagnostics"


@dataclass(frozen=True)
class FeedResponse:
    """One computed HTTP response: status, body, and bare content type.

    Attributes
    ----------
    status : HTTPStatus
        Status code the handler writes.
    body : bytes
        Response body, already encoded.
    content_type : str
        Bare media type (the handler appends the charset parameter).
    """

    status: HTTPStatus
    body: bytes
    content_type: str


def plain_response(status: HTTPStatus, message: str) -> FeedResponse:
    """Return a one-line ``text/plain`` response ending in a newline."""
    return FeedResponse(status, f"{message}\n".encode(), "text/plain")


def json_response(document: dict[str, object]) -> FeedResponse:
    """Return a deterministic (sorted-keys) ``application/json`` 200."""
    return FeedResponse(
        HTTPStatus.OK,
        json.dumps(document, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        "application/json",
    )


# SQLite stores integers as signed 64-bit. A query integer beyond that range parses
# fine as an unbounded Python int, then raises OverflowError deep inside a store
# query — a 500. The feed serving bounds it here so an out-of-range value is a 400.
_SQLITE_INT_MIN: Final = -(2**63)
_SQLITE_INT_MAX: Final = 2**63 - 1


def bounded_query_int(raw: str) -> int:
    """Parse a query integer, rejecting values outside SQLite's 64-bit range.

    Parameters
    ----------
    raw : str
        Query value to parse.

    Returns
    -------
    int
        The parsed integer, within SQLite's signed 64-bit range.

    Raises
    ------
    ValueError
        For a non-numeric value, or one too large to reach the durable store
        safely. Every feed route maps this to a ``400``.
    """
    value = int(raw)
    if not _SQLITE_INT_MIN <= value <= _SQLITE_INT_MAX:
        raise ValueError("integer out of range")
    return value


@dataclass(frozen=True)
class OptionalSurface:
    """One read surface a dashboard serves only when its start named the store it reads."""

    name: str
    path: str
    flag: str


OPTIONAL_SURFACES: Final[tuple[OptionalSurface, ...]] = (
    OptionalSurface("reliability", "/reliability.json", "--feeds-db"),
    OptionalSurface("events", "/events.json", "--feeds-db"),
    OptionalSurface("metrics", "/metrics.json", "--feeds-db"),
    OptionalSurface("state-at", "/state-at.json", "--feeds-db"),
    OptionalSurface("merkle-proof", "/merkle-proof.json", "--feeds-db"),
    OptionalSurface("health-anomalies", "/health-anomalies.json", "--feeds-db"),
    OptionalSurface("causality", "/causality.json", "--feeds-db"),
    OptionalSurface("findings", "/findings.json", "--feeds-db"),
    OptionalSurface("sessions", "/sessions.json", "--feeds-db"),
    OptionalSurface("waits", "/waits.json", "--feeds-db"),
    OptionalSurface("operator-actions", "/operator-actions.json", "--feeds-db"),
    OptionalSurface("receipts", "/receipts.json", "--feeds-db"),
    OptionalSurface("postmortem", "/postmortem.json", "--feeds-db"),
    OptionalSurface("operations", "/operations.json", "--feeds-db"),
    OptionalSurface("federation", "/federation.json", "--federation-store"),
    OptionalSurface("attention", "/attention.json", "--attention-store"),
)
"""Every optional read surface with the start flag that turns it on.

One table answers both "what does this start serve" (:func:`capability_summary`,
``/capabilities.json``) and each surface's own absence (:func:`absent_surface`),
so the two cannot disagree.
"""

_SURFACES: Final = {surface.name: surface for surface in OPTIONAL_SURFACES}


def absent_surface(name: str) -> FeedResponse:
    """Return the honest-absence 404 of the optional surface ``name``, naming its flag."""
    surface = _SURFACES[name]
    return plain_response(
        HTTPStatus.NOT_FOUND,
        f"{surface.name} feed not configured; start the dashboard with {surface.flag}",
    )


def configured_flags(
    *,
    feeds_db: object,
    federation_store: object,
    attention_store: object,
    scope_groups: object = None,
) -> frozenset[str]:
    """Return the optional flags a start was given, from the stores and files it names."""
    stores = {
        "--feeds-db": feeds_db,
        "--federation-store": federation_store,
        "--attention-store": attention_store,
        SCOPE_GROUPS_FLAG: scope_groups,
    }
    return frozenset(flag for flag, store in stores.items() if store is not None)


def capability_summary(
    configured_flags: frozenset[str], *, setup: Mapping[str, object] | None = None
) -> dict[str, object]:
    """Return what this start serves: each optional surface, whether it is on, and its flag.

    The declared groups are not a surface of their own: they add ``group:<name>``
    scopes to the snapshot and the feeds, so ``scope_groups`` says whether this start
    declares them and which flag would. ``setup`` says whether this start serves
    setup and, when it does not, the first reason; a start that names none did not
    arm it.
    """
    surfaces = [
        {
            "name": surface.name,
            "path": surface.path,
            "flag": surface.flag,
            "configured": surface.flag in configured_flags,
        }
        for surface in OPTIONAL_SURFACES
    ]
    return {
        "surfaces": surfaces,
        "configured": sum(1 for surface in surfaces if surface["configured"]),
        "total": len(surfaces),
        "scope_groups": {
            "flag": SCOPE_GROUPS_FLAG,
            "configured": SCOPE_GROUPS_FLAG in configured_flags,
        },
        "setup": dict(setup) if setup is not None else {"advertised": False, "reason": "unarmed"},
    }


def _store_feed(build: Callable[[], dict[str, Any]]) -> FeedResponse:
    """Build and encode a feed, exposing only authored query refusals."""
    try:
        return json_response(build())
    except DashboardCausalityTaskNotFoundError as exc:
        return plain_response(HTTPStatus.NOT_FOUND, str(exc))
    except DashboardCausalityInputError as exc:
        return plain_response(HTTPStatus.BAD_REQUEST, str(exc))
    except Exception:
        _LOGGER.exception("Dashboard store feed could not be served")
        return plain_response(HTTPStatus.SERVICE_UNAVAILABLE, _FEED_UNAVAILABLE)


def serve_reliability(db: Path | None, key_file: Path | None) -> FeedResponse:
    """Serve the reliability audit-signal report, or its honest absence."""
    if db is None:
        return absent_surface("reliability")
    return _store_feed(
        lambda: dict(reliability_to_json(run_reliability_report(db, key_file=key_file)))
    )


def serve_metrics_feed(db: Path | None) -> FeedResponse:
    """Serve store-attested log metrics, or their honest absence.

    The document itself explains that the live process registry lives on the
    hub's own ``/metrics`` endpoint, not here.
    """
    if db is None:
        return absent_surface("metrics")
    return _store_feed(lambda: build_metrics_feed(db))


def serve_state_at(db: Path | None, query: str) -> FeedResponse:
    """Serve the coordination state reconstructed as of ``?seq=N``.

    Store-derived time-travel: bounded replay of the durable log to ``seq``,
    the state and board in the live-snapshot shape plus ``as_of_seq`` and
    ``log_end_seq``. Presence/roster is not journalled and is omitted (the
    document says so).
    """
    if db is None:
        return absent_surface("state-at")
    raw = parse_qs(query).get("seq", ["0"])[0]
    try:
        seq = bounded_query_int(raw)
    except ValueError:
        return plain_response(HTTPStatus.BAD_REQUEST, "seq must be an integer")
    return _store_feed(lambda: build_state_at_feed(db, seq=seq))


def serve_merkle_proof(db: Path | None, query: str) -> FeedResponse:
    """Serve an inclusion proof for the event named by ``?seq=N``.

    Store-derived tamper-evidence: an RFC 6962 Merkle inclusion proof a
    cockpit row's *verify* button checks against the tree root. A ``seq`` the
    committed log does not hold yields ``{"present": false}`` with a note,
    never a fabricated proof.
    """
    if db is None:
        return absent_surface("merkle-proof")
    raw = parse_qs(query).get("seq", ["0"])[0]
    try:
        seq = bounded_query_int(raw)
    except ValueError:
        return plain_response(HTTPStatus.BAD_REQUEST, "seq must be an integer")
    return _store_feed(lambda: build_merkle_proof_feed(db, seq=seq))


def serve_health_anomalies(db: Path | None) -> FeedResponse:
    """Serve the coordination-anomaly report, or its honest absence.

    Orphaned, dangling, and stale coordination signals the causality graph
    makes visible, with an ``anomaly_count`` for a cockpit badge. Fired
    alerts stay collector-side off ``/metrics``; this is only what the
    durable log can prove.
    """
    if db is None:
        return absent_surface("health-anomalies")
    return _store_feed(lambda: build_health_anomalies_feed(db))


def serve_findings(db: Path | None, query: str) -> FeedResponse:
    """Serve the recorded findings, newest first, or their honest absence.

    ``before`` (an exclusive sequence cursor) pages back; ``limit`` caps a page.
    Malformed numbers and a cursor below one are a 400 naming the parameter.
    """
    if db is None:
        return absent_surface("findings")
    params = parse_qs(query)
    try:
        limit = bounded_query_int(params.get("limit", [str(DEFAULT_FINDINGS_LIMIT)])[0])
        before_raw = params.get("before")
        before = None if before_raw is None else bounded_query_int(before_raw[0])
    except ValueError:
        return plain_response(HTTPStatus.BAD_REQUEST, "before and limit must be integers")
    if before is not None and before < 1:
        return plain_response(HTTPStatus.BAD_REQUEST, "before must be at least 1")
    return _store_feed(lambda: build_findings_feed(db, before=before, limit=limit))


def serve_sessions(db: Path | None) -> FeedResponse:
    """Serve the opt-in session-telemetry report, or its honest absence.

    Aggregates the ``session_metric`` notes the fleet left in the durable
    log. Opt-in operational telemetry, never hub-core collected — a log with
    no notes reports empty sessions and zeroed totals, not a fabricated cost.
    """
    if db is None:
        return absent_surface("sessions")
    return _store_feed(lambda: build_sessions_feed(db))


def serve_waits(db: Path | None) -> FeedResponse:
    """Serve the pending coordination gates, or their honest absence.

    Non-terminal tasks blocked on incomplete dependencies — who is waiting,
    on which dependency ids, and since when — reconstructed from the durable
    log. Transient socket waiters are not journalled and are omitted.
    """
    if db is None:
        return absent_surface("waits")
    return _store_feed(lambda: build_waits_feed(db))


def serve_operator_actions(db: Path | None, query: str) -> FeedResponse:
    """Serve governed operator-action history from the durable log.

    Audit-only: no inferred actions beyond journalled ``operator_relay``
    events; 400 on a malformed cursor or limit.
    """
    if db is None:
        return absent_surface("operator-actions")
    params = parse_qs(query)
    try:
        since = bounded_query_int(params.get("since", ["0"])[0])
        limit = bounded_query_int(params.get("limit", ["50"])[0])
    except ValueError:
        return plain_response(HTTPStatus.BAD_REQUEST, "since and limit must be integers")
    return _store_feed(lambda: build_operator_actions_feed(db, since=since, limit=limit))


def serve_receipts(db: Path | None, query: str) -> FeedResponse:
    """Serve the universal receipt feed from the durable log.

    No inferred receipts beyond event families that carry receipt semantics;
    400 on malformed ``since`` or ``limit``.
    """
    if db is None:
        return absent_surface("receipts")
    params = parse_qs(query)
    try:
        since = bounded_query_int(params.get("since", ["0"])[0])
        limit = bounded_query_int(params.get("limit", ["100"])[0])
    except ValueError:
        return plain_response(HTTPStatus.BAD_REQUEST, "since and limit must be integers")
    return _store_feed(lambda: build_receipts_feed(db, since=since, limit=limit))


def serve_postmortem(db: Path | None, key_file: Path | None, query: str) -> FeedResponse:
    """Serve one replayable task postmortem from ``?task=ID``.

    The task id is required, singular, and bounded before the durable store is
    touched. An unknown task returns a successful document with
    ``present=false``; only missing configuration or unreadable storage fail.
    """
    if db is None:
        return absent_surface("postmortem")
    values = parse_qs(query, keep_blank_values=True).get("task", [])
    task_id = values[0].strip() if len(values) == 1 else ""
    if not task_id or len(task_id) > MAX_POSTMORTEM_TASK_ID_LENGTH:
        return plain_response(
            HTTPStatus.BAD_REQUEST,
            "task must be one non-empty identifier of at most "
            f"{MAX_POSTMORTEM_TASK_ID_LENGTH} characters",
        )
    return _store_feed(lambda: build_postmortem_feed(db, task_id, key_file=key_file))


def serve_operations(db: Path | None, key_file: Path | None, query: str) -> FeedResponse:
    """Serve the declared operations, newest first, or one operation's chain from ``?operation=ID``.

    ``before`` (an exclusive declaration-sequence cursor) pages back and ``limit``
    caps a page. ``operation`` is one non-empty bounded id. A malformed number, a
    cursor below one, or a bad id is a 400 naming the parameter, refused before the
    store is touched.
    """
    if db is None:
        return absent_surface("operations")
    params = parse_qs(query, keep_blank_values=True)
    if "operation" in params:
        values = params["operation"]
        operation = values[0].strip() if len(values) == 1 else ""
        if not operation or len(operation) > MAX_OPERATION_ID_LENGTH:
            return plain_response(
                HTTPStatus.BAD_REQUEST,
                "operation must be one non-empty identifier of at most "
                f"{MAX_OPERATION_ID_LENGTH} characters",
            )
        return _store_feed(lambda: build_operation_chain_feed(db, operation, key_file=key_file))
    try:
        limit = bounded_query_int(params.get("limit", [str(DEFAULT_OPERATIONS_LIMIT)])[0])
        before_raw = params.get("before")
        before = None if before_raw is None else bounded_query_int(before_raw[0])
    except ValueError:
        return plain_response(HTTPStatus.BAD_REQUEST, "before and limit must be integers")
    if before is not None and before < 1:
        return plain_response(HTTPStatus.BAD_REQUEST, "before must be at least 1")
    return _store_feed(
        lambda: build_operations_feed(db, before=before, limit=limit, key_file=key_file)
    )


def serve_events(db: Path | None, query: str) -> FeedResponse:
    """Serve the raw event-log tail past a cursor, or its honest absence.

    Parameters are ``since`` (exclusive sequence cursor, or ``latest`` for
    the tail shortcut), ``limit``, and the optional ``history=1`` latest-tail
    bootstrap. Malformed numbers are a 400 naming the parameter, not a silent
    default.
    """
    if db is None:
        return absent_surface("events")
    params = parse_qs(query)
    since_raw = params.get("since", ["0"])[0]
    try:
        limit = bounded_query_int(params.get("limit", [str(DEFAULT_EVENTS_LIMIT)])[0])
        history = bounded_query_int(params.get("history", ["0"])[0])
        since = None if since_raw == "latest" else bounded_query_int(since_raw)
    except ValueError:
        return plain_response(
            HTTPStatus.BAD_REQUEST,
            "since must be an integer or 'latest'; limit and history must be integers",
        )
    if history not in (0, 1) or (history == 1 and since is not None):
        return plain_response(
            HTTPStatus.BAD_REQUEST,
            "history must be 0 or 1 and is supported only with since=latest",
        )

    def build() -> dict[str, Any]:
        # the tail shortcut: start at the log's end instead of walking a
        # large history just to catch up to now
        cursor = latest_cursor(db) if since is None else since
        if history == 1:
            bounded = max(1, min(limit, MAX_EVENTS_LIMIT))
            document = build_events_tail(
                db,
                since=max(0, cursor - bounded),
                limit=bounded,
            )
            backfill_cursor = document.get("next_cursor")
            if not isinstance(backfill_cursor, int):
                raise ValueError("events tail cursor is not an integer")
            document["next_cursor"] = max(cursor, backfill_cursor)
            document["history_included"] = True
            return document
        return build_events_tail(db, since=cursor, limit=limit)

    return _store_feed(build)


def serve_causality(db: Path | None, query: str) -> FeedResponse:
    """Answer one causality query in the CLI's exact JSON shape.

    ``seq=N`` or ``task=ID`` anchors the query; ``direction`` defaults to
    ``causes``. A bad anchor or direction is a 400 with the reason; a task
    the log never recorded is a 404 — absent, not invented.
    """
    if db is None:
        return absent_surface("causality")
    params = parse_qs(query)
    direction = params.get("direction", ["causes"])[0]
    task = params.get("task", [None])[0]
    seq_raw = params.get("seq", [None])[0]
    try:
        seq = bounded_query_int(seq_raw) if seq_raw is not None else None
    except ValueError:
        return plain_response(HTTPStatus.BAD_REQUEST, "seq must be an integer")
    return _store_feed(lambda: build_causality_feed(db, direction=direction, seq=seq, task=task))


def serve_federation(store: Path | None) -> FeedResponse:
    """Serve the imported peerings, or the feed's honest absence."""
    if store is None:
        return absent_surface("federation")
    return _store_feed(lambda: build_federation_feed(store))


_DIST_CONTENT_TYPES = {
    ".html": "text/html",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".map": "application/json",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".txt": "text/plain",
}
"""Suffixes the cockpit dist serving recognises; anything else is refused."""

_NOT_FOUND: Final = FeedResponse(HTTPStatus.NOT_FOUND, b"not found\n", "text/plain")


PACKAGED_COCKPIT = Path(__file__).resolve().parent / "dashboard_assets" / "cockpit"
"""Where the package carries the built cockpit (``tools/vendor_cockpit_build.py`` writes it)."""


def packaged_cockpit_dist(directory: Path = PACKAGED_COCKPIT) -> Path | None:
    """Return the cockpit build the package carries, or ``None`` when it carries none."""
    return directory if (directory / "index.html").is_file() else None


def serve_cockpit_dist(dist_dir: Path | None, prefix: str, path: str) -> FeedResponse:
    """Serve one file from the operator-named cockpit build directory.

    ``prefix`` alone maps to ``index.html``; every other path resolves inside
    the named directory and is refused when it escapes it (path traversal),
    carries an unrecognised suffix, or does not exist.
    """
    if dist_dir is None:
        return plain_response(
            HTTPStatus.NOT_FOUND,
            "cockpit build not configured; start the dashboard with --cockpit-dist",
        )
    relative = path[len(prefix) :] if path.startswith(prefix) else ""
    if relative == "":
        relative = "index.html"
    root = dist_dir.resolve()
    target = (root / relative).resolve()
    if not target.is_relative_to(root):
        return _NOT_FOUND
    content_type = _DIST_CONTENT_TYPES.get(target.suffix.lower())
    if content_type is None or not target.is_file():
        return _NOT_FOUND
    return FeedResponse(HTTPStatus.OK, target.read_bytes(), content_type)


def serve_public_cockpit_asset(
    dist_dir: Path | None, prefix: str, path: str
) -> FeedResponse | None:
    """Return one validated token-free cockpit shell asset, if ``path`` names one.

    The React shell must load before it can ask for a dashboard bearer. This is
    deliberately narrower than a prefix bypass: only an existing file accepted
    by :func:`serve_cockpit_dist` is public; unknown, escaping, and odd-suffix
    paths remain behind normal dashboard authentication.
    """
    if path != prefix.rstrip("/") and not path.startswith(prefix):
        return None
    response = serve_cockpit_dist(dist_dir, prefix, path)
    return response if response.status == HTTPStatus.OK else None
