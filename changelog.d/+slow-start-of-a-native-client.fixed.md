<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A native client may take a minute to start.** `synapse agent-tmux start` waits for the
first screen of a new OpenCode client before it publishes the session, and refused the start
after 15 seconds. On a machine with a busy disk the client alone needed 17.7 seconds, and
nothing was wrong with it. The limit is now one minute. The query of the client's version, of
the process table and of its editor have more time as well, and a query that runs out of time
is a refusal with a reason instead of a traceback. One command to tmux had two seconds during the
start; it has ten now, as everywhere else. Each limit still ends a client that hangs. As one wake can now
take several minutes on such a machine, systemd restarts the waker of a terminal agent only
after ten minutes without a report instead of 90 seconds. A waker below a unit of an earlier
version asks for the longer time itself.
