<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The `mcp` extra installs MCP SDK 2.4.1, and the `sqlcipher` extra sqlcipher3
0.7.0.** The outbound client accepts exactly this SDK, whose handling of the server's
environment was read again. SDK 2.4.1 would replace undecodable bytes in a server's
reply; the outbound client asks for strict decoding, so such a call fails and no altered
text is handed on. sqlcipher3 0.7.0 brings SQLCipher 4.22.0. Encrypted stores of the
former version open unchanged, and the former version opens stores written by the new one.
