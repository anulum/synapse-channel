<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse git-release` says when the hub did not list the claims.** When the hub ended the connection after the sign-in, or did not answer within two seconds, the command took the missing list for one without claims: it printed nothing and exited 0, and the claims stayed held. It now prints `The hub at … did not say which claims are held.` with the `synapse release` command, and exits 69 as for a hub that it cannot reach. The installed hook still does not fail the commit.
