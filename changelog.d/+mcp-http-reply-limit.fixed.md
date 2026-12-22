<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse mcp --request-timeout` now holds over HTTP.** The HTTP bridge gave up on
the hub's answer after five seconds, whatever limit it was given, and without the
option it used five seconds instead of the documented 15. A hub on a slow disk was
then reported as refusing. The limit of an operation now also bounds the wait for the
hub; without the option it is 15 seconds over HTTP and five on stdio.
