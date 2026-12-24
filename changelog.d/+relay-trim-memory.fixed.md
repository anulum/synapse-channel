<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A hub no longer grows by the size of its relay log.** Each trim read the whole log into the
memory of a worker thread, which kept most of it. After two days with a log of 65 MB a hub held
about 850 MB in this way. A trim now copies the kept lines block by block.
