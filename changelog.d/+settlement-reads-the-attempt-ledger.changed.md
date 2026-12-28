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

Its writers no longer assume an authenticated caller. `authenticated` has lost its
default in
`synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_outcome`,
`synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_seal`,
`synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_stop_readback`,
`synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_observation`,
`synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_admission`,
`synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_custody`,
`synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.withdraw_custody`
and
`synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_policy_invalidation`.
`synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.open_attempt`
also takes the `approval_seq` that the attempt consumes. No released command calls
these methods.
