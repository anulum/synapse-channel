<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse backup create` now copies the anti-rollback checkpoint with the log.**
Before, the backup held the log only, and a checkpoint copied by hand after the
log made the hub refuse the restored pair as cut short. The command copies the
checkpoint first and the log second, names the copy so that a hub finds it, and
covers both in the manifest (`synapse-backup-manifest.v2`). `--checkpoint-db`
names a checkpoint store kept elsewhere.
