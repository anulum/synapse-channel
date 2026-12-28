<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A client that is killed while it registers no longer locks its own name.** The hub granted the ownership lease and sent its token afterwards. When the process died in between, nobody had the token, and every later start under that name was refused with close code 4016 until the lease ran out, an hour by default. The hub now asks twice whether the client is still there after the token. If the connection breaks off before both answers, the lease ends with it. A client that shows the token, or closes its connection itself, keeps the lease as before.
