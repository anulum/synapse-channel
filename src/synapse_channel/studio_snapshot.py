# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Studio snapshot: project the dashboard payload into the command-centre shape
"""Project the read-only dashboard payload into the Studio command-centre shape.

The Studio command centre reads one JSON contract: a single verdict, a row of headline
counters, and the structured agents / claims / tasks / conflicts / risk behind them. This
module is the projection that produces it — a pure dict-to-dict reshape of the existing
``DashboardSnapshot.to_dict()`` payload (fleet + risk views), so Studio adds no new hub
call and no new state, only a curated view of what the dashboard already exposes.

The projection foregrounds the risk **verdict** (the reserved red/amber/green signal),
carries the snapshot's ``headline`` counters as computed once on the whole board
(:mod:`synapse_channel.dashboard_headline`; Studio counts nothing itself), and adds
security posture from that source. Missing sections receive renderable defaults;
these do not establish complete or current evidence. :func:`frozen_studio_snapshot`
returns a deterministic sample for offline rendering and tests.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from synapse_channel.dashboard_board_columns import build_board_columns
from synapse_channel.dashboard_headline import HEADLINE_KEYS, build_headline
from synapse_channel.dashboard_observed_health import build_observed_fleet_health
from synapse_channel.dashboard_security_posture import build_security_posture

STUDIO_SNAPSHOT_PATH = "/studio.json"
"""The HTTP path the live Studio snapshot is served at."""

UNKNOWN_VERDICT = "unknown"
"""The verdict reported when the payload carries no risk level."""


def _mapping(value: object) -> Mapping[str, Any]:
    """Return ``value`` when it is a mapping, else an empty mapping."""
    return value if isinstance(value, Mapping) else {}


def _list(value: object) -> list[Any]:
    """Return ``value`` when it is a list, else an empty list."""
    return list(value) if isinstance(value, list) else []


def _int(value: object) -> int:
    """Return ``value`` when it is a non-boolean integer, else ``0``."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _headline(dashboard: Mapping[str, Any]) -> dict[str, int]:
    """Return the snapshot's headline block; a counter it does not carry reads zero."""
    block = _mapping(dashboard.get("headline"))
    return {key: _int(block.get(key)) for key in HEADLINE_KEYS}


def build_studio_snapshot(dashboard: Mapping[str, Any]) -> dict[str, Any]:
    """Project a ``DashboardSnapshot.to_dict()`` payload into the Studio command-centre shape.

    Parameters
    ----------
    dashboard : Mapping[str, Any]
        The dashboard payload (``roster``/``state``/``board``/``manifest`` plus the derived
        ``fleet`` and ``risk`` views).

    Returns
    -------
    dict[str, Any]
        ``verdict``, ``generated_at``, a ``headline`` counter row, and the ``agents``,
        ``hub``, ``claims``, ``tasks``, ``conflicts``, ``security_posture``,
        ``observed_fleet``, and ``risk`` sections behind it. The headline is the
        snapshot's own block, copied, not counted again. Defaults do not establish
        completeness of a partial source payload.
    """
    fleet = _mapping(dashboard.get("fleet"))
    risk = _mapping(dashboard.get("risk"))
    agents = _mapping(fleet.get("agents"))
    claims = _mapping(fleet.get("claims"))
    tasks = _mapping(fleet.get("tasks"))
    board_columns = build_board_columns(
        _mapping(dashboard.get("board")),
        _mapping(dashboard.get("state")),
        task_graph=_mapping(fleet.get("task_graph")),
        closed_omitted=_int(_mapping(dashboard.get("bounds")).get("closed_omitted")),
    )
    observed_fleet = build_observed_fleet_health(dashboard)

    live = _list(agents.get("live"))
    waiters = _list(agents.get("waiters"))
    missing_waiters = _list(agents.get("missing_waiters"))
    active_claims = _list(claims.get("active_claims"))
    stale_claims = _list(claims.get("stale_claims"))
    ready = _list(tasks.get("ready"))
    blocked = _list(tasks.get("blocked"))
    conflicts = _list(fleet.get("branch_conflicts"))
    signals = _list(risk.get("signals"))
    verdict = str(risk.get("level", UNKNOWN_VERDICT))

    return {
        "verdict": verdict,
        "generated_at": fleet.get("generated_at"),
        "hub": {
            "id": str(dashboard.get("hub_id") or ""),
            "version": str(dashboard.get("hub_version") or ""),
            "config_epoch": str(dashboard.get("config_epoch") or ""),
        },
        "headline": _headline(dashboard),
        "agents": {
            "live": live,
            "waiters": waiters,
            "missing_waiters": missing_waiters,
            "seats": _list(fleet.get("seats")),
        },
        "claims": {"active": active_claims, "stale": stale_claims},
        "tasks": {
            "ready": ready,
            "blocked": blocked,
            "graph": fleet.get("task_graph"),
            "columns": board_columns,
        },
        "conflicts": conflicts,
        "security_posture": build_security_posture(dashboard),
        "observed_fleet": observed_fleet,
        "risk": {
            "level": verdict,
            "signals": signals,
            "safe_next_work": _list(risk.get("safe_next_work")),
        },
        # The scope the projection was built in, with the hub-wide counts beside it.
        "scope": dict(_mapping(dashboard.get("scope"))),
    }


