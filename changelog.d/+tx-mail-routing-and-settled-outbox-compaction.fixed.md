<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->
**Send-sidecar mail routing and settled-outbox compaction.** Mail addressed to an
ephemeral `-tx` send sidecar (`<seat>-tx`, `<project>-tx`, or `<project>/<role>-tx`)
now routes to its owning mailbox in reads, directed wakes, and pending counts; send
sidecars no longer accrue standalone rows in `mailbox_pending_counts`, map to their
owning seat during presence snapshots, and have pre-existing `-tx` counter rows pruned
on open while refreshing affected owner counts without a full re-walk. `synapse compact
--settled-outbox-seconds S`, `RetentionPolicy.settled_outbox_retention_seconds`, and
`EventStore.compact_settled_outboxes` prune already-settled `operation_outbox` and
`delivery_receipt_outbox` rows older than the replay window and report both removal
counts while leaving pending outbox rows, `events`, `operations`, and `delivery_receipts`
intact.
