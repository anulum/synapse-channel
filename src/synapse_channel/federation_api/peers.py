# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Federation peers, transport and observed journals
"""Federation peers, transport and observed journals."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ._public import resolve_export

if TYPE_CHECKING:
    from synapse_channel.federation_api._peers import (
        PING_INTERVAL,
        PUBLIC_VIEW_VERSION,
        PUBLIC_VIEW_VERSIONS,
        STORE_VERSION,
        ClockSkew,
        EventFetcher,
        FederationBundle,
        MultiHubAuthorisation,
        MultiHubAuthoriser,
        ObservedBoardConflict,
        ObservedBoardProvenance,
        ObservedState,
        authorise_multihub_peer,
        fold_observed_state,
        load_store,
        merge_event_logs,
        network_fetcher,
        peer_from_dict,
        public_event_view,
        save_store,
        tag_events,
    )

__all__ = [
    "ClockSkew",
    "EventFetcher",
    "FederationBundle",
    "MultiHubAuthorisation",
    "MultiHubAuthoriser",
    "ObservedBoardConflict",
    "ObservedBoardProvenance",
    "ObservedState",
    "PING_INTERVAL",
    "PUBLIC_VIEW_VERSION",
    "PUBLIC_VIEW_VERSIONS",
    "STORE_VERSION",
    "authorise_multihub_peer",
    "fold_observed_state",
    "load_store",
    "merge_event_logs",
    "network_fetcher",
    "peer_from_dict",
    "public_event_view",
    "save_store",
    "tag_events",
]

__getattr__ = partial(resolve_export, __name__, dict.fromkeys(__all__, "._peers"))
__dir__ = __all__.copy
