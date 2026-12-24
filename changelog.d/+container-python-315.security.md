<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The container image runs on Python 3.15.3 instead of 3.13.18.** Python 3.13 gets no
regular releases any more, so its image kept two flaws that 3.15.3 repairs: a host name
with a null byte in `socket.getaddrinfo` (CVE-2026-116566) and a wrong `Content-Length`
that `http.client` accepted (CVE-2026-103995). One is still open in every release of
Python: a response with several `Content-Length` headers (CVE-2026-147483). The image
takes Debian's fixes up to 22 December.
