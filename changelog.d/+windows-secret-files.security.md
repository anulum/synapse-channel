<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**On Windows, new key files are closed to other accounts.** `synapse aef pq-key new`
and the hub's row-authentication key relied on a file mode, which Windows ignores. In
a folder that other accounts may read, they could read the key too, and Synapse then
refused to load the file that it had made itself. In a user's own profile folder the
keys were closed already. Both are now created with an access list of their own. If
you made such a key in a shared folder on Windows, make a new one. On Linux and macOS
nothing was open; a private key is now refused on a file system without permissions,
such as FAT.

Tokens written with `--secret-out`, identity keys, receipt-signing keys, sealing key
rings and at-rest key files were closed right after they were written. For that moment
another account could open them in a shared folder. They are now closed before the
first byte is written.
