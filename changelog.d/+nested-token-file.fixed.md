<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**Every command that takes `--token` now takes `--token-file`.** Nested commands such
as `synapse operation declare`, `synapse approval decide` and `synapse verdict record`
refused the option, so their token had to stand in the environment or on the command
line, where everybody who lists the processes can read it.
