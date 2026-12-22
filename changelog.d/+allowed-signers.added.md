<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The repository lists who may sign it.** `.github/allowed_signers` names the two
SSH keys that signed the release tags since `v0.99.51` and the commits since
2026-12-13, each with its time window, so anyone can verify a tag or a commit
without asking for a key. The release build now refuses a tag that is unsigned,
renamed or signed by a key that `main` does not list.