def build_scoped_studio_snapshot(dashboard: Mapping[str, Any]) -> dict[str, Any]:
    """Project a scoped dashboard document for Studio, keeping a peer scope's advisory marks.

    A ``peer:<hub id>`` document shows an observed hub, not this one; its projection
    says ``advisory`` and carries the ``peer`` block, so no reader takes the observed
    rows for this hub's. Every other scope's projection is
    :func:`build_studio_snapshot`'s, unchanged.

    Parameters
    ----------
    dashboard : Mapping[str, Any]
        The document :func:`synapse_channel.dashboard_scope.scoped_document` built.

    Returns
    -------
    dict[str, Any]
        The scoped projection.
    """
    projection = build_studio_snapshot(dashboard)
    if dashboard.get("advisory") is True:
        projection["advisory"] = True
        projection["peer"] = dict(_mapping(dashboard.get("peer")))
    return projection


_SAMPLE_DASHBOARD: dict[str, Any] = {
    "fleet": {
        "agents": {
            "live": ["SCPN-FUSION-CORE/worker", "REMANENTIA/reviewer"],
            "waiters": ["SCPN-FUSION-CORE/worker"],
            "missing_waiters": ["DIRECTOR-AI/worker"],
        },
        "claims": {
            "active": 2,
            "stale": 1,
            "active_claims": [
                {"owner": "SCPN-FUSION-CORE/worker", "scope": "src/", "lease_ms": 42000},
                {"owner": "REMANENTIA/reviewer", "scope": "docs/", "lease_ms": 18000},
            ],
            "stale_claims": [{"owner": "DIRECTOR-AI/worker", "scope": "tests/"}],
        },
        "tasks": {
            "ready": ["build-wheel"],
            "blocked": [{"task_id": "publish", "depends_on": ["run-suite"]}],
        },
        "task_graph": {"nodes": 3, "edges": 1},
        "receipts": [
            {
                "task_id": "build-wheel",
                "author": "SCPN-FUSION-CORE/worker",
                "text": "release receipt: evidence=pytest tests/test_studio_snapshot.py -q",
            }
        ],
        "branch_conflicts": [],
        "generated_at": 1782760000.0,
    },
    "board": {
        "tasks": [
            {"task_id": "build-wheel", "title": "Build wheel", "status": "open"},
            {
                "task_id": "publish",
                "title": "Publish release",
                "status": "blocked",
                "depends_on": ["run-suite"],
            },
            {
                "task_id": "run-suite",
                "title": "Run focused suite",
                "status": "in_progress",
            },
        ],
        "ready": ["build-wheel"],
        "progress": [],
    },
    "state": {
        "active_claims": [
            {
                "task_id": "run-suite",
                "owner": "SCPN-FUSION-CORE/worker",
                "status": "working",
                "lease_expires_at": 1782760060.0,
                "paths": ["tests/"],
            },
            {
                "task_id": "docs-refresh",
                "owner": "REMANENTIA/reviewer",
                "note": "Refresh docs",
                "status": "claimed",
                "lease_expires_at": 1782760040.0,
                "paths": ["docs/"],
            },
        ],
        "generated_at": 1782760000.0,
    },
    "risk": {
        "level": "amber",
        "signals": [
            {
                "level": "amber",
                "category": "waiter",
                "subject": "DIRECTOR-AI/worker",
                "detail": "declared but no live waiter",
            }
        ],
        "safe_next_work": ["build-wheel", "run-suite"],
    },
    "manifest": [
        {
            "agent": "SCPN-FUSION-CORE/worker",
            "skills": ["sandbox"],
            "task_classes": ["wasm"],
        }
    ],
    "agent_roles": {"SCPN-FUSION-CORE/worker": ["SYNAPSE-CHANNEL/operator"]},
    "config_epoch": "sha256:demo",
    "hub_id": "studio-demo",
    "hub_version": "0.98.21",
    "observed_peers": [{"hub_id": "ml350", "reachable": True}],
}
"""The fixed dashboard payload behind :func:`frozen_studio_snapshot`."""


def frozen_studio_snapshot() -> dict[str, Any]:
    """Return a deterministic, representative Studio snapshot for offline rendering and tests.

    Built by running :func:`build_studio_snapshot` over a fixed dashboard payload, so the
    sample exercises the real projection rather than hand-mirroring its shape.
    """
    payload = dict(_SAMPLE_DASHBOARD)
    # The sample's headline comes from the same computation the live snapshot uses.
    payload["headline"] = build_headline(
        payload["board"], payload["fleet"], payload["risk"], build_observed_fleet_health(payload)
    )
    return build_studio_snapshot(payload)
