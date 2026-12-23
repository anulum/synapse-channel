<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**On Windows, the hub's store, its checkpoints, its backups, the relay log, the saved
state of the A2A bridge, seat registrations and work-state packets are closed to other
accounts.** They were created with a file mode, which Windows ignores: in a
folder that other accounts may read, they could read them too. In a user's own
profile folder nothing was open. The next start of the hub closes an existing store;
an older backup or relay log in a shared folder keeps its access list, so restrict or
delete it. On Linux and macOS nothing changes.
