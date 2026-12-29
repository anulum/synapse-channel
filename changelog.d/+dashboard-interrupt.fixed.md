<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse dashboard` ends on every interrupt.** One that arrived just before the
command began to wait was noticed only when that wait was over, up to an hour later, so
the dashboard kept running although it was told to stop. The command now looks once a
second. An interrupt while it starts or still prints its addresses also ends it with
status 0 instead of a traceback.
