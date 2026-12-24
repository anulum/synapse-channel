<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse_channel.core.verdict_hub.recorded_notes` is gone.** It read the whole log at each
call. Use `DecisionNotes(journal).recorded()` from `synapse_channel.core.decision_notes`.
`synapse_channel.core.operation_attempt_facts.current_approval` takes the same object as its
first argument instead of the event store, under the name `notes`.
