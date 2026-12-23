<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**An MCP tool that got no answer from the hub now returns an error.** The tools that
read returned a sentence such as "the hub did not return the board" as if it were the
board, and a claim, a release, a handoff or a change of a task that stayed without an
answer looked successful to a client that checks `isError`. Both now carry
`isError: true` with the same text, and reading a resource ends with a protocol error.
The machine-readable outcome of a mutation is unchanged. Over HTTP a client gets the
same fixed error as before.
