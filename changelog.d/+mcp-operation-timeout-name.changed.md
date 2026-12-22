<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The default limit of an MCP operation over HTTP has a name.** The parameter
`operation_timeout` of `synapse_channel.mcp.http_application.build_http_mcp_app` and of
`synapse_channel.mcp.http_server.HttpMcpServer.__init__` now takes its default from
`DEFAULT_OPERATION_TIMEOUT`. The value stays 15 seconds, so a caller changes nothing.
