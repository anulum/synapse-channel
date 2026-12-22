<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**Reads of chosen event kinds skip the rest of the log.** The event log has a new index
over kind, sequence and time. In a log of 200,000 events a read of a kind that 1 % of them
have now takes a quarter of the time. A read of nearly the whole log needs up to a quarter
more processor time in SQLite. The first open for writing after the upgrade builds the
index and reads the log once; the file grows by about 2 %.
