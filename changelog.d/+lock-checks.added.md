<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**Check long-held locks without writing a grant on every tick.**
Operators can opt in with `synapse hub --enable-lock-checks`. A current
`synapse lock` client still checks ownership within five seconds under
normal scheduling. For leases longer than 60 seconds it renews at one third
of the term. A check leaves the expiry and stop deadline unchanged. A lost
lease or an uncertain reply stops the child. Older clients keep renewing
as before.
