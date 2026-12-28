<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**An approver can read exactly what the approval names.** `synapse operation intent`
writes the canonical text of a declared intent to a file and checks its digest
first. It names every character that a terminal does not show, and a hub no longer
accepts an intent that holds one. The new grant `operation-read` lets an approver, a judge or a custodian read an
operation, its intent and its settlement without the right to write anything. The
answer to `operation_state` now also names the latest approval note about the intent,
its author and reason, and the approval that each attempt consumed.
`synapse operation state --json` prints them together with the digest of the intent.
