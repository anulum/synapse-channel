<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->
`synapse git-claim --confirm-only` told the author of a planned file that the claim
had an unknown outcome as soon as the file was written, because another object lay
under the same path. The command, and `synapse_git_claim` over MCP, now say that the
claim is still theirs, name the path, and ask to repeat the claim without
`--confirm-only`, which renews it. The exit status stays `3`.
