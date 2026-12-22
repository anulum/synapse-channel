<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse operation` no longer says that an unanswered request failed.** `attempt`,
`level`, `stop` and `seal` printed "failed" when the hub gave no answer, although it may have
recorded the request. They now print "unconfirmed". The exit code stays 2, and the printed
request key still repeats an attempt, a level or a stop without a second effect.
