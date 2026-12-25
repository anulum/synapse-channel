<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The unit of the hub takes its memory limit from the host.** It says `MemoryMax=50%`
instead of 4 GiB, and sets no processor quota. The former size came from the
measurement of one machine. A growing event store could reach it, and the hub
would then have been stopped at every start on a host with memory to spare.
`synapse init --install-user-services` writes the new text; a drop-in with a
limit of your own stays in force.
