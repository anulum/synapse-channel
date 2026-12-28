<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**No program in the container image can raise its rights.** Debian ships `mount`, `su`,
`passwd` and others with the set-user-ID or set-group-ID bit. The hub runs as an
unprivileged user and starts none of them, so the build takes the bits away.
