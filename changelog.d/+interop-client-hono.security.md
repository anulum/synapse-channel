<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The lock of the TypeScript interop client carries hono 4.13.27.** An advisory of
2026-12-22 (GHSA-fchq-xxfc-3c5m) covers every 4.x version before 4.13.26: its AWS
Lambda adapter took the `Host` header into the request path unchecked. The MCP SDK
brings hono into this client, which only the interop checks in CI run and which has no
such adapter in use. The package itself never contained it.
