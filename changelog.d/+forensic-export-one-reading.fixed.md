<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse bundle export` works on a long log.** It hashed the whole log again for
every event that it exported, and it kept every event in memory. It now reads the
log once, hashes each event one time and keeps the text of disclosed events
alone. The bundle is the same as before. `synapse merkle prove` and the receipt
of a release share the new tree and keep no event texts either.
