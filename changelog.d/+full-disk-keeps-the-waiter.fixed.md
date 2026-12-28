<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A full disk no longer ends the waiter of a tmux session.** `synapse agent-tmux
wait` and `synapse seat-hold --wake-session` record each queued wake in a small
file, usually in the memory file system `/run/user/<uid>`. When that file could
not be written, the waiter ended for good, and later messages no longer woke the
agent. Now the waiter keeps the record in memory while there is no space, the
quota is used up or the device reports an error, still delivers the wake, and
writes the file once storage takes it. The log says once when this begins and
once when it is over. No half-written file is left behind by a failed write.
`agent-tmux start` and `agent-tmux wake` report the same fault in plain lines
instead of a traceback, and `wake` exits 1 when a queued wake could not be
recorded. A refusal that does not pass by itself, such as a missing permission,
ends the command with one line and exit code 2.
