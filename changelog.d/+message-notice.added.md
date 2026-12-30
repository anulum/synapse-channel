<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->
**A sender can say that a message expects nothing.** `synapse send --notice` marks a
report beside `--expect-ack`, which marks a request. With
`SYNAPSE_WAKE_OBSERVATIONS_DIR` set, `synapse wait` and `synapse arm` write one
owner-only row for each wake with the numbers, senders and marks of its messages,
never their text, so an operator can count the wakes that brought notices alone.
Delivery and wakes stay as they were.
