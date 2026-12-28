<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**An admission and a custody have a second form.** An admission also names the digests
of the evidence bundle and of the statement that it rests on, the digest of the
judged intent and, for a refusal, a reason. A custody also names the custody record,
its manifest and the request. An admission of the first form counts for nothing.

For callers from Python: `synapse_channel.core.coordination_settlement.compute_admission_digest` takes the row
itself in place of single values. `synapse_channel.core.coordination_settlement.AdmissionRecord.__init__` and
`synapse_channel.core.coordination_settlement.CustodyRecord.__init__` require the new members,
`synapse_channel.core.coordination_settlement.ObservationRecord.__init__` has lost `bucket`, and
`synapse_channel.core.coordination_settlement.CoordinationSettlementLedger.__init__`
takes no limits.
`synapse_channel.core.coordination_settlement.ADMISSION_VERDICTS` stands in
`synapse_channel.core.settlement_requests` now.
