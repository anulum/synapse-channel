<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The settlement ledger no longer keeps an account of its own of the attempts.** It
reads operations, attempts, their actors and their ends from the hub's attempt
ledger, so both always give an attempt the same state. An attempt can be admitted
only when the row that ended it names it; an end that an earlier release left
unnamed is refused with `attempt_end_unnamed`.
