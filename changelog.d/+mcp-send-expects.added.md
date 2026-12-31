<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->
**The message tool of the MCP server says what its sender expects.** `synapse_send`
takes `expects`: `reply` marks a request as `synapse send --expect-ack` does, and
`nothing` a report as `--notice` does. Without it a message carries no mark, as
before.
