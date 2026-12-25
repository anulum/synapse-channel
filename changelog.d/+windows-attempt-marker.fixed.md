<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**On Windows, an attempt can now be sealed.** Git keeps the marker of an attempt
under the digest of its bytes. On Windows the line breaks of the marker changed on
their way to Git, so `synapse operation stop --seal`, `synapse operation seal` and
`synapse effect-suite run` ended with "git stored the applied marker as …, expected
…". Git now reads exactly the same bytes on every platform. The fault came with the
markers in 0.99.52.
