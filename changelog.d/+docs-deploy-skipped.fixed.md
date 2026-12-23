<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The documentation site is published after every push to `main` again.** Since
2026-12-14 the workflow built the site and then skipped its publication, because the
jobs that archive a release are skipped on a push. Only an archived release still
updated the site. The publishing job now asks for the result of the build alone.
