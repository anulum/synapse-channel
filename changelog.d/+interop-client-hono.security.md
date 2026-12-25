<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The lock of the TypeScript interop client carries hono 4.13.28 and
`@hono/node-server` 2.2.0.** An advisory of 2026-12-22 (GHSA-fchq-xxfc-3c5m) covers
every 4.x version of hono before 4.13.26: its AWS Lambda adapter took the `Host`
header into the request path unchecked. Three more of the same day cover 4.13.27,
among them a response body that a `HEAD` request leaves running
(GHSA-mw99-gmf7-9h45). Ten advisories cover the Node server before 2.1.13.
`express-rate-limit` moves to 8.7.6 and `qs` to 6.17.2 for the same reason. The MCP
SDK brings these packages into this client, which only the interop checks in CI run.
The package itself never contained them.
