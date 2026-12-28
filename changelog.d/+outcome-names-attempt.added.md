<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The journal says which attempt an outcome belongs to.** The row of an
`operation_outcome` now carries the `attempt_id` of the sender's one open attempt.
The hub takes it from its own ledger of attempts, so a sender cannot name another
one. When the sender has no open attempt, or more than one, the row says so in
`attempt` (`none_open`, `several_open`). A verification that names none of an
operation's attempts is kept as before and marked `not_named`. Rows of earlier
releases carry neither field and are read as before.
