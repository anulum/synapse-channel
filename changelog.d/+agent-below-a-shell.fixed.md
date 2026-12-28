<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`agent-tmux status` recognises an agent that runs below a shell.** A shell that waits for its program keeps the pane under its own name: fish always does, and so does a script without `exec`. The agent then counted as inactive and got no wake. The command now also looks for the agent's program in the foreground of the pane's terminal. An agent in the background, another program and a process that the pane did not start still count as inactive.
