<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse send` says when the hub kept a message that reached nobody.** The line
`delivery failed: no online recipient matched ...` came with exit code `1` although a hub
with a journal had stored the message, and the recipient got it at its next mailbox
replay. A sender that tried again sent it several times. The line now names the stored
event and says that no second copy is needed. The exit code stays `1`.
