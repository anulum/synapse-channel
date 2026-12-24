<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse approval decide` says when the hub refuses the decision.** `approval decide`,
`approval request` and `accounting record` sent their note and returned 0 without a word, also
when the hub refused it, so an approval that the verdict gate had stopped looked granted. They
now wait for the answer as the `verdict` commands do, print `recorded` or the hub's reason, and
return 1 for a refusal and for a missing answer. `--answer-timeout` bounds the wait. A missing
answer is not a refusal: the message names the command that shows whether the hub recorded the
note, so nobody posts it twice. The `verdict` commands no longer take the same words of another
seat, or on another task, for their own answer.
