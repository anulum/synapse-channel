<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->
**Internals behind the row of an ended lease.** These are gone:
`synapse_channel.core.state.SynapseState.pop_due_leases`,
`synapse_channel.core.state.SynapseState.clear_lapse_holds`,
`synapse_channel.core.state.SynapseState.hold_lapse`,
`synapse_channel.core.state.SynapseState.requeue_lease` and
`synapse_channel.core.state_leases.LeaseIndex.held`. The state drops an ended lease by
itself now: read `SynapseState.unrecorded_lapses()`, and call
`SynapseState.forget_lapse()` once the release is written.
`synapse_channel.core.lease_lapse.lapse_already_journaled` takes such an entry instead
of a `TaskClaim`. `synapse_channel.cli_messaging_send._send` takes `mark` in place of
`expect_ack`: pass `synapse_channel.core.wake_marks.ACK_FIELD` for a request.
