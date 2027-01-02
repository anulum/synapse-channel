<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — delivery, retry, clock and durability of every request type
-->

# Delivery matrix

This page answers, for every request type a client can send to a hub, five
questions: how often it takes effect, what makes a retry safe, which clock it
depends on, where the rule is enforced, and what survives a crash. The
normative rules live in [the coordination spec](coordination-spec.md); this
page puts them side by side. `tests/test_delivery_matrix.py` fails when a
request type is missing here, listed twice, or classified differently from
the hub's verb registry.

## Legend

**Delivery.**

- **at-least-once**: a retry can take effect again unless the retry key below
  suppresses it.
- **apply-once with `idem_key`**: with an `idem_key`, the committed effect and
  its response are bound together, and a retry returns the first response
  (INV-DG-2, INV-CR-1). Without one, the request is at-least-once.
- **read**: changes nothing.

**Durable record with `--db`.** What the hub has committed before it answers:

- **FULL**: committed at SQLite `synchronous=FULL`. It survives a process kill
  and an operating-system crash.
- **NORMAL**: committed at `synchronous=NORMAL` in WAL mode. It survives a
  process kill such as `kill -9`; an operating-system crash or power loss can
  drop the last writes (INV-JA-4).
- **memory**: kept only in the running hub and lost when it stops.

Without `--db`, everything except a family's own store is memory. Every keyed
apply-once request commits at FULL whatever its unkeyed record would use.

**Enforced at.** The hub enforces every rule here when it grants or refuses a
request. A claim is coordination at grant time, not a filesystem lock; only
provider hooks and the staged Git gate stop an edit itself.

## Matrix

