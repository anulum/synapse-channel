<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse wait`, `synapse arm` and `synapse listen` wait up to 60 seconds for the hub's welcome.** They gave up after 5 seconds. A hub that stood still for a moment, for example because its disk did not answer, therefore ended the start of a waiter, and nothing woke that seat until somebody started it again. The limit now also holds while the connection is being opened; the websockets library gave that up after 10 seconds by itself. An absent hub is still reported at once: before, `wait` and `listen` sat out their whole time limit first. An opening that nothing answered has its own message. `--ready-timeout` still sets another limit for `wait` and `listen`. `SynapseAgent.connect` has a new option `open_timeout`, 60 seconds by default, for programs that connect by themselves. The functions behind the commands, `synapse_channel.cli_messaging_wait._wait` and `synapse_channel.cli_messaging_listen._listen`, have the same new default for `ready_timeout`.
