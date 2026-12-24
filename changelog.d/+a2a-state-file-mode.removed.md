<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse_channel.a2a_store.STATE_FILE_MODE` is gone.** It was the file mode of the
saved state of the A2A bridge, which protects nothing on Windows. The bridge closes
that file on every system. A caller that used the constant can write `0o600` itself.
