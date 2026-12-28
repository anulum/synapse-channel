<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The container image is checked for serious vulnerabilities that have no repair yet.** Until now
the scan reported only those that an update clears. The `docker` job now lists every high or critical
one that nobody has assessed, also in the SQLite and OpenSSL that the wheels `sqlcipher3` and
`cryptography` carry, and a critical one fails it. The image's OpenVEX document, which every release
ships, now also covers the 24 that Debian leaves open today. For each it says why SYNAPSE CHANNEL
does not use the faulty code, and for five faults of SQLite it names the one way that remains: a
crafted database file that an operator puts in place. A tool looks into each built image and fails
the job when it holds what a statement calls absent.
