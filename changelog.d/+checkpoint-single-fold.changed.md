<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A hub reads its log once for the start checkpoint, not twice.** It verified the log
against the latest checkpoint and then folded the same events again for the new one. It
now goes on from the verified events. This also closes a gap: a log that was rewritten
between the two steps used to be anchored as sound, and is now refused at the next
start.
