<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse send` waits ten seconds for its receipt by default instead of two.** The
hub needs up to six seconds to find out that a recipient does not read, so the
former default ended before the answer and reported `delivery unknown`. A
delivered message returns as fast as before, and the end of the connection ends
the wait at once. `--receipt-timeout` sets another limit. The alerts about
allowances use the same limit. A program that calls
`synapse_channel.cli_messaging_send._send` without `receipt_timeout` waits ten
seconds as well.
