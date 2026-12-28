<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A request that waits for the disk is no longer carried out after its connection has lost the name.** State changes run one after the other, and each waits for its journal write. The hub checked the name before a request joined this queue, but not when its turn came. If two writes were slow and another connection took over the name in that time, or an operator revoked it, a claim or a release that was still waiting took effect. The hub now checks the name again at the moment of the change. A mailbox handover, which forwards many messages one after the other, checks it before each of them; it stops when the name is lost and records what it had forwarded until then.
