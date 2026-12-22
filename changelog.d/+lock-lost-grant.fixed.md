<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse lock` no longer refuses a lease it was granted itself.** When the hub's
grant arrived too late or was lost, the retry sent a new request, was refused with
"already claimed by" its own name, and left the lease held until it expired. The
retry now repeats the same request, so the hub returns its original verdict, and a
renewal confirms the recovered lease before the command starts. A claim that never
gets a verdict now returns `3` instead of `1` and prints the command that frees the
lease the hub may hold.
