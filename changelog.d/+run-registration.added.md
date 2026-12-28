<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A task can carry the registration of a governed run.** `synapse task declare` takes
`--plan-item` and `--intake-doc`, and `SynapseAgent.post_task` takes `plan_item` and
`intake_doc`. The hub keeps the digest of the document. One that calls itself
`synapse.run-registration.v1` must be complete, must name this task and item, and may
hold no field that the contract does not know.
