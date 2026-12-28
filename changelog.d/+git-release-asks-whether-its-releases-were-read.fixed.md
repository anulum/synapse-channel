<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse git-release` prints `release requested` only when the hub has read the releases.** When the hub ended the connection just before or after they were sent, the command printed the line and exited 0 although the claims stayed held. It now asks the hub one more question behind the releases. Without an answer it says that the claims may stay held and exits 69. The answer does not say that the hub granted each release.
