<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The hub no longer writes a log line for every heartbeat and receipt.** With many
waiting seats these lines were more than half of the log and filled the disk of the
host. They are written with `--log-level DEBUG` now. Messages, claims, refusals and the
heartbeat that registers a name are logged as before.