| Request types | Delivery | Retry key | Clock | Durable record with `--db` |
| --- | --- | --- | --- | --- |
| `chat` | at-least-once | `client_msg_id`: a same-content retry that already reached a recipient is answered `duplicate: true`, in memory for at most 24 h and 4096 pairs (INV-DG-1) | hub stamps `timestamp` (INV-CK-1) | NORMAL; a directed chat nobody received is dead-lettered and replayed to the recipient's mailbox (INV-DG-3); delivery receipts and dead-letter escalations are FULL |
| `ack` | at-least-once | the journal `seq`: an unknown or settled `seq` changes nothing | none | NORMAL mailbox watermark; the deferred receipt it settles is FULL |
| `mailbox_handover` | at-least-once | `(from, through_seq)`: a repeat of an applied handover or close is answered `already_applied`; each forwarded chat cites the original `seq` in `handover_of`, so the successor can drop a repeat after a crash | none | FULL `mailbox_handover` record before the old watermark advances; forwards are ordinary chats |
| `operation_attempt` | at-least-once | `idem_key`, required, applied once by the handler itself rather than by the hub's generic replay, so that a repeat can carry the attempt's present state: a repeat returns the stored answer unchanged with that state beside it; the same key with a changed request is `idempotency_conflict` | hub wall clock, read once per request, for the claim's lease and the intent's deadline | FULL `operation_attempt_answered` row and the stored answer in one transaction before the answer, refusals included |
| `operation_stop`, `operation_resume` | at-least-once | `idem_key`, required, applied once by the handler: a repeat returns the stored answer with `live.replayed`; the same key with a changed request is `idempotency_conflict`; a stop of a stopped scope is `already_stopped` and records nothing new | hub wall clock as `hub_time` only; no answer depends on a clock | FULL `operation_stopped`, `operation_resumed` or `operation_stop_answered` row and the stored answer in one transaction before the answer, refusals included; a stop that lists nothing adds its `operation_stop_state` row (`at rest`) to that transaction; `invalid_request` and `no_journal` are not journalled |
| `operation_level` | at-least-once | `idem_key`, required, applied once by the handler: a repeat returns the stored answer with `live.replayed`; the same key with a changed request is `idempotency_conflict`; the same level is `already_at_level` and records nothing new | hub wall clock as `hub_time` only | FULL `operation_level` or `operation_level_answered` row and the stored answer in one transaction before the answer; `invalid_request` and `no_journal` are not journalled |
| `operation_level_criteria`, `operation_level_judgement`, `operation_level_raise` | at-least-once | `idem_key`, required, applied once by the handler: a repeat returns the stored answer with `live.replayed`; the same key with a changed request is `idempotency_conflict` | hub wall clock as `hub_time`, and for deadlines in the count | FULL `level_criteria`, `level_judgement`, `operation_level` or `operation_level_answered` row and the stored answer in one transaction before the answer; `invalid_request` and `no_journal` are not journalled |
| `operation_level_lower` | at-least-once | `idem_key`, required; a repeat finds the scope already lowered and is answered `not_lower`, journalled | hub wall clock as `hub_time` only | FULL `operation_trigger` and `operation_level` rows in one transaction, or an `operation_level_answered` row, before the answer; `invalid_request` and `no_journal` are not journalled |
| `operation_admission`, `operation_custody`, `operation_custody_withdrawal` | at-least-once | `idem_key`, required: a repeat of a request that added a row returns the stored answer with `live.replayed`; the same key with a changed request is `idempotency_conflict`; a refusal is not stored, so its repeat is decided again; the custody and the withdrawal that are kept already are `already_recorded` under any key; an admission names the number of admissions it has read, so a second one from the same state is `stale_state` | none | FULL `operation_admission` or `operation_custody` row and the stored answer in one transaction before the answer; no refusal is journalled |
| `operation_settlement` | read | none needed | none | nothing written; answered to the readers of `operation_state` alone, which the handler checks on an open hub too |
| `operation_state` | read | none needed | none | nothing written; answered only to an identity holding `operation-read`, `operation-evidence` or `operation-seal` on the task, which the handler checks on an open hub too; anyone else is answered `not_authorised` and learns nothing about the attempts |
| `operation_record` | at-least-once | `operation_id`: a second declaration of an id is refused `duplicate_operation`; outcome and verification rows are append-only, so a repeated publish adds a second row (capped at 32 per operation) and a later row never replaces an earlier one; a seal is kept once per attempt, because the seal ends the attempt and a repeat is refused `attempt_ended`; a stop read-back of `sealed` or `applied` is kept once per attempt and stop (`readback_closed`), an `applied` one without a stop once per attempt (`attempt_ended`), and an `unsealable` or `unread` one may repeat | none | FULL `operation_declared`, `operation_outcome`, `operation_verified`, `operation_sealed` or `operation_stop_readback` record before the answer, then one FULL `operation_stop_state` row for each stop the record advanced |
| `heartbeat` | at-least-once | none needed: it only refreshes presence; a repeated registration with the same roles writes no second `role_binding` | hub clock for liveness | memory; a first-use identity pin goes to the `--identity-pins` file; a changed role set is a NORMAL `role_binding` event |
| `claim`, `release`, `task_update`, `handoff`, `checkpoint`, `guard_denial` | apply-once with `idem_key` | `idem_key`; the lease epoch fences an earlier holder (INV-EF-2) | only the owning hub's clock starts and ends a lease (INV-CK-3) | FULL |
| `ledger_task`, `ledger_task_update`, `finding` | apply-once with `idem_key` | `idem_key` | hub clock | FULL |
| `ledger_progress`, `recall_log`, `resource`, `offer_resource`, `resource_offer` | apply-once with `idem_key` | `idem_key` | hub clock | FULL with `idem_key`; NORMAL without |
| `guardrail_record` | apply-once with `idem_key` | `idem_key`, required | hub stamps the journal entry | FULL `guardrail_verdict` row and idempotency answer in one transaction |
| `native_message_record` | apply-once with `idem_key` | `idem_key`, which it requires | hub clock | FULL |
| `release_receipt_record` | apply-once with `idem_key` | A missing or empty `idem_key` returns `release_receipt_idem_key_required` before quota use. An identical retry returns the recorded binding. A changed digest returns `idempotency_conflict` | hub clock | FULL `release_receipt_binding` row and idempotency answer |
| `feed_bind` | at-least-once | none needed: a repeat proves the same position again and is journalled again; attempts are limited to one per consumer and journal instance a minute, and a consumer that holds an ack is refused | none | FULL `feed_bind` event before the answer; a refusal is not journalled |
| `feed_ack` | at-least-once | none needed: the hub keeps the consumer's highest ack per journal instance, so a repeat or a lower ack is answered `recorded: false` and writes nothing | none | FULL `feed_ack` event before the answer; a refusal is not journalled, and the served high-water it is checked against is memory |
| `delivery_request`, `delivery_ack`, `delivery_boundary`, `delivery_outcome`, `delivery_cancel`, `delivery_status_request` | at-least-once | `request_id`, `idempotency_key` and `mutation_id` bind each step to one delivery record. Stage evidence must match that record before deduplication ([delivery recovery](delivery-journal-recovery.md)) | hub clock for deadlines | FULL in the hub's delivery ledger |
| `wait_request`, `advertise` | at-least-once | none | hub clock | memory |
| `channel_create`, `channel_invite`, `channel_join`, `channel_leave` | at-least-once | none | none | memory; channel chat itself follows `chat` |
| `identity_enroll`, `identity_revoke`, `identity_pin_reclaim` | at-least-once | a rotation and a pin reclaim name `expected_key_id`, which refuses a change made against a stale key | hub clock for the enrolment rate window | FULL audit record; the key and pin files are replaced atomically |
| `entitlement_advert`, `operator_relay_request` | at-least-once | none | hub clock | FULL |
| `spend_request` | at-least-once | an idempotency key scoped to caller, pool, window, seat, task and operation; a changed request under a used key is refused | hub clock for the spend window | FULL in the spend ledger; `query` and `status` only read |
| `attachment_begin`, `attachment_chunk`, `attachment_commit`, `attachment_abort`, `attachment_ref`, `attachment_gc`, `attachment_peer_request` | at-least-once | the content digest, the `upload_id` and each chunk's `offset` | signed-frame skew budget (INV-CK-2) | fsynced in the attachment store |
| `multihub_claim_request`, `multihub_message_forward`, `dead_letter_forwarding` | at-least-once | the owning hub applies its own `claim` or `chat` rule; a forward carries its forward id | each hub's own clock (INV-MH-1) | the origin's forward outbox is FULL; dead-letter forwarding records are FULL |
| `who_request`, `state_request`, `board_request`, `history_request`, `resume_request`, `manifest_request`, `channel_list_request`, `channel_history_request`, `multihub_log_request`, `federation_offer_request`, `attachment_info`, `attachment_read` | read | none needed | none | nothing written |
| `service.register`, `service.call`, `service.reply`, `service.summary` | ephemeral | service owns idempotency | local monotonic deadline | no payload journal |

