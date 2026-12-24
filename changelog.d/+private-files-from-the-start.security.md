<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A new private file is closed to other accounts before anything is written into
it.** The hub's store, its checkpoints and the replay store of signed messages were
made by SQLite with the mode that the umask leaves, and closed a moment later. Another
account that opened the file in that moment, in a folder that it may enter, could go
on reading. Synapse now makes the file itself, closed, and SQLite fills it. On Windows
the same holds for backups, the relay log, reports and receipts, and for the `-wal` and
`-shm` files of a store, also when the store is refused for its key or its format. If a
file system cannot close files, such as FAT, the log names the folder once. If it can
and a new file still stays open, the command ends and writes nothing.
