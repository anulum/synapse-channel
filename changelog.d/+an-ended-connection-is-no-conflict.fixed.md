<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A client that comes back is not refused because of its own ended connection.** On a busy hub
an ended connection kept its name until its last frames were handled, and a client that was
back earlier met a name conflict. Its claim now waits for that, for about three seconds at
most. A client that gives up while it waits gets neither the name nor a lease on it. Frames
keep their order and none is lost, a lease still protects the name, and a live holder is
refused to others at once as before.
