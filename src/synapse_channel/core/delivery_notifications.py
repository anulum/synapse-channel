# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — delivery notification projections
"""Bind stored recipient offers and status notices to the admission and journal."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


def offer_matches(
    offer: Mapping[str, Any],
    request: Mapping[str, Any],
    operation_key: str,
    notification_id: str,
    selected_mode: str,
    quality: str,
) -> bool:
    """Check required routing and supplied delivery fields, including compact offers."""
    required = {
        "operation_key": operation_key,
        "notification_id": notification_id,
        "target": request["target"],
        "target_incarnation": request["target_incarnation"],
    }
    if any(offer.get(field) != value for field, value in required.items()):
        return False
    optional = {
        "type": "delivery_offer",
        "sender": request["sender"],
        "origin_hub": request["origin_hub"],
        "request_id": request["request_id"],
        "task_id": request["task_id"],
        "mode": request["mode"],
        "requested_mode": request["mode"],
        "selected_mode": selected_mode,
        "quality": quality,
        "deadline": request["deadline"],
        "body": request["body"],
        "protocol_version": 3,
    }
    return all(
        type(offer[field]) is type(value) and offer[field] == value
        for field, value in optional.items()
        if field in offer
    )


@dataclass(frozen=True, slots=True)
class StatusProjection:
    """Keep the status at a single transition, independent of later state changes."""

    stage: str
    cancel_requested: bool
    event_seq: int
    source: str

    def frame(
        self, request: Mapping[str, Any], operation_key: str, notification_id: str, audience: str
    ) -> dict[str, Any]:
        """Render the exact protocol-v3 status for this event and the original request."""
        return {
            "type": "delivery_status",
            "sender": "SynapseHub",
            "audience": audience,
            "operation_key": operation_key,
            "request_id": request["request_id"],
            "task_id": request["task_id"],
            "target": request["target"],
            "target_incarnation": request["target_incarnation"],
            "stage": self.stage,
            "cancel_requested": self.cancel_requested,
            "notification_id": notification_id,
            "event_seq": self.event_seq,
            "source": self.source,
            "protocol_version": 3,
        }
