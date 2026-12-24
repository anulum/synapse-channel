<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`SynapseHub.broadcast_chat` replaces `broadcast_directed`.** The new method takes the
recipients, whose writes the receipt reports, apart from the observers of a private
message; without observers the chat goes to every client. A program that embeds the
hub and called `synapse_channel.core.hub.SynapseHub.broadcast_directed` passes the
former `names` as `recipients` and `observers=()`. The contracts of the handlers
changed in the same way:
`synapse_channel.core.handlers.messaging_contexts.MessagingContext.broadcast_directed`,
`synapse_channel.core.handlers.messaging_contexts.MailboxHandoverContext.broadcast_directed`
and
`synapse_channel.core.handlers.messaging_contexts.MessageForwardContext.broadcast_directed`.
