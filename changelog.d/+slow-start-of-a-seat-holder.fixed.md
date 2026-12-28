<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A restored seat gets a minute to start on a busy machine.** `synapse worker-session --restore`
waits for the process that holds the seat's name. It allowed 15 seconds for the start of that
process. On a host with many waiting programs the start took longer, and the restore ended a
session in which nothing was wrong. It allows 60 seconds now, so the final word is awaited for 80
seconds in all.
