<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A slow hub no longer ends healthy agents.** `synapse seat-hold` ends its agent when another
live connection holds the seat's name. It counted 30 seconds from the loss of its own
connection, so after a hub had been slow or away for that long, one refusal was enough,
even when the holder's own old connection caused it. Now only refusals count: at least four
in a row, for longer than 30 seconds, with no failed attempt in between. A running holder
keeps the program it was started with, so start such a session again after the upgrade.
