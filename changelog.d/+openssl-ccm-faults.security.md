<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->
**Two new faults of OpenSSL are assessed for the container image.** CVE-2026-72896 and
CVE-2026-107495 concern ciphers in CCM mode. OpenSSL rates both as low and announces
its repair for 26 January 2027; a scanner may call the first one high. Nothing in the
image uses that mode outside TLS, which the faults do not reach. The image's OpenVEX
document says so, and tests keep the statement true.
