# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — MCP chat submission with the sender's expectation
"""Submit one chat on the MCP bridge's existing hub connection."""

from __future__ import annotations

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.wake_marks import SenderExpects
from synapse_channel.execution_outcome import OutcomeState
from synapse_channel.mcp.outcome import McpMutation, McpOutcomeFailure


async def submit_chat(
    agent: SynapseAgent, target: str, message: str, expects: SenderExpects | None = None
) -> str:
    """Submit one chat on a connected socket without awaiting a receipt.

    Parameters
    ----------
    agent : SynapseAgent
        The connected client of the MCP bridge.
    target : str
        Recipient agent name, a group glob, or ``"all"``.
    message : str
        Message body.
    expects : SenderExpects | None, default=None
        What the sender needs from the receiver: a reply, or nothing. ``None``
        sends the message without a mark.

    Returns
    -------
    str
        Local socket-submission text, not admission or delivery confirmation.

    Raises
    ------
    ValueError
        When no hub connection remains; transport failures also propagate.
    """
    mutation = McpMutation()
    if agent.connection is None:
        raise McpOutcomeFailure(mutation.not_started("hub connection unavailable").outcome)
    marks = {} if expects is None else {expects.field: True}
    await mutation.sender(
        lambda: agent.send_message(MessageType.CHAT, target=target, payload=message, **marks)
    )()
    return mutation.result(f"sent to {target}", OutcomeState.STARTED, "chat_submission_returned")
