<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The dashboard no longer calls a write lost that the hub may have recorded.** When the
hub answered an operator write later than `--response-timeout`, 2 seconds by default, the
dashboard returned `503` and the cockpit said "Not recorded", although the write could be in
the log. A write now waits at least 10 seconds. Without an answer by then, or when the
connection closes during the write, the dashboard returns `504` with the status
`unconfirmed`. The cockpit then tells the operator to check before they repeat the write, and
it does the same when the dashboard's own answer is lost or cannot be read. `503` with the
status `unreachable` now means that nothing was sent.
