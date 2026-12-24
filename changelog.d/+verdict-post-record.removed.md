<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse_channel.cli_verdicts.post_record` is gone.** It posted a note and took any
matching note of the hub as its answer. `synapse_channel.cli_ledger_note.post_ledger_note`
replaces it for every command that writes to the ledger: it takes the answer about the
note of its own seat alone and bounds the wait with `answer_timeout`.
