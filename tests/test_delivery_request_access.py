# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a delivery request is authorised on its target, never on a channel
"""A delivery request's access names every target part, and a channel grant never carries it."""

from __future__ import annotations

from synapse_channel.core.acl import MESSAGE, WOULD_DENY, AclPolicy, AclRule, Target
from synapse_channel.core.acl_enforcement import authorise_frame
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.verb_access import HUB_AGENT, delivery_request_access


def test_the_access_names_the_target_and_ignores_a_channel() -> None:
    """The local seat, and a seat on a peer hub, are what the access names."""
    local = {"channel": "partner-room", "target": "prod/victim"}
    remote = {"channel": "partner-room", "target": "prod/victim@hub-b"}
    assert delivery_request_access(local) == [(MESSAGE, Target("agent", "prod/victim"))]
    assert delivery_request_access(remote) == [(MESSAGE, Target(HUB_AGENT, "prod/victim@hub-b"))]


def test_a_channel_grant_does_not_authorise_a_delivery_request() -> None:
    """An enforcing policy that grants only the channel denies the delivery to the target."""
    policy = AclPolicy([AclRule(MESSAGE, "channel", "partner-room", "P", "a shared room")])
    for target in ("prod/victim", "prod/victim@hub-b"):
        frame = {"type": "delivery_request", "channel": "partner-room", "target": target}
        decision = authorise_frame(
            sender="P/author", msg_type=MessageType.DELIVERY_REQUEST, data=frame, policy=policy
        )
        assert decision is not None
        assert (decision.decision, decision.permission, decision.target.value) == (
            WOULD_DENY,
            MESSAGE,
            target,
        )
