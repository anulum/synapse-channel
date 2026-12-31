<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->
**Delivery-receipt outbox retirement and TTL compaction.** Waiting rows in
`delivery_receipt_outbox` no longer accumulate without bound: terminal verdicts
retire superseded waiting `immediate` notices, notices for `-tx` send sidecars
fall back to their owning seat when connected, one-shot `send-<pid>` notices
are attempted while the sender is connected and retired once delivery finds the
socket gone, and mailbox handover retires waiting notices created up to the
handover for the closed seat and its `-tx` sidecar while keeping `events`,
`delivery_receipts`, and later notices intact. On reconnect, a seat receives
waiting notices for its own name of any age (up to 100 oldest first per
connection, as before) plus waiting notices for its `-tx` send-only name
younger than seven days (capped at 100 oldest first), without waking `arm` or
`wait`. Offline compaction adds
`synapse compact --undelivered-receipt-ttl-seconds S`,
`RetentionPolicy.undelivered_receipt_ttl_seconds`, and
`EventStore.retire_stale_receipt_outbox` to retire stale waiting notices as
`sender_inactive_ttl`, allows `synapse compact` and `compact()` to run without
`--floor-seq` or `--all` when only outbox options are given, and prunes both
delivered and retired receipt outbox rows past the settled-outbox retention
window in `compact_settled_outboxes`.
