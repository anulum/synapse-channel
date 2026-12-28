<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**Half of a UTF-16 pair in a frame no longer ends the connection.** Such a character in
an `idem_key`, a chat target, a `client_msg_id`, the text of a progress note, a
connect token, an `owner_lease` or the name, worktree or path of a refused claim closed
the connection with code 1011 and left a traceback in the log of the hub. The key and
the target are refused with a reason, the identity is left out, and the note is kept as
it was written. A token and a lease are compared as they are, and a refused claim is
answered and recorded. A list or an object as the `kind` of a message forwarded
between hubs did the same and is refused as an unknown kind.
