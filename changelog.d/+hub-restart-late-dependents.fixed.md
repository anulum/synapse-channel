<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse service hub-restart` no longer calls a dependent unchanged too
early.** The command compared the dependents as soon as the hub answered. A
listener that had not noticed the restart yet still ran, so the report could say
that all was well shortly before the listener stopped. The command now watches
every dependent until it runs as a new process, at most for `--settle-timeout`.
