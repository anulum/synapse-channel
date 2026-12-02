# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Shared federation records and event types
"""Shared federation records and event types."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ._public import resolve_export

if TYPE_CHECKING:
    from synapse_channel.core.federation import FederationPeer
    from synapse_channel.core.federation_store import FederationRecord
    from synapse_channel.core.journal import EventKind
    from synapse_channel.core.multihub_merge import HubEvent
    from synapse_channel.core.persistence import StoredEvent
    from synapse_channel.core.persistence_store_format import JournalInstance

__all__ = [
    "EventKind",
    "FederationPeer",
    "FederationRecord",
    "HubEvent",
    "JournalInstance",
    "StoredEvent",
]

__getattr__ = partial(
    resolve_export,
    __name__,
    {
        "EventKind": "synapse_channel.core.journal",
        "FederationPeer": "synapse_channel.core.federation",
        "FederationRecord": "synapse_channel.core.federation_store",
        "HubEvent": "synapse_channel.core.multihub_merge",
        "JournalInstance": "synapse_channel.core.persistence_store_format",
        "StoredEvent": "synapse_channel.core.persistence",
    },
)
__dir__ = __all__.copy
