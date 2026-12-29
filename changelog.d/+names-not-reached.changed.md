<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A message to several names says which of them it did not reach.** The hub called such
a message delivered as soon as one recipient had it, and neither the receipt nor
`synapse send` mentioned the others. The receipt now lists them as `unreached_targets`,
the command prints `not reached:` with their names, and it exits `4` instead of `0`. The
message stays in their mailboxes, so it must not be sent again. A message that reaches
every name still exits `0`, and one that reaches nobody `1`.
