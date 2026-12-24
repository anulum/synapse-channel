<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**One client that stopped reading no longer holds all the others.** The hub wrote
every message to every client and went on only after the slowest write. A
suspended terminal therefore delayed each message, and each new connection, by up
to six seconds, until the hub closed it. Commands reported `delivery unknown` or
`Could not reach hub` meanwhile. The hub now waits for the recipient of a message as
before, and for everybody else half a second. The other writes go on by themselves,
in order and with the same deadline.
