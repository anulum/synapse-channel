<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A hub removes the unfinished file that a killed trim left beside its relay log.** The
file held a part of the log and stayed for ever. With the first line it writes, a hub now
takes away such files of its own that nobody wrote to for a day, also those of releases
up to 0.99.81, and names each one in its log.
