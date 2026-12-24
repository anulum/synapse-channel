<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The start of a hub needs little memory, however long its log is.** The start held every
message, receipt and stored answer of the log at once and then kept only the newest of them. A
hub with a log of 1.4 GB needed 2.2 GB for that. It now holds what it keeps, about 60 MB. An answer that is older
than the kept ones is read from the log when a repeated request asks for it, as before.
