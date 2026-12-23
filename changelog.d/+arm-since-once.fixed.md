<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse arm --mailbox --since SEQ` no longer replays the same messages for ever.** The
start sequence was used again after every wake, so a waiter whose mailbox held a message
newer than SEQ woke, printed it, connected again and got it once more, about twice a
second. The start now holds for the first connection; every later one resumes from the
cursor file. A waiter that was started with `--since` should be started again after the
upgrade.
