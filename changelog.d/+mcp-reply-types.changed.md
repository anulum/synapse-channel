<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The types of a hub query are named in one module.** `Matcher` and `Sender` are gone
from three modules of the MCP bridge: `synapse_channel.mcp.snapshot_queries.Matcher`,
`synapse_channel.mcp.snapshot_queries.Sender`,
`synapse_channel.mcp.advisory_actions.Matcher`,
`synapse_channel.mcp.advisory_actions.Sender`, `synapse_channel.mcp.status.Matcher` and
`synapse_channel.mcp.status.Sender`. Import them from
`synapse_channel.mcp.reply_exchange`; they mean the same there.
