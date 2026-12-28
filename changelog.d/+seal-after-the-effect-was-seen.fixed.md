<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**An attempt can be sealed after its effect was already seen.** When a worker stopped
without a report and another identity then verified the effect, the operation was closed,
but its attempt had no end. `synapse operation seal` answered `attempt_ended`, while the
settlement answered `attempt_not_ended`, and only the lost worker could solve it. The hub
now refuses a seal only when a row of the journal already ended the attempt, and
`operation_state` says of every attempt whether it has `ended`.
