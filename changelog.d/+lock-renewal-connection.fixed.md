<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse lock` survives a refused renewal connection.** On an overloaded host the hub
may not accept the short connection that renews the lease. The owned command was then
stopped at once, although its lease was still valid and nothing had been sent. The
connection is now tried again until the last confirmed lease ends, and the stop line
counts the refused connections. A renewal that was sent and has no clear answer still
stops the command.
