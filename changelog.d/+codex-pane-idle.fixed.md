<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**An idle `codex` pane is woken again.** `synapse agent-tmux` searched the whole screen
for words such as "Permission" and for numbered lines, so a start notice or an answer
with a list kept an idle pane blocked. It now reads only the input row, what touches it
and the footer, and it still waits while a turn runs or a question is open.

**A wake no longer sends a draft in a `codex` pane.** An earlier wake that was still on
the screen counted as the text of the input row, so Enter could have sent what the owner
was typing. The input row must now hold exactly the wake text, and a pane with a draft in
it is not woken.
