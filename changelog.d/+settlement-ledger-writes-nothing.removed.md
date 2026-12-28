<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The settlement ledger writes nothing any more.** It reads the journal and decides;
the hub alone writes, and it does so in answer to its four settlement messages. No
released command called what is gone, and no released hub wrote an admission or a
custody. Who called the module from Python sends the messages instead. Removed are:

- `synapse_channel.core.coordination_settlement.SHARED_POOL_LIMIT`
- `synapse_channel.core.coordination_settlement.RESERVED_ROWS_PER_ATTEMPT`
- `synapse_channel.core.coordination_settlement.MAX_RESERVED_ATTEMPTS`
- `synapse_channel.core.coordination_settlement.TOTAL_OPERATION_ROW_BOUND`
- `synapse_channel.core.coordination_settlement.TERMINAL_OUTCOME_STATES`
- `synapse_channel.core.coordination_settlement.CLOSING_READBACK_RESULTS`
- `synapse_channel.core.coordination_settlement.CapacitySnapshot`
- `synapse_channel.core.coordination_settlement.ObservationRecord.bucket`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.capacity_snapshot`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.declare_operation`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.open_attempt`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_outcome`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_seal`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_stop_readback`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_observation`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_admission`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_custody`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.withdraw_custody`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_policy_invalidation`
- `synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.record_capacity_refusal`

`synapse_channel.core.coordination_settlement.VERDICT_REFUSED` moved to `synapse_channel.core.settlement_requests`.
