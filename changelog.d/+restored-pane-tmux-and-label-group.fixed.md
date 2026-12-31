<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->
**Restored tmux panes keep their own `TMUX` and `TMUX_PANE`, and `synapse label` keeps a
stored group across same-project updates when no profile file exists.** `synapse
worker-session --restore` starts the pane behind `env -i` so server-level redirects cannot
leak in, which also dropped the new pane's own `TMUX` and `TMUX_PANE`; the launch command
now passes the newly created pane's `TMUX` and `TMUX_PANE` across `env -i` without copying
the restorer's outer tmux environment, so `synapse label` works inside restored panes
without `--session` and `seat-hold` records the pane identifier. In `synapse label`,
re-declaring `--identity` for the same project when no profile file exists now keeps the
group and abbreviation already stored on the session, while an existing profile file that
omits the project or a switch to a different unlisted project clears them.
