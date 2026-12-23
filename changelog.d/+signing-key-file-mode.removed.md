<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse_channel.core.identity_keys.SIGNING_KEY_FILE_MODE` is gone.** It was the
file mode of a new signing key. A mode alone does not protect a key on Windows, so
the key is now written by a function that closes the file on every system. A caller
that used the constant can write `0o600` itself; `write_signing_key` works as before.
