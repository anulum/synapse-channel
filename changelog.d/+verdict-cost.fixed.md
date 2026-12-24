<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A verdict or an approval no longer stops the hub while it reads its log.** Before it took
one verdict, correction, approval or operation attempt, the hub read every progress note of
its log again and served nobody in the meantime. One verdict held a hub with 796,000 events
for 41 seconds. The hub now reads these notes once at its start and then only the events that
came since. Python callers get them from `synapse_channel.core.decision_notes.DecisionNotes`.