Service frames require a prebound session and a valid session signature in both
signing profiles. With ACL enforcement, each verb requires `message` on the
`endpoint` matching the verb, for example `service.call`. Registering a prefix
also requires [an operator grant and matching public key](identity-and-acl.md#letting-a-program-answer-for-a-prefix).
Only the active owner
may reply or publish. Reader grants bind the topic, namespace, name and key.
The hub forwards the verified key source. It does not attest summary content.
Each forward carries a prefix-scoped connection tag for detecting reconnects.
The tag grants no permissions.
A write count cannot establish durable delivery. On disconnect, register again
and reconcile outstanding work with the service before retrying a mutation.

Signing does not change these rows. With `--require-message-auth` a signed
frame must also fall inside the INV-CK-2 skew window. With
`--require-signed-frames` it must carry the connection's next sequence, which
needs no clock ([signed frames](protocol.md#signed-frames)).

## What a kill -9 is proven to keep

`tests/test_hub_sigkill_durability.py` starts a real `synapse hub` process with
`--db`. The hub acknowledges three things: a keyed claim, a directed chat with
a delivery receipt to a recipient who is offline, and a progress note. The
test then kills the process with SIGKILL, with no shutdown of any kind, and
starts a second process on the same database. That process must still hold:

- the claim, with its owner and epoch; a retry with the same `idem_key`
  returns the first grant;
- the chat, which it replays to the recipient's mailbox on connect;
- the pending receipt, which the recipient's `ack` settles for the sender as
  `delivered: true, deferred: true`.

The same test against a hub without `--db` fails, so it measures the journal
and not the test. It runs on POSIX (SIGKILL) in every Linux CI shard and the
macOS cross-OS lane. It does not cover an operating-system crash or power
loss, which only the FULL rows withstand.
