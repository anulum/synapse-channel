<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A connection that loses its name during its first frame is told why.** The hub gives a connection its name before it has finished the first frame. When a takeover, a new or revoked key, a reclaim of the pin or the first key of the seat took the name in that moment, the connection could end with `4010` *registration required* or *auth required* instead. A waiting client took the first for a takeover and ended with exit code 4, *superseded by a newer waiter*, and the second for a wrong token. It now always gets the code and the reason of what took the name. The name was gone and the connection ended in both cases.
