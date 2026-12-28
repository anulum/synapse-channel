<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse git-release` names each claim whose release the hub refused, with the hub's reason, and exits 1.** Until now it printed `release requested` and exited 0, and the claim stayed held. A claim that somebody else has released or taken in the meantime is not reported. The installed hook still does not fail the commit.
