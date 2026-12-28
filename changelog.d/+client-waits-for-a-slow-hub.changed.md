<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A client waits up to 60 seconds for the reply to its keepalive ping.** `synapse_channel.client.agent.SynapseAgent.__init__` had a default of 20 seconds for `ping_timeout`. A hub whose disk did not answer for longer than that lost all clients that had a ping on its way, although it went on afterwards. A hub that has ended is still noticed at once, since its machine closes the connection; only a peer that vanishes from the network without a word is now noticed after 60 to 80 seconds instead of 20 to 40. Pass `ping_timeout=20.0` for the former behaviour.
