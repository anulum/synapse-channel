# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — operator-enrolled service dispatch
"""Each verb requires message permission on its fixed service endpoint.

The operator grants for prefixes and summary readers apply independently.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from synapse_channel.core.acl import MESSAGE
from synapse_channel.core.protocol import MessageType as M
from synapse_channel.core.service_rpc import RPC as RPC
from synapse_channel.core.service_rpc import ServiceRouter as ServiceRouter
from synapse_channel.core.verb_access import fixed_access
from synapse_channel.core.verb_registry import VerbSpec

if TYPE_CHECKING:
    from synapse_channel.core.hub import SynapseHub


async def handle_service(
    hub: SynapseHub, sender: str, data: dict[str, Any], websocket: object
) -> None:
    """Dispatch a signed local request after sender resolution and ACL checks."""
    await hub.services.route(sender, data["type"], data, websocket)


VERB_SPECS = tuple(
    VerbSpec(
        request_types=(request,),
        handler=handle_service,
        reply_types=(*replies, M.SERVICE_ERROR),
        mutates=False,
        replay_protected=False,
        mutation_guarded=False,
        accesses=fixed_access(MESSAGE, "endpoint", request),
        event_kinds=(),
        minimum_wire_version=1,
        commands=(),
    )
    for request, replies in (
        (M.SERVICE_REGISTER, (M.SERVICE_REGISTERED,)),
        (M.SERVICE_CALL, (M.SERVICE_FORWARD,)),
        (M.SERVICE_REPLY, (M.SERVICE_RESULT,)),
        (M.SERVICE_SUMMARY, (M.SERVICE_SUMMARY_EVENT, M.SERVICE_SUMMARY_SENT)),
    )
)
