<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->
**A lease that runs out is written into the journal.** The hub was meant to write a
release with the cause `lease_lapsed` before it forgets such a claim, but it compared
the end of the lease with its monotonic clock, so on a real host no lease was ever
due and the claim left without a row. The hub asks the clock by which the leases end
now. A claim still ends at once for everybody; its row follows with the next frame that
the hub reads, and always before the next claim of the same task. A replay no longer
lets such a row end a later claim. The search for an earlier row of the same lease
reads the newest releases instead of all of them. A lease that ran out while no hub
was running, or in a journal written before, has no row: it has ended when its
`lease_expires_at` has passed.
