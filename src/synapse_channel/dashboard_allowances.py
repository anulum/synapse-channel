# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — operator-only local allowance observations over HTTP
"""Authorise private allowance reads before touching the owner-local ledger."""

from __future__ import annotations

import ipaddress
import json
from collections.abc import Callable
from datetime import UTC, datetime
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs

from synapse_channel.core.allowance_dashboard import allowance_dashboard_report
from synapse_channel.core.entitlement_store import EntitlementStoreError, default_entitlement_store
from synapse_channel.dashboard_access import DashboardAccessPolicy
from synapse_channel.dashboard_access_http import AccessHttpDecision

ALLOWANCES_PATH = "/allowances.json"
"""The local dashboard route; it is not a hub or observed-peer surface."""


def allowance_reader(
    store: Path | None,
) -> Callable[[str, str, str | None, DashboardAccessPolicy, str], AccessHttpDecision | None]:
    """Bind an owner-local ledger to a handler's private-route dispatcher.

    Parameters
    ----------
    store : Path | None
        Owner ledger selected by this dashboard start, or its normal default.

    Returns
    -------
    Callable[[str, str, str | None, DashboardAccessPolicy, str], AccessHttpDecision | None]
        Dispatcher accepting path, query, authorization, current access policy
        and actual bound host. It returns None for routes outside this adapter.
    """

    def read(
        path: str,
        query: str,
        authorization: str | None,
        policy: DashboardAccessPolicy,
        bind_host: str,
    ) -> AccessHttpDecision | None:
        """Route this start's allowance requests using the actual server address."""
        if path != ALLOWANCES_PATH:
            return None
        return allowance_response(
            query,
            authorization,
            policy,
            store,
            local=ipaddress.ip_address(bind_host).is_loopback,
        )

    return read


def allowance_response(
    query: str,
    authorization: str | None,
    policy: DashboardAccessPolicy,
    store: Path | None,
    *,
    local: bool,
) -> AccessHttpDecision:
    """Return owner-local allowance observations only to an operator credential.

    Parameters
    ----------
    query : str
        Optional days=7 or days=30 query, without duplicate or unknown keys.
    authorization : str | None
        Request bearer, resolved independently of open read principals.
    policy : DashboardAccessPolicy
        The server-authored credential and role policy.
    store : Path | None
        Explicit ledger override, or the normal owner-local default.
    local : bool
        Whether the actual server bind is a loopback address.

    Returns
    -------
    AccessHttpDecision
        Bounded JSON on success. Non-local binds, missing credentials, viewer
        roles, invalid queries and unavailable evidence return 404, 401, 403,
        400 and 503 respectively. No error returns a stale payload.
    """
    headers = (("Vary", "Authorization"),)
    if not local:
        return AccessHttpDecision(HTTPStatus.NOT_FOUND, b"not found", headers=headers)
    principal = policy.resolve_credential(authorization)
    if principal is None:
        return AccessHttpDecision(
            HTTPStatus.UNAUTHORIZED, b"bearer required", authenticate=True, headers=headers
        )
    if not principal.capabilities.read or principal.role not in {"operator", "admin"}:
        return AccessHttpDecision(
            HTTPStatus.FORBIDDEN, b"operator credential required", headers=headers
        )
    try:
        if len(query) > 128:
            raise ValueError("query exceeds limit")
        fields = parse_qs(query, keep_blank_values=True, strict_parsing=True)
        days = fields.get("days", ["30"])
        if set(fields) - {"days"} or len(days) != 1 or days[0] not in {"7", "30"}:
            raise ValueError("invalid history window")
    except ValueError:
        return AccessHttpDecision(
            HTTPStatus.BAD_REQUEST, b"history must be days=7 or days=30", headers=headers
        )
    try:
        report = allowance_dashboard_report(
            default_entitlement_store() if store is None else store,
            as_of=datetime.now(UTC),
            days=int(days[0]),
        )
        body = json.dumps(report, separators=(",", ":")).encode("utf-8")
        if len(body) > 1048576:
            return AccessHttpDecision(
                HTTPStatus.SERVICE_UNAVAILABLE, b"allowance evidence exceeds limit", headers=headers
            )
    except (EntitlementStoreError, OSError, ValueError):
        return AccessHttpDecision(
            HTTPStatus.SERVICE_UNAVAILABLE, b"allowance evidence unavailable", headers=headers
        )
    return AccessHttpDecision(HTTPStatus.OK, body, principal, headers=headers)
