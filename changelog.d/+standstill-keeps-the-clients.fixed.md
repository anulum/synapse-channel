<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A hub that stood still no longer closes the clients that answered it.** The hub pings each connection and closes one that does not answer within 15 seconds. This time also ran while the hub itself stood still, for example because its disk did not answer. When the hub went on, it closed healthy clients with `1011` (`keepalive ping timeout`) before it had read their answers. The hub now looks for an answer fifteen times before it closes a connection, and a standstill of any length counts as one time. A client that is really silent is closed after the same time as before.
