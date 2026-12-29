# Wire protocol

Every message is a JSON envelope with a small, fixed shape: `sender`, `target`,
`type`, `payload`, and a `timestamp`; hub-originated messages also carry a
`hub_id`. The `type` field selects the message; the values, grouped by concern,
are below.

For inbound `chat` frames the hub overwrites `timestamp` with its own wall
clock. That hub stamp is the only value used to order retained chat history and
the dead-letter ledger. A finite client-supplied instant is kept only as
optional advisory metadata on `client_timestamp`; non-finite or malformed client
values are discarded. A Byzantine future or backdated client stamp therefore
cannot poison history or dead-letter ordering.

A `chat` frame carries text, never authority. Approvals, verdicts, evidence and
corrections are read only from `ledger_progress` notes of their declared `kind`,
attributed to the connection's bound name and admitted through their gates. No
handler or journal reader parses a chat body as a verb, an approval, a verdict or
a declaration, and a chat is never a receipt. The hub keeps an inbound chat
frame's undeclared top-level fields, such as a `kind`, `text` or `author` the
frame supplies, in the journal as they arrived; they carry no meaning, because
every authority reader selects its rows by event kind first. Chat bodies are
delivered, replayed, queried and described, and the forward feed serves marker
chat; none of these paths records an approval, a verdict or a declaration.

Covered coordination mutations may carry an `idem_key` for canonical retry
suppression. A journal-backed hub retains their atomic operation result across
restart; without a journal the suppression is process-local. Chat has its
separate retry identity below. On a secured hub, the first message of a
connection must carry a `token`.

A JSON text may hold half of a UTF-16 pair as an escape, such as `\ud800`, which
UTF-8 cannot write. The hub keeps it in the body of a chat or a note. An
`idem_key` that holds one is refused with `invalid_idempotency_request`, a chat
whose `target` holds one is refused, and the connection stays open. A `token`, an
`owner_lease` and the name of a task are compared with it as they are.

The hub advertises its wire-protocol version in the `welcome` handshake as
`protocol_version` (an integer; the current wire is version `7`), and it is also
reported by `/health` as `protocol_version`. It is decoupled from the package
version on purpose — a patch or feature release that leaves the wire shapes
unchanged does not bump it, so it is a stable compatibility signal a client can
read on connect rather than a release counter. Version `2` added the client → hub
`ack` verb and the deferred delivery receipt it drives (see
[Directed delivery and the mailbox](#directed-delivery-and-the-mailbox)); a client
emits an `ack` only when the peer advertises version `2` or newer, and a hub that
predates the verb is never sent it, which is what keeps the addition
backward-compatible. A client that predates the field, or a hub that does, reads it
as absent. Version skew alone does not reject the connection. The shared
negotiation helper chooses the lower version and reports a warning; the Python
agent instead records the advertised hub version and gates individual APIs by
their feature floors. An absent advertisement does not admit its delivery API.
Check the exact client profile rather than assume every implementation has the
same warning and negotiation behaviour.

Version `3` adds session-bound delivery requests, explicit recipient stages,
cancellation and durable outcome evidence. The version `2` `ack` remains a
transport-only mailbox receipt. The
[wire and delivery compatibility guide](protocol-compatibility-plan.md) records
feature floors and mixed-version boundaries.

Version `4` adds the signed, scoped local attachment verbs. A client sends
these only after the hub advertises version `4`; version-three delivery
sessions remain valid on a version-four connection.

Version `5` adds hub-to-hub message forwarding: a chat or delivery addressed to
`PROJECT/seat@HUB_ID` is forwarded to that configured peer hub. The two new
frames travel only between hubs, so agent-facing frames keep their earlier
meaning; see [Cross-hub message forwarding](#cross-hub-message-forwarding-wire-version-5).

Version `6` adds recipient-granted private cross-hub attachment reads. A peer
registers at version six and negotiates the source welcome before sending
`attachment_peer_request`; earlier versions retain their existing APIs. See
[recipient-granted reads](attachments.md#recipient-granted-cross-hub-reads-wire-version-6).

The [per-message authentication runtime](per-message-authentication.md) keeps
the same envelope shape and adds an `auth` object to mutating frames after
WebSocket connect authentication. It is opt-in: `--message-auth-key`
configures sender-bound HMAC keys, and `--require-message-auth` enforces a
signature on every mutating frame except `heartbeat` and the peer-hub
requests. `--message-auth-coverage legacy` keeps the first tranche, which is
claims, releases, task updates, handoffs, checkpoints, and the delivery,
attachment and resource frames.

Embedded hubs may instead verify the `signature` object defined by the
[signed-events runtime](signed-events-mtls.md) against an
`EventSignatureTrustBundle`. The packaged hub CLI does not load that bundle;
native `--tls-certfile --tls-keyfile` is server TLS and does not by itself
enable signed events or mutual TLS.

The [identity and ACL runtime](identity-and-acl.md) keeps protocol messages as
ordinary envelopes. Signed registration fields bind a connection name to a
machine key or operator trust bundle, and opt-in ACL evaluation refuses
unauthorised mutating frames before state changes. These additive fields and
checks do not replace the connect token or change the default local wire flow.

Hub routing, replay protection and ACL/journal guards derive from `VerbSpec`
declarations beside each handler family. Their dispositions are independent:
history and resume have ACL mappings without being mutation-guarded, while the
legacy mutation guard includes attachment reads. This refactor preserves those
memberships and the wire vocabulary. A new verb needs its family declaration,
the relevant vocabulary constants, independent freeze tests and documentation;
it does not need separate dispatch, replay and enforcement table entries.

For lease mutations, ACL admission follows the target the handler actually uses.
`task_update` resolves `task_id` before `id`; `release` resolves `task_id` before
`payload`. Supplying a second field cannot substitute another task's grant.

The [signed capability cards runtime](signed-capability-cards.md) keeps
`advertise` and `manifest_request` as ordinary discovery messages while optionally
adding a domain-separated Ed25519 signature and manifest digest. The hub binds the
signed project to the connected sender's namespace and projects an explicit
verification result. Verification remains advisory and does not turn capability
cards into authorization or executable trust.

The planned
[differential-privacy blackboard design](differential-privacy-blackboard.md)
keeps `ledger_task`, `ledger_progress`, and `board_request` as ordinary local
messages while defining future redacted or noisy projections for shared reports.
It is not implemented yet and does not anonymize raw event logs.

The [agent trust graph](agent-trust-graph.md) (`synapse trust-graph`) keeps
the wire protocol unchanged. It reads existing event-log records and release
receipts as graph evidence for routing review, entirely on the read side; it
does not add agent grades to protocol envelopes.

## Agent → hub

- **Presence and chat:** `chat`, `heartbeat` (sent automatically by clients).
- **Directed delivery:** `ack` (acknowledges a mailbox-accepted live or replayed
  directed message by its durable `seq`, optionally naming `mailbox_for`; see
  [Directed delivery and the mailbox](#directed-delivery-and-the-mailbox));
  version-three `delivery_request`, `delivery_status_request`, `delivery_cancel`,
  `delivery_boundary`, `delivery_ack` and `delivery_outcome`.
- **Claims and leases:** `claim`, `release`, `task_update`, `handoff`,
  `checkpoint`, `wait_request`.
- **Resources:** `resource`.
- **Shared blackboard:** `ledger_task`, `ledger_task_update`, `ledger_progress`,
  `board_request`. A `ledger_progress` note's text is at most 1 MiB of UTF-8
  (`MAX_PROGRESS_NOTE_BYTES`); a longer note is refused with an `error` naming
  the bound and is never trimmed, journalled or broadcast.
- **Capabilities:** `advertise`, `manifest_request`.
- **Scoped attachments (v4):** `attachment_begin`, `attachment_chunk`,
  `attachment_commit`, `attachment_abort`, `attachment_info`,
  `attachment_read`, `attachment_ref`, `attachment_gc`; see
  [Scoped attachments](attachments.md). Each returns a private
  `attachment_result` after bound identity, signature, role and ACL checks.
- **Queries:** `state_request`, `who_request`, `history_request`,
  `resume_request`. A `who_request` carrying `hub` asks that configured message
  peer for its roster (wire version 5).
- **Governed operator recovery:** `identity_pin_reclaim` removes one exact TOFU
  pin after the always-on ACL, requester-binding, owner-liveness, expected-key,
  and durable-audit gates pass. It is emitted only by an explicit operator
  command, never automatically by a client. `identity_enroll` adds or rotates
  one identity key on a hub with `--identity-enrollments`, after the proven
  requester, `identity-enroll` ACL, `identity-enroller` role, namespace
  allow-list, rate and durable-audit gates pass. `identity_revoke` revokes one
  enrolled key behind the same gates.
- **Mailbox succession:** `mailbox_handover` acts on the pending directed mail
  of one name (`from`). With `to` it re-addresses that mail to the successor:
  each pending chat is routed again as a chat from the requester to `to`,
  carrying `handover_of` (the original `seq`), `handover_from`,
  `original_sender`, `original_target` and `original_timestamp`. Without `to`
  it closes the mail and delivers nothing. `reason` is required (at most 500
  characters) and `through_seq` optionally bounds the covered mail. The name
  itself, its custodian from the hub's `--mailbox-custodians` map, and an
  operator granted `mailbox-handover` may act. The hub journals one
  `mailbox_handover` event, then advances the old watermark with source
  `handover` or `closed`. One request covers at most 200 chats; a repeat with
  the same `from` and covered `through_seq` changes nothing. No chat is deleted.
  `from` may be a role's mailbox `role:<project>/<role>`, whose custodian is
  looked up under the role's project, or a bare presence holder
  `<project>-presence`, whose custodian is looked up under its exact name and
  then `<project>`; a custodian entry may name a role, and a connection holding
  that role acts as the custodian; `to` may name a role, never a `role:` key.
- **Operation records:** `operation_record` binds an operation and its evidence
  to one claimed task. `record` is `declare`, `outcome`, `verification` or
  `seal`;
  `task_id` and `operation_id` (1–128 of `A-Z a-z 0-9 . _ : -`) are required.
  A `declare` comes from the owner of the live claim and names the claim's
  `epoch` or `ownership_epoch`, an `effect` (`file`, `git_publication`,
  `deployment`, `migration` or `component_state`), its identifiers in
  `effect_target` (exactly `path`+`sha256`; `repository`+`branch`+`revision`;
  for a deployment either `report`+`revision` or the generation-chain target
  `chain`+`start_record`+`base_generation`+`base_artefact_sha256`+`artefact_sha256`+`revision`,
  where `start_record` names the file the deployed service writes after loading and
  checking the artefact, `base_generation` is `0` or `[1-9][0-9]{0,17}` and
  `base_artefact_sha256` is 64 zeros when `base_generation` is `0` (each slot in
  `chain` is `gen-<20 digits>.json` holding canonical sorted-key compact ASCII JSON
  of `{"artefact","attempt","generation","kind","operation","schema"}` with
  `schema="synapse-generation.v1"` and `kind` in `{"applied","sealed"}`, published
  into an owner-only `0700` non-network/non-FUSE directory by syncing a private
  `.partial` file, hard-linking the final slot name, and syncing the directory,
  with `sealed` carrying the base generation's artefact forward or 64 zeros at
  generation 0, and gaps or non-canonical slot bytes refused as corruption; the
  deployed service writes `start_record` atomically after loading and digesting the
  artefact as canonical sorted-key compact ASCII JSON of
  `{"artefact","generation","pid","schema","started_at"}` with
  `schema="synapse-service-start.v1"`, and `verify-result deployment` reads both
  strictly to distinguish `chain_unreadable`, `base_differs`, `not_published`,
  `sealed_before_publication`, `slot_taken_by_another_attempt`, `artefact_differs`,
  `published_not_converged`, `start_record_not_recognised`, `published_and_converged`,
  `converged_artefact_differs`, and `superseded_before_convergence_seen`, with
  independence procedural on single-user hosts); for a migration either
  `database`+`migration`+`schema_sha256` or
  `database`+`migration`+`base_schema_sha256`+`schema_sha256`, never a mixture
  of shapes; or, for a
  component's own state, the component's identity `host`+`vendor`+`component`+
  `component_version`+`os`+`transport`, `observed_by`, the dotted name of the
  catalogue `read` operation that observes the changed object, and
  `expected_sha256`, the SHA-256 of that read's projected output after the
  change) and optionally `budget_remaining`. A
  repository URL that carries a credential, a query or a fragment is refused:
  a password anywhere, and over HTTP every name before the host, because there
  it is a token. `ssh://git@host/name` stays allowed.
  A `declare` may also carry `intent`, an authorisation intent statement of
  schema `synapse.authorisation-intent.v0`: `pre_state` (for a file `absent` or
  its SHA-256; for a Git publication the base commit, 40 or 64 lower-case hex
  of the same object format as `revision`; for a deployment the
  running revision; for a migration the schema SHA-256 before; for a
  component's state `absent` or the SHA-256 of the observing read's projected
  output before the change), `changed_files`
  for a Git publication only (sorted relative paths, each with its Git mode or
  `absent`), `recovery_class` (`reversible`, `restorable`, `one_way`),
  `deadline` (UNIX seconds), `budget` (`not_applicable` or
  `reservation:<id>`), `egress` (canonical HTTP(S) origins, sorted), `tool`
  (`name`, `version`), `arguments_sha256`, optionally `tool_descriptor_sha256`,
  `rule_generation` (`sha256:<hex>` or `prose-rules:<UTC time>Z`) and
  `required_assurance` (`cooperative`, `controlled`, `isolated`). Any other
  field is refused, among them `actor`: the hub adds the task, the operation,
  the effect, its target and the authenticated sender as `actor`, journals the
  composed intent with the declaration and names the SHA-256 of its RFC 8785
  bytes as `intent_sha256` in the result. A malformed intent is refused
  `intent_invalid`, a deadline not after the hub's clock `intent_expired`; a
  deadline more than 366 days ahead is invalid. No text of an intent, its target
  included, may hold a Unicode control, format or surrogate character, a line or
  paragraph separator or a character that Unicode calls ignorable by default: an
  approver reads the intent on a screen, which acts on such a character or does
  not show it. The refusal names each one, as `U+202E`. Letters that merely look
  alike are accepted. An intent grants nothing; an approval may name its digest.
  The hub never sees the tool an intent names: `tool_descriptor_sha256` is the
  executing client's own attestation, bound into the digest an approval names.
  A client that executes under an approved intent therefore MUST recompose the
  intent from what it would run now, with the descriptor of the executable it
  would invoke, and MUST refuse, before it asks for an attempt, when that digest
  is not the approved one. `synapse ops run --hub` does both, names the
  executable's current fingerprint when it refuses, and fingerprints the
  executable again just before it runs it.
  An id is declared once per hub; the journal keeps the claim's current epoch as
  `snapshot_epoch`. An `outcome` carries one `synapse.execution-outcome.v1`
  `report`; a `verification` carries one `synapse.result-verification.v1` or
  `synapse.result-verification.v2` `verification` whose verifier matches the
  declared effect (`file_change`, `git_publication`, `deployment`,
  `database_migration` or `component_read`). A `v1` record carries no
  `attempt_id` key; a `v2` record carries `attempt_id` matching `[0-9a-f]{32}`.
  Both need the `operation-evidence` grant and a declared operation on the same
  task. At write time, `v1` records are kept as before; a `v2` record is refused
  (nothing journalled or counted) when its `attempt_id` is not an opened attempt
  of the operation (`attempt_unknown`) or when its sender is an actor of the
  operation — the declarer or the executor of any attempt already opened before
  this record (`verifier_is_actor`). General rows (outcomes, actor
  self-verifications, non-reconciling verifications and `unread` stop
  read-backs) are capped at 32 per operation; independent reconciling
  verifications (from a sender who is neither the declarer nor the executor of
  any attempt already opened before the row, recording `observed` or `absent`, a
  closing `verified`, or a post-close `not_verified` contradiction) draw from a
  separate reconciliation reserve of `2 + 2 * k` rows where `k` is the number of
  opened attempts, so a saturated executor cannot block reconciliation or
  closure. Residual: another identity holding `operation-evidence` on the task
  can still spend reconciliation reserve slots up to `2 + 2 * k` with real
  reconciling observations (which themselves reconcile or close the operation);
  this is bounded by who holds the `operation-evidence` ACL grant on the task.
  Any exhausted bucket refuses with reason `record_limit` and names the bucket
  in `payload`. The hub journals `operation_declared`, `operation_outcome` or
  `operation_verified` (adding `schema: "synapse.result-verification.v2"` and
  `attempt_id` on `v2` rows; on replay, rows with neither key are read as `v1`,
  rows with `v2` and a valid 32-hex `attempt_id` as `v2`, and any malformed
  partial or unknown-schema row is skipped and counts for nothing). An
  `operation_outcome` row names the attempt it is about: the hub writes the
  `attempt_id` of the sender's one open attempt from its own ledger, and no field
  of the request can set it. A sender without exactly one open attempt gets no
  `attempt_id`; `attempt` then says `none_open` or `several_open`. A `v1`
  verification of an operation that has attempts is kept with
  `attempt: "not_named"`. Rows of earlier releases carry neither field and stay
  readable. Verification evidence keeps only digest-shaped values: 40 or 64
  lower-case hex, and a 32-hex `attempt_id`. A 32-hex value under any other key
  is dropped, as is free text.
  Independence is evaluated in journal order at the row: a verification
  from the declarer or from the executor of any attempt already opened when the
  row is applied counts for nothing (no closure, no contradiction, no
  reconciliation), while an identity that reconciled an earlier attempt and only
  later opens a new attempt keeps its earlier reconciliation. A `v2` verification
  scopes reconciliation strictly to its named attempt (never reconciling other
  attempts), refuses to close when that attempt is sealed (recording a
  contradiction instead), remembers the closing `attempt_id`, and after closure
  records a contradiction on `absent` (any result) or `observed`/`not_verified`
  when it names the closing attempt (or any attempt if a `v1` row closed the
  operation) while leaving `absent` on a different sealed attempt and
  suspensions (`unknown`/any, `observed`/`not_checked`) non-contradicting. An
  independent `v1` verification (effect `observed` or `absent`) reconciles
  attempts in one of three cases: **unscoped** (no non-empty
  `marker_object` in `evidence`: reconciles currently ended attempts and never
  pre-reconciles an open one), **matched** (`marker_object` recomputes from
  `(operation_id, attempt_id, intent_sha256)` to the named attempt's `applied`
  blob for `observed`/`absent` or its `sealed` blob for `absent`; when
  `attempt_id` is present only that attempt is checked, and when absent in
  pre-0.99.59 rows every attempt is checked with at most one match because the
  blob hashes the attempt id — this binds exclusively to that attempt, marking
  it reconciled if ended or recording it as marker-observed without ending or
  sealing it so it reconciles the instant any `seal`, terminal `outcome` or
  recomputed closing `stop_readback` ends it, and never reconciling another
  attempt), or **mismatched** (`marker_object` is present yet fails
  recomputation, names a different attempt than `attempt_id`, or pairs a
  `sealed` blob with `observed`: reconciles nothing, with no fallback to the
  blanket rule). Because an attempt's marker ref is create-only, one attempt
  cannot honestly hold both `applied` and `sealed` markers: any matched
  `applied`-blob verification (`observed` or `absent`) paired with a kept
  `seal` (`operation_sealed`) or recomputed `sealed` `stop_readback` on the
  same attempt — and symmetrically any matched `sealed`-blob verification
  (`absent`) paired with a recomputed `applied` `stop_readback` on the same
  attempt — records a contradiction in either arrival order and across hub
  restarts, surfacing an `operation_contradiction` attention item and, under
  `--ladder`, an `incorrect_acceptance` trigger on the first contradicting row
  (while normal matching marker pairs, unscoped verifications, cross-attempt
  verifications, declarer self-verifications and mismatched markers raise no
  contradiction). Upgrading onto this rule changes restored state for any older
  journal containing both opposing marker records on the same attempt: on first
  start the operation restores as contradicted (visible in attention and
  `incorrect_acceptances` criteria counts; no retroactive `operation_trigger`
  row is written on replay). Upgrading onto the order-independent reconciliation
  rule also changes restored state for any older
  journal where a marker-bearing verification of an earlier attempt reconciled a
  later ended attempt under the previous blanket loop: on first start the later
  attempt restores as unreconciled and refuses a new attempt as
  `earlier_attempt_unreconciled` until that later attempt is observed. A `seal`
  carries one `seal` object naming exactly
  `attempt_id`, `marker_ref`, `object_format` (`sha1` or `sha256`),
  `marker_object` and `observation`, the answer read back after the sealed
  marker was written, and may name `stop_seq`, the stop it was made for, which
  must have listed the attempt (`stop_unknown`). It needs the `operation-seal` grant, which no identity
  holds unless a policy grants it, also on a hub without an ACL policy; the
  named attempt must exist (`attempt_unknown`) and no row may have ended it
  (`attempt_ended`; an observation that closed the operation did not), and the hub
  recomputes the `sealed` marker blob of that operation, attempt and intent
  digest and refuses any other object or ref, an observation other than
  `landed` or `landed_earlier`, or an operation without an intent
  (`seal_not_observed`). A kept seal is journalled as `operation_sealed`,
  draws from a per-attempt seal reserve (`1` per opened attempt, never
  consumed by executor outcomes) and ends the attempt without reconciling it.
  A `stop_readback` carries one `readback` object: `stop_seq`, `attempt_id`,
  `result` (`sealed`, `applied`, `unsealable` or `unread`), `reason` for
  `unread` (`not_reached`, `base_gone` or `unknown`), and `marker_ref`,
  `object_format` and `marker_object` as read back, required for `sealed` and
  `applied`. It needs `operation-seal` as a seal does. The named stop must have
  listed the attempt (`stop_unknown`). Only an `applied` read-back may leave out
  `stop_seq`: it then ends one attempt that no row had ended (`attempt_unknown`,
  `attempt_ended`), belongs to no stop and draws from the seal reserve; a reader of
  a release before this one reports such a row as malformed. The hub recomputes the `sealed` or
  `applied` blob and the ref, keeps `unsealable` only for an effect without a
  marker (today every effect but `git_publication`) and any other result only
  for one with a marker (`readback_mismatch`); a `sealed` read-back of an
  attempt that is still open waits for its seal record (`attempt_open`);
  repeating an already-kept `(stop_seq, attempt_id)` read-back with the same
  result returns the kept row without writing a second row, while a different
  result once a `sealed` or `applied` read-back is kept is refused
  (`readback_closed`). A newly journalled read-back is recorded as
  `operation_stop_readback`: terminal read-backs (`sealed`, `applied` and
  `unsealable`) draw from the closing read-back reserve (`1` per listed
  `(stop_seq, attempt_id)` pair recorded across `operation_stopped` rows),
  while `unread` draws from the 32-row general limit, so neither an executor
  outcome flood nor an `unread` flood can block closing read-backs. When its marker
  fields recompute to `sealed`, the attempt is marked `sealed` (and an executor
  outcome claiming `confirmed_done` on that attempt is surfaced as an
  `operation_contradiction` attention item and, under `--ladder`, an
  `incorrect_acceptance` trigger); when its marker fields recompute to
  `applied`, the attempt ends as `applied` (not `sealed`, keeping it listed
  until independently observed and refusing any new attempt on that operation
  as `earlier_attempt_unreconciled` without closing the operation until an
  independent `verified` verification arrives, while an executor outcome
  claiming `not_started` on that attempt is surfaced as an
  `operation_contradiction` attention item and, under `--ladder`, an
  `incorrect_acceptance` trigger; if an independent observer later records the
  effect absent after the branch moved, the stop reaches `at rest` and the
  operator moves forward by declaring an explicit successor operation against
  the moved branch head); `unsealable` and `unread` end no
  attempt here, only `sealed` and `applied` close an attempt for its stop, and
  an executor's own outcome never does.
  Records are observations and grant no authority.
  The five effects are the only ones: a `declare` naming any other `effect` is
  refused, and none of the five is a physical or equipment effect. An operation
  that acts on physical equipment therefore cannot be declared until an effect
  with a verifier that reads the equipment's own system of record exists.
  Declaring physical work under one of the five software effects is a misuse the
  record cannot show; the application's own clamps must refuse it.
- **Operation attempts:** `operation_attempt` asks to open an attempt of a
  declared operation for the exact intent the requester is about to carry out.
  It names `task_id`, `operation_id`, the claim `epoch` and `intent_sha256`, and
  must carry `idem_key`. The hub answers from a closed set, the first that
  applies: `stopped` (a scope that contains the operation is stopped; given to
  every requester, whatever its claim and the clock), `not_claim_holder`
  (the requester does not hold the live claim, or
  another identity declared the operation), `stale_epoch`, `unknown` (the
  verdict gate is off, the approval came through a bypassed gate, or the hub's
  clock reads earlier than the declaration; no other loss of the hub's clock is
  detected), `not_approved` (no such declaration
  on the task, no intent, another digest, or the latest approval note on the
  digest is not `approved`), `approval_stale` (the approval is older than the
  latest stop or resume of a scope that contains the operation; or it is
  automated and older than the latest level change of such a scope; or the
  verdict gate would refuse that approval now), `approval_expired` (the hub's clock is at or past the
  intent's `deadline`), `approver_unauthorised` (the approver is the actor, of
  another project, or an automated approver under `--ladder on` while any scope
  containing the operation stands at `A1`), `operation_closed` (another identity has verified the
  operation), `attempt_exists` (an attempt is open, or this approval has
  already admitted one), `earlier_attempt_unreconciled` (an ended attempt has no
  observation by another identity since, or an earlier attempt's recomputed
  `applied` marker shows its effect already landed), `approved_fresh`. Only
  `approved_fresh` opens an attempt; it consumes the approval, whose journal
  sequence the attempt keeps. Every answer is journalled as
  `operation_attempt_answered` together with the stored answer in one
  transaction under the request key; a repeat returns the stored answer
  unchanged. Requests to open attempts, operation records, claims and progress
  notes are serialised by the hub's single mutation lock. An attempt ends by
  its executor's own outcome of `not_started`, `confirmed_done` or
  `confirmed_failed`, when another identity's verification is `verified`, by a
  kept seal, or by a kept `applied` stop read-back whose marker recomputes to
  `applied`; nothing else ends it. A malformed request is answered
  `invalid_request` and a hub without a journal `no_journal`; neither is
  journalled.
- **Operation stops:** `operation_stop` names a `scope` (`installation`,
  `project:<namespace>`, `effect:<kind>` with a declaration's effect, or
  `operation:<id>`) and a `reason` of 1 to 512 characters, and must carry
  `idem_key`. An operation is in `installation`, in the project of its
  declarer, in the effect class it was declared with and in its own scope; an
  undeclared id is only in `installation`. A stop of a scope not already
  stopped is journalled as `operation_stopped` with the stopper, the reason,
  the scope's `epoch` (one more than its previous stop's) and `listed`: every
  attempt in an unclosed operation of the scope that is neither `sealed` nor
  independently `reconciled` when the row commits (including one ended only by
  its executor's outcome report), read under the mutation lock
  that requests to open attempts take, so no attempt opens between the list
  and the row. A stop of a stopped scope is answered `already_stopped` with the
  standing stop's `standing_seq`, `epoch`, computed `state`, and the attempts
  from that standing stop's own recorded list that remain neither `sealed` nor
  independently `reconciled`, and records no new stop. While a scope is stopped
  every request to open an attempt of an operation in it is answered
  `stopped`, and an `approved` approval note of an intent that such an
  operation declares is refused by the verdict admission, with the verdict gate
  on or off; a rejection is admitted. `operation_resume` names the `scope`, a
  `reason` and `case` (`another_person` or `only_person`, recorded as the
  resumer states it). A resume by an identity holding `operation-resume` on the
  scope, of a stopped scope, by an identity that is not an actor of it (the
  declarer of an operation the stop listed or of one with an unsealed,
  unreconciled attempt in the scope), is
  journalled as `operation_resumed` with `lifts_seq`, `resumed_from` and
  `stop_origin` (`person`, or `trigger` once the hub has recorded
  `stop_unsettled` for that stop). The stop keeps `resumed_from` from then on.
  A trigger stop also refuses every declarer and executor of an operation the
  scope contains. Otherwise the answer is
  `not_stopped`, `not_permitted` or `actor_of_scope`. A stop or resume does
  not end an open attempt. Every answer but `invalid_request` and `no_journal`
  is journalled, a refusal as `operation_stop_answered`, together with the
  stored answer in one transaction under the request key; a repeat returns the
  stored answer. A stop is `stop requested`; `no new effect` once every listed
  attempt has a kept `sealed` or `applied` read-back; and `at rest` once every
  listed attempt is also reconciled by another identity's observation, or its
  operation verified. An executor's own report is never read. The hub journals
  `operation_stop_state` each time a kept read-back or verification advances a
  stop, and never otherwise: `scope`, `epoch`, `stop_seq`, `state`, `profile`,
  `profile_says`, `blocking` (each attempt holding the state back, with
  `unsealable`, `unread`, `unknown: no marker read back` or `awaiting an
  independent observation`) and `counts` (`listed`, `sealed`, `applied`,
  `unsealable`, `unread`, `reconciled`). A stop that lists nothing is `at rest`
  at once: its row is committed in the stop's own transaction and names the
  stop by `scope` and `epoch` only. Every report states `profile:
  cooperative`, "governed effects only: a writer that does not ask the hub is
  not stopped by this stop"; `isolated` needs every listed intent to require it
  and evidence the hub does not keep, so it is never written.
  Under `--require-acl` the access gate refuses a stop without
  `operation-stop` and a resume without `operation-resume` on the scope before
  the verb, unjournalled, as for every guarded request. Stops are restored from
  the journal at start, and compaction removes none of their rows.
- **Operation levels:** `operation_level` names a `scope` (as for a stop), a
  `level` from `A1` to `A5`, a `reason` and `idem_key`, and sets that scope's
  autonomy level by hand. A scope without a record is at `A1`; an operation's
  level is the lowest of the scopes that contain it. It needs
  `operation-level` on the scope (target kind `level-scope`), which the handler
  enforces also without `--require-acl`. A change is journalled as
  `operation_level` with `level`, `from`, `cause` (`by_hand`), `granted_by` and
  the scope's `epoch` plus one; the same level is `already_at_level`; with the
  ladder off a by-hand raise of more than one level is `not_one_level` before
  the cap is read, and one level above the ratified cap, `A2`, is
  `above_ratified_cap`; an automated identity's by-hand raise is `not_a_person`;
  under `--ladder on` a raise within the cap is `raise_needs_judgement`, since
  a raise there goes through `operation_level_raise`; a raise while the scope
  or one containing it stands stopped is `raise_stopped`; a step down is never
  refused for the cap, the ladder, the one-level rule, the person check or a
  stop. Refusals are journalled as
  `operation_level_answered`; `invalid_request` and `no_journal` are not.
  Every admitted `approved` approval of a SHA-256 subject is journalled with
  an `approval_kind` row beside it: `person` when the hub's role grants allow
  the approver its project's `person` role (`<project>/person`), otherwise
  `automated`, fixed at admission and never read from the note; an approval
  without such a row counts as `automated`. An automated approval older than
  the latest level change of a scope that contains the operation opens no
  attempt; a person's does.
- **Approval load (opt-in, `--approval-load-policy FILE`, requires `--db`):**
  - **The request tokens.** A `state=requested` approval note may carry
    optional tokens before ` :: `:
    - `approver=<project>/<name>` and `approver_role=<project>/<role>`, its
      addressee;
    - `batch=<64 hex>`, the batch it belongs to;
    - `summary=<64 hex>`, the digest of the evidence summary shown to the
      approver. The hub never receives, stores or parses summary text;
    - `urgency=emergency`, a request to use a rule's reserve. Any other
      `urgency` value is malformed. The token does not itself name an addressee.

    Readers that predate the tokens ignore them, and a decision note carries
    none. A raw decision that still includes them is outside the rate limit.
  - **The policy** is an owner-only JSON file (`synapse-approval-load-policy.v1`)
    with `roles` and `approvers` sections. Each rule declares `request_rate`,
    `window_seconds`, `min_review_seconds` and `max_batch`, and may declare
    `reserved_rate` (an integer from 0 through `request_rate`). A positive
    reserve requires `reserve_roles`, a list of `<project>/<role>` addresses,
    and `reserve_roles` requires a positive reserve. A file that declares
    neither keeps its canonical JSON and its SHA-256. A malformed file, or the
    flag without `--db`, refuses hub start.
  - **The refusals.** Under a policy, a `requested` note is refused, before it
    is appended, when:
    - a token is malformed (`approval_request_malformed`);
    - it carries `urgency=emergency` and the sender may not claim a role in
      `reserve_roles` (`approval_urgency_unauthorised`). The window is not
      touched;
    - it names no addressee while its sender's project has a rule
      (`approval_request_unaddressed`);
    - a limit it counts against is full (`approval_rate_exceeded`, naming that
      limit). Ordinary requests stop at `request_rate - reserved_rate`. An
      authorised emergency request stops only at `request_rate`, and may use
      ordinary room first.

    Each refusal is journalled as `verdict_record_refused` with kind
    `approval`.
  - **The limits a request counts against.** A request addressed to an identity
    counts against that identity's own rule and against every role the role
    grants let it claim. A request addressed to a role counts against that
    role's rule.
  - **Decisions are never refused,** and an admitted request is never
    revisited.
  - **The journal rows.** An admitted request is journalled together with an
    `approval_load_admitted` row, in the same transaction, on the keyed and the
    unkeyed paths. The row names the request's subject, its text's SHA-256, the
    limits it counted against and the thresholds in force. An emergency
    admission also records `urgency` as `emergency`; an ordinary row omits it,
    and a restart recounts a missing field as ordinary. A request whose note
    is not appended gives its place back. The policy itself is journalled as
    `approval_load_policy` once per hub lifetime, at first use; if that row
    cannot be written, the request gets the journal-failure reply and nothing
    is counted. After a restart the window is recounted from the admitted rows,
    by a binary search over sequence numbers, so the log is never scanned.
  - **The audit flags.** Two read-side flags come from those rows alone,
    `approval_fast_decision` (decided sooner than `min_review_seconds` after
    the request, or closer to another decision by the same author than that
    decision's `min_review_seconds`) and `approval_batch_oversized` (every
    request of a batch over `max_batch`). A decision with no author is
    compared only with its own request. A zero minimum does not flag two
    decisions that share a timestamp.
    They are open warnings in the attention projection. They select items for
    audit and refuse nothing.
- **Raising a level by judgement:** three requests, each with `idem_key`.
  `operation_level_criteria` names a `scope`, a `target` (the scope's current
  level plus one) and `items`, each a countable item with its bound:
  `verified_effects:<effect>` with `min`, `incorrect_acceptances` with `max`,
  `unknown_outcomes` with `max`, `stops_at_rest` with `min`. An item outside
  this vocabulary is `invalid_request`. It needs `operation-level` on the scope,
  enforced also without `--require-acl`, and is journalled as `level_criteria`
  with `items`, `digest` (the SHA-256 of the canonical criteria) and
  `declared_by`. `operation_level_judgement` names the criteria's `scope` and
  `digest` and a `verdict`, `met` or `not_met`; it is journalled as
  `level_judgement` with `criteria_seq`, `judge`, `independence:
  "unassessed"` and `evidence` (`from_seq`, `to_seq`), and refused
  `judge_is_actor` to the criteria's author and to the declarer or executor of
  anything the count reads. Under `--require-acl` it needs `operation-judge` on
  the scope. `operation_level_raise` names `scope`, `target`, `digest` and
  `judgement_seq`. The hub raises the scope one level, as `operation_level`
  with cause `judgement:<seq>`, `criteria_digest`, the `counts` it found and
  what it could not count (`uncounted`), only when the requester holds
  `operation-level` and is a person, the target is one level up, no scope
  containing it is stopped, the judgement is `met` for this criteria and
  inside the count's window, its judge is not an actor, and the count taken
  again now meets every item. The refusals are `not_permitted`,
  `not_a_person`, `not_one_level`, `above_ratified_cap` (criteria or a raise
  for a level above `A2`), `scope_stopped`, `judgement_missing`,
  `judge_is_actor` and `criteria_unmet`, plus `criteria_unknown` for a
  judgement; all are journalled as `operation_level_answered`.
  The count is computed from the ledger at each request, never stored, and
  reads only what happened after both the criteria's sequence and the scope's
  latest step down: operations closed by an independent `verified`
  verification, such operations later read `not_verified` by an independent
  verification, executors' `unknown` outcome reports and attempts past their
  intent's deadline while unverified, and stops of a containing scope at rest.
  A declarer's own verification and any outcome report never count as verified.
- **Triggers and their step down:** with `synapse hub --ladder on`, the hub records a trigger as an
  `operation_trigger` row (`scope`, `cause`, `target`, `shown_by`: the journal
  sequence of the record that shows it or 0, `by`, `lowered`, and
  `operation_id` or `stop_seq`) and each step down it causes as an
  `operation_level` row with cause `trigger:<seq>`, all in one SQLite
  transaction under the state actor's lock, so no approval is admitted and no
  attempt opened between them. The causes are `incorrect_acceptance` (an
  independent verification reads `not_verified` an operation an earlier one
  read `verified`; it lowers to `A1` every scope that contains the operation),
  `deadline_unverified` (the hub's watcher, at its tick every 15 seconds, finds
  an operation past its intent's deadline with an ended attempt and no
  independent verification; an executor's report of `confirmed_done` does not
  prevent it; it lowers to `A1` only that operation and its declaring agent,
  `agent:<declarer>`, and leaves the project and the installation),
  `stop_unsettled` (a stop still `stop requested` when
  `--stop-bound` seconds, 900 by default, have passed; it lowers the stopped
  scope) and `actor_request`. A scope already at the target gets the trigger
  row only. Each trigger is written once per operation or stop, also across a
  restart, and the watcher counts only deadlines and bounds that pass after it
  started, so a hub restored from a long journal writes no burst of old
  triggers. The watcher writes in a worker thread, off the serving loop, while
  it holds the state actor's lock. Without `--ladder` the hub records none of
  these. A step down restarts the count of a raise (it starts after the
  scope's latest step down).
- **An actor's own step down:** `operation_level_lower` names a `scope`, a
  `level` below the scope's current one, a `reason` and `idem_key`. An actor
  of the scope (the declarer or an executor of an operation it contains) may
  always ask; the hub records an `actor_request` trigger with its step down
  and answers `lowered`. Any other sender is `not_an_actor`, a level that is
  not lower `not_lower`; both are journalled as `operation_level_answered`.
  `invalid_request` and `no_journal` are not journalled. Under `--require-acl`
  the gate asks for `operation-stop` on the scope.
- **The ladder option:** with `synapse hub --ladder on` an automated approval
  of an intent whose operation is at `A1` is refused at admission as "approval
  gate: an automated approval needs level A2 or above (scope S is at A1)",
  naming the narrowest scope at `A1`, and the refusal is checked again under the
  state actor's lock when the note is journalled, so a trigger committed in
  between refuses it too. At `operation_attempt` time, the hub also refuses
  (`approver_unauthorised`) to open an attempt on an automated approval while
  any containing scope stands at `A1`, closing approvals recorded before
  declaration or before `--ladder on` was enabled. A person's approval is not
  affected. Without the option (the default) no approval is refused for its
  level, the hub records no trigger of its own, and the rule that no automated
  approval follows a trigger is not enforced; an actor's own step down is
  available either way.
- **Operation state:** `operation_state` names `task_id` and `operation_id` and
  reads that operation's attempts; with `with_intent: true` also the text of its
  intent. It is answered only to an identity holding `operation-read`,
  `operation-evidence` or `operation-seal` on the task, which the handler
  enforces also on a hub without an ACL policy; anyone else is refused
  `not_authorised` and learns nothing. An operation not declared on the named
  task is `unknown_operation`, a malformed request `invalid_request`. Nothing
  is journalled.
- **Operation settlement:** three requests judge and keep the result of an
  attempt, each with `idem_key` (1 to 256 characters), and a fourth one reads.
  Their fields are closed sets; a missing or another field is `invalid_request`.
  - `operation_admission`: `task_id`, `operation_id`, `attempt_id`,
    `observation_seq`, `admission_index`, `parent_generation`, `verdict`
    (`admitted` or `refused`), `reason` (one lower-case word for `refused`, the
    empty text for `admitted`), `evidence_bundle_sha256`, `statement_sha256`.
  - `operation_custody`: `task_id`, `operation_id`, `attempt_id`,
    `admission_sha256`, `candidate_id`, `custody_id`, `manifest_sha256`,
    `request_sha256`.
  - `operation_custody_withdrawal`: `task_id`, `operation_id`, `attempt_id`,
    `admission_sha256` and a `reason` of 1 to 512 characters.
  - `operation_settlement`: `operation_id` and `attempt_id`, without `idem_key`.

  All four are answered with `operation_settlement_result`: `request`, `answer`,
  `operation_id`, `attempt_id`, `seq` (0 without a row), `request_key`,
  `live.replayed`, and a sentence in `payload`. A recorded admission or custody
  also carries `admission_sha256`. `answer` is `recorded`, `already_recorded`,
  `status`, or a refusal: `invalid_request` (both ids are then empty),
  `no_journal`, `unauthenticated`, `not_authorised`, `actor_forbidden`,
  `unknown_operation`, `unknown_attempt`, `attempt_not_ended`,
  `attempt_end_unnamed`, `stale_state`, `observation_not_decisive`,
  `redundant_verdict`, `correction_limit_reached`, `no_admitted_row`,
  `admission_digest_mismatch`, `custody_already_recorded` or
  `no_retained_custody`. The writing requests need a credential that proves the name of
  the caller (a token that names the seat, or a signed registration of an enrolled
  key) and `operation-admit` or `operation-custody` on the task, which the handler enforces
  also without `--require-acl`; an actor of the operation is always refused. Only
  a request that adds a row stores its answer. A refusal journals nothing, and the
  same request is decided again. `operation_settlement` is answered to the readers
  of `operation_state` with `attempt_state`, `eligible`, `reason`,
  `intent_sha256`, `observation_seq`, `observation_disposition`,
  `admission_index` (what the next admission has to name), `admission_sha256`,
  `custody_disposition` and `parent_generation`. The hub opens neither the
  evidence bundle nor the statement. When a contradiction is refused with
  `record_limit`, the hub journals one `operation_fail_closed` row for the attempt,
  which is never eligible afterwards. See the
  [settlement contract](coordination-settlement.md).
- **Fleet planning input:** `entitlement_advert` records one owner's redacted
  pool advertisement as an audit-only journal row after the proven-sender,
  `entitlement-advertise` ACL and durable-journal gates. It is never broadcast.
- **Verdict records:** `ledger_progress` notes of kind `evidence`, `verdict` and
  `correction` are validated and authorised before they are appended. The hub
  journals `verdict_stale` when a correction stales a verdict,
  `verdict_record_refused` for a refused record or gated approval (never its
  body), and `verdict_gate_bypass` for an approval admitted while the gate is off;
  see [Verdicts and corrections](verdicts.md).
- **Shared-pool reservations:** `spend_request` is a peer hub's request to
  a pool owner hub. It carries `spend_action` (`reserve`, `settle`, `query` or
  `status`) and a `spend` document. `status` with `{"pool_id": ID}` reads that
  pool's bound, settled, outstanding and headroom amounts, its epoch, revision,
  unit and window, and the reading time; the owner answers it only when the
  caller is a grantee hub of the pool, leaves out other callers' reservations,
  and gives everyone else the same `{"found": false}`. The reading holds
  nothing. An owner hub older than this action refuses it as malformed.
  - The owner answers only a peer its multi-hub serving policy authorises, and
    only with `--spend-ledger`.
  - It decides in its owner-only ledger, never in the replicated journal.
  - A `reserve` for an unknown pool or a pool that does not grant the caller,
    and a `settle` of a reservation the caller does not hold, are refused
    without writing anything to that ledger. So are both actions sent to a hub
    that does not own the pool.
- **Guard evidence:** `guard_denial` admits one content-minimized native
  file-guard refusal; `guard_denial_recorded` acknowledges its durable sequence.
- **Native message records:** `native_message_record` stores the record of a
  message that travelled over a vendor's own channel; `native_message_recorded`
  or `native_message_rejected` answers it. Nothing is delivered. See
  [Native message records](#native-message-records-wire-version-7).
  The authenticated durable contract is defined below.

### Exact history selection

`history_request` accepts optional `history_client_msg_id` and `history_target`
string selectors. The hub applies exact matches before `limit`; an empty or
non-string selector returns no matches, never the full history. Ordinary recall
ACL checks still apply. For example, setup verification requests its canary's
client message ID and recipient with `limit: 1`, without transferring unrelated
history or increasing the client's receive budget. The response remains a
`history_snapshot` with a `history` list. A missing or evicted message produces
an empty list and cannot prove replay. Older hubs may ignore these additive
selectors; consumers must validate the returned message identity and recipient.

### Canonical claim-path identity

A `claim` may carry the additive `path_identity` object below. It does not bump
the wire version because it is optional, is omitted by legacy clients, and is
ignored by clients that only render the ordinary `worktree` and `paths` fields.

```json
{
  "version": 1,
  "worktree_path": "/canonical/repository",
  "worktree_object_id": "device:object:generation",
  "filesystem_namespace": "sha256:opaque-host-namespace",
  "case_sensitive": true,
  "paths": [
    {
      "git_path": "src/auth.py",
      "filesystem_path": "src/auth.py",
      "object_id": "device:object:generation",
      "object_scope": ""
    }
  ]
}
```

Each nested row aligns one-to-one with the claim's display `paths` and is
client-derived from the local Git index and filesystem. Comparison strings are
repository-relative Unicode NFC; case folding occurs only for an insensitive
worktree. Device/object values are compared only when both identities carry the
same opaque filesystem namespace and worktree-root object key; this prevents
coincident inode values on different hosts from aliasing. Where the filesystem
reports an inode generation (Linux `FS_IOC_GETVERSION`), the key carries it as a
third part; an inode number is reused after a file is removed, and the generation
keeps a later file on that inode from looking like the claimed one, while hard
links still share one key. Without a generation the key is `device:object`.
Empty object ids mean the path does not yet exist. The optional `object_scope` is empty or absent for
the whole object and otherwise carries a canonical semantic descendant. A whole
object conflicts with every descendant, declaration ancestry conflicts, and
sibling declarations remain independent across hard-link aliases. Object
comparison is conflict-only: it can deny a competing hard-link claim, but cannot
widen edit authorization or auto-release because inode identity is not a
historical capability. The hub rejects an unsupported version, malformed values,
or any row that does not match its display path before changing state. It then
persists and replays the field in claim, handoff, journal, causality, conflict,
yield, and staged-check projections; Git-hook release matching can consume it
client-side. The hub never trusts the identity as authorization and never uses it
to access a local path.

When only one side supplies the field, the hub projects the legacy display
under the supplied filesystem policy. Two claims without the field retain the
version-2 literal-path behaviour. This supports rolling upgrades but means a
fleet closes every alias gap only after all Git-aware claim producers upgrade.

### Session nonce

Every `welcome` also carries `session_nonce`: 24 random URL-safe characters,
new for each connection and never reused after it closes. A connection that
registered with a verified identity signature (an operator-enrolled key, or
the key pinned to its name on first use) is recorded with that key. The nonce
and the recorded key are the basis for signing a connection's later frames;
older clients ignore the field.

### Signed frames

A hub started with `--require-signed-frames` adds `"frame_signatures":
"required"` to every `welcome`. Every frame a client sends after its
registration must then carry a `frame_signature` object:

| Field | Value |
| --- | --- |
| `version` | `1` |
| `algorithm` | `"ed25519"` |
| `key_id` | the identity key that proved the connection at registration |
| `hub_id` | the `hub_id` of the welcome |
| `session_nonce` | the `session_nonce` of the welcome |
| `seq` | an integer from `1`, greater than every earlier signed frame on the connection |
| `value` | the standard base64 Ed25519 signature |

The signature covers `synapse-channel:frame-signature:v1` and a NUL byte,
followed by the RFC 8785 canonical JSON of the whole frame with only
`frame_signature.value` left out. Integers must stay within ±(2**53 − 1).
The registration frame keeps its registration `signature` and carries no
`frame_signature`. A refusal is an `error` whose `verification_result` names
the reason; [per-message authentication](per-message-authentication.md#per-connection-identity-signatures-require-signed-frames)
lists them, and `tests/fixtures/frame_signature_vectors.json` holds shared
vectors that every signing client must reproduce. A hub without the flag adds
no such field, and clients send it unchanged frames.

### Fenced renewal of a live claim

Supporting hubs advertise a 32-character `lock_renewal_session` in `welcome`.
It stays fixed for that running hub and changes after a restart. Clients must
check support before using guarded renewal and stop supervision when the session
changes. Older hubs remain usable for ordinary claims; they cannot supervise a
long-running `lock` command.

A `claim` carrying positive integer `renew_epoch` and nonempty `renewal_id`
extends only the authenticated owner's existing, unexpired claim at that epoch.
It cannot acquire an absent claim, replace ownership or change scope or metadata.
It must repeat the original `paths`, so the normal per-path ACL checks still
apply. Omitting or altering a file scope is refused without extending the lease.
The current fencing epoch is retained by guarded renewal. A separate
`ownership_epoch` anchors continuous ownership across ordinary same-owner claims
with the exact same scope. Release, expiry, handoff or scope change starts a new
anchor. It is persisted and included in grants and state snapshots; a supervisor
can reconcile a child's real renewal without trusting an epoch-cache entry.
Guarded renewal accepts the current epoch or that continuous ownership anchor.
Supervised acquisition sets `local_renewal: true`. A non-owning hub refuses that
request or any guarded renewal before forwarding; connect directly to the owning
hub. A relay's welcome cannot qualify another peer's renewal/session support.
This acquisition requires an unclaimed task, including when another running
command uses the same authenticated identity. Ordinary same-owner claims still
renew a live claim; they cannot serve as a second supervised command's entry.
Each acquisition uses a fresh `idem_key`; grant and denial replies echo it as
`claim_request_id`. The command accepts only its own correlated verdict, never
a replayed grant or another operation's same-owner broadcast.
Grants carry `lease_duration_seconds` and echo
`renewal_id`; refusals echo the same id with reason `RENEWAL_REFUSED`. Durability
and atomic operation receipts follow the normal claim path. Clients correlate
sender, hub, task, owner and renewal id, and never retry an uncertain mutation as
a fresh claim. Lease renewal is coordination, not resource-side fencing.

### Durable claim-denial evidence

When a hub has a durable event journal, every refusal made by its authoritative
local claim application appends a `claim_denial` event with `durable=true`.
This includes a forwarded claim that the owning hub applies locally. For a
direct client, the append completes before the private `claim_denied` reply is
emitted. The reply carries the same stable
`reason_code`: `TASK_ID_REQUIRED`, `PATH_IDENTITY_INVALID`, `LEASE_LIVE`,
`SCOPE_CONFLICT`, `QUOTA_EXCEEDED`, or the conservative fallback
`CLAIM_DENIED`.

The evidence row is deliberately content-minimized. It contains the bounded
claimant identity plus its full digest, decision and reason, path count, and SHA-256 correlations for
the task id and declared scope. It never stores the request note, raw task id,
raw worktree or paths, Git metadata, message bodies, prompts, or file contents.
The event is audit-only during restart replay: it survives restart but cannot
create or alter a lease.

### Authenticated guard-denial evidence

A provider file-claim hook that denies a native mutation may open a separate,
token-authenticated connection and send `guard_denial`. The shipped reporter
reuses the same bounded, digest-only `claim-hook/<owner>-<slot>` connection name
as its authoritative state query, so it does not create a second unbounded
identity namespace. The hub accepts the verb only when both connect
authentication and a durable journal are configured. An open hub has no
credential principal to attest, and a journal-free hub cannot meet the
durability contract, so either posture returns
`error_code: guard_evidence_unavailable` without recording anything.

The request carries only a closed provider name, a closed `reason_code`, a
bounded `path_count`, and lowercase SHA-256 values named `actor_sha256`,
`call_sha256`, and `scope_sha256`. The allowed denial reasons are
`GUARD_NO_CLAIM`, `GUARD_NOT_EDITABLE`, `GUARD_OWNERSHIP_AMBIGUOUS`,
`GUARD_STATE_UNREACHABLE`, and `GUARD_TARGET_INVALID`. The frame's `payload` is
empty. Raw actor/session/tool identifiers, paths, worktrees, branches, prompts,
message bodies, and file contents are never sent by the shipped reporter and
therefore never enter this audit row.

Those client digests are correlation metadata, not authenticated identity. The
record's provenance is the server-derived connect-token principal on the bound
socket; the hub stores only its SHA-256 digest plus a digest of the recorder
name. Rotating an asserted sender name cannot rotate this credential bucket.
With `--require-acl`, the sender also needs the `evidence` permission on target
`evidence:guard-denial`.

An accepted request appends `guard_denial` with full durability before returning
`guard_denial_recorded {audit_seq, call_sha256, reason_code}`. The verb supports
the ordinary durable `idem_key` contract, so reconnect retries replay the first
acknowledgement instead of appending a second denial. A fixed per-credential
sliding window (100 events and 256 KiB per 60 seconds) rejects excess evidence
before journal growth. Evidence reporting is supplemental and fail-closed: if
the second connection or append fails, the original tool call remains denied.
During restart replay the row is audit-only and cannot create or change a claim.

An `advertise` message may include `contracts`, either as a list of contract
objects or as a task-class keyed mapping. The hub normalizes valid entries into
the manifest shape:

- `task_class`: the routing class the contract describes.
- `input_schema` and `output_schema`: JSON-object mappings, usually JSON Schema
  fragments, describing accepted input and produced output.
- `preconditions` and `postconditions`: optional lists of declarative checks.

Malformed contract entries are ignored rather than rejecting the advertisement.
Capability contracts are discovery metadata for routing, dashboards, A2A Agent
Card metadata, and human review; they do not execute checks, authorize callers,
or certify external conformance. A signed advertisement may also carry
`manifest_digest` and a `signature` envelope containing version, algorithm, key id,
sequence, signing/expiry timestamps, card digest, and signature value. Both fields
are additive: unsigned clients retain their legacy outbound shape, while projected
cards expose `project`, `manifest_digest`, `signature`, and `verification`.

An `advertise` message may also carry the additive `persist`, `dispatchable`,
and `agent` fields. With `persist: true` the card becomes a persistent dispatch
registration: it survives the sender's disconnect and expires only when not
refreshed within 24 hours, so automated dispatch can discover a project seat
across reconnects. This registration is retained in the hub process, not
journalled across hub restart; it must be advertised again after restart.
`dispatchable` (boolean, default `true`) opts the
registration in or out of automated dispatch. `agent` names the identity the
card belongs to; the hub honours it only when it equals the connection name or
the connection is that identity's `-rx` sidecar (a wake listener registering
its seat). Persistent registration requires a project-scoped seat identity
(`<project>/<seat>`); non-boolean flags, a foreign `agent`, or an unscoped
identity are refused with a private `error`. Projected cards in
`capability_advertised` and `manifest_snapshot` carry the additive
`persistent`/`dispatchable` keys, merged onto the agent's single manifest
entry; legacy consumers ignore them.

A `ledger_task` may carry the additive `project` string (a namespace scope for
the task; absent means unscoped) and the additive `default_project` string. The
hub uses `default_project` only when `project` is empty and the task is created.
A re-declaration with an empty `project` keeps the existing scope and ignores
`default_project`. An older hub ignores the unknown field, so the task stays
unscoped. Both `ledger_task` and `ledger_task_update` may carry the additive
`expected_version` integer — a compare-and-set guard refused with a private
`error` unless the task's current monotonic `version` matches (an absent task
counts as version `0`). `ledger_task_update` may also carry `project` to set
the initial scope on a previously unscoped task. If the task has no project,
an empty or whitespace-only `project` leaves it unscoped. The hub applies
the other edits and increments the version once. For a scoped task,
omit `project` to edit the task without changing its scope. Sending a blank
value rejects the entire update, including any status or owner change.

Task `project` scope is **set once** and **must agree with its namespace**:

- Once a task holds a non-empty `project`, both `ledger_task` and
  `ledger_task_update` refuse changing or clearing it with a private `error`
  (`project conflict`), leaving the task unchanged.
- Every admission that sets `project` (`ledger_task` and `ledger_task_update`)
  refuses a namespaced task id `P/...` unless `project == P` (with non-empty
  prefix and suffix), and refuses scoping a bare task id (no `/`) unless the
  sender's identity is `P/seat` with `P == project` (a bare sender cannot scope
  a bare task id explicitly or via `default_project`).
- Journal replay never refuses historical records. When a historical record's
  namespaced task id disagrees with its `project` field, readers
  (`scoped_owner` / notifications / pending assignments, ready-task dispatch,
  compute-credit eligibility, and owned-work indexing) fail closed and grant
  the record no wake, dispatch, or compute-pool effect in that project.

Every accepted mutation increments `version`; task projections in
`ledger_task_posted`, `ledger_task_updated`, and `board_snapshot` carry
`project` and `version`. A non-integer `expected_version` (booleans included)
is refused as malformed.

If journalling a `ledger_task`, `ledger_task_update`, or `ledger_progress`
write fails, the hub sends only the requesting connection a private `error`:
`Task '<task_id>' was not journalled; mutation rolled back.` or
`Progress note was not journalled; mutation rolled back.` Storage diagnostics
stay in server logs. No task/progress candidate, event, or durable idempotency
result is published. The connection remains usable; once storage recovers, the
caller can retry the same `idem_key`. An accepted keyed retry is committed once
and subsequent replays return its original result privately. Clients and
dashboards must keep the prior board state when receiving this refusal.

Both task write verbs may also carry additive `causal_parent` metadata with
exactly `hub_id` (non-empty, at most 512 UTF-8 bytes), positive integer `seq`,
and lowercase SHA-256 `event_fingerprint`. The hub validates and journals this
reference outside the task snapshot, so `ledger_task_posted`,
`ledger_task_updated`, and the local board retain their compatible task shape.
The observed multi-hub fold accepts the parent edge only when the named complete
event exists, its content-bound fingerprint matches, and it concerns the same
task. Missing or mismatched references suppress nothing. A parent proves one
recorded observation edge; absence of an edge does not prove concurrency.

Malformed parent documents are refused before a task or durable operation is
created. Only deliberately authored validation reasons reach the requesting
connection, prefixed with `Malformed frame:` and a space. An unexpected parser fault
instead returns the private `error` sentence
`Causal parent validation failed; task was not changed.`; its traceback stays
in the hub log. No refusal is broadcast or changes the board. The connection
remains usable, and a corrected request may reuse the same `idem_key`.
Clients and dashboards retain the prior task until an accepted write arrives.

## Hub → agent

- **Session:** `welcome`, `presence_update`, `name_conflict`, `auth_denied`,
  `error`, `system`.
- **Claims and leases:** `claim_granted` / `claim_denied`,
  `release_granted` / `release_denied`, `task_updated`,
  `handoff_granted` / `handoff_denied`, `checkpoint_saved` / `checkpoint_denied`,
  `wait_granted` / `wait_denied`.
- **Resources:** `resource_offered`.
- **Shared blackboard:** `ledger_task_posted`, `ledger_task_updated`,
  `ledger_progress_posted`, `board_snapshot`.
- **Capabilities:** `capability_advertised`, `manifest_snapshot`.
- **Queries:** `state_snapshot`, `who_snapshot`, `history_snapshot`,
  `resume_snapshot`.
- **Operational warnings:** `recipient_liveness_warning`,
  `dark_seat_alert`, `dead_letter_escalation`, `dead_letter_forwarding`.
- **Governed operator recovery:** `identity_pin_reclaim_result` is the private
  applied/refused verdict for an `identity_pin_reclaim` request.
  `mailbox_handover_result` answers a `mailbox_handover` with `status`
  (`applied`, `already_applied` or `refused`), `reason` (`invalid_request`,
  `no_journal`, `not_authorised`, `nothing_pending` or `forward_refused`),
  `mailbox`, `successor`, `through_seq`, `forwarded` and `remaining`, which is
  true when more pending mail lies beyond the covered sequence.
  `operation_record_result` answers an `operation_record` with `status`
  (`accepted` or `refused`), `reason` (`invalid_request`, `no_journal`,
  `not_claim_holder`, `stale_epoch`, `duplicate_operation`, `not_authorised`,
  `unknown_operation`, `task_mismatch`, `operation_mismatch`,
  `verifier_mismatch`, `record_limit`, `attempt_unknown`, `attempt_ended`,
  `seal_not_observed`, `stop_unknown`, `readback_mismatch`, `readback_closed`
  or `attempt_open`), the journal `seq` when accepted, and the request's
  `record`, `task_id`, `operation_id` and `request_id`.
  `operation_attempt_result` answers an `operation_attempt` with `answer`, the
  sentence in `payload`, the journal `seq`, `attempt_id` (32 lower-case
  hexadecimal characters, or empty), `approval_seq`, `intent_sha256`,
  `hub_time`, `task_id`, `operation_id` and `request_key`; these are the stored
  answer. Beside them `live` holds `attempt_state` (`none`, `open`, `applied`,
  `sealed`, `ended`, `reconciled` or `closed`) and `replayed`, computed when the
  frame is sent.
  `operation_state_result` answers an `operation_state` with `status`
  (`accepted` or `refused`), `reason` (`invalid_request`, `not_authorised` or
  `unknown_operation`), the sentence in `payload`, and the request's `task_id`,
  `operation_id` and `request_id`; when accepted, `closed`, the declared
  `effect`, its `effect_target` and the `intent_sha256` the hub holds (empty
  without an intent), `attempts`, one
  object per attempt with `attempt_id`, `executor`, `state` (`open`,
  `applied`, `sealed`, `ended`, `reconciled` or `closed`), the `approval_seq`
  it consumed and `ended`, whether a row ended the attempt itself, which `closed`
  leaves open; `approval`: the latest approval note about the intent with `seq`,
  `state` (`requested`, `approved` or `rejected`), `author` and `reason` (`null`
  when the journal does not give the note back), or `null` without a note;
  and `stopped_by`: the
  narrowest stopped scope that contains the operation as `scope` and `seq`,
  with that stop's computed `state`, `profile`, `profile_says`, `blocking` and
  `counts`, or `null`; and `level`: the operation's `level` with the
  `line_scope` and `line_seq` of its latest level record, or `null` for both. An
  answer to `with_intent` also carries `intent_json`, the RFC 8785 text of the
  intent whose SHA-256 is `intent_sha256`, and `intent_refusal`, empty when the
  text is given, else `no_intent`, `row_unreadable` or `digest_mismatch`.
  `operation_level_result` answers an `operation_level` with `answer`, the
  sentence in `payload`, `scope`, `level`, `from`, `epoch`, the journal `seq`
  of the answer's row, `hub_time` and `request_key`, with `live.replayed`.
  It also answers `operation_level_criteria`, `operation_level_judgement` and
  `operation_level_raise`, with `request` (`criteria`, `judgement` or `raise`),
  `answer`, the sentence in `payload`, `scope`, the journal `seq`, `hub_time` and
  `request_key`, with `live.replayed`; a kept request adds `record`, the row it
  journalled.
  `operation_stop_result` answers an `operation_stop` or `operation_resume`
  with `request` (`stop` or `resume`), `answer`, the sentence in `payload`,
  `scope`, the journal `seq` of the answer's row, `hub_time` and
  `request_key`; a recorded stop adds `state` (`stop requested`, or `at rest`
  when it listed nothing), `epoch`, `listed` (each with
  `operation_id`, `attempt_id`, `task_id` and `executor`) and, on a hub without
  an access file, `warning`; a resume adds `lifts_seq` and `resumed_from`;
  `already_stopped` adds `standing_seq`, `epoch`, `state` and the standing
  stop's still-open `listed` attempts; `actor_of_scope` adds `standing_seq`; a
  resume carries its `case`. These are the stored answer. Beside them `live` holds
  `replayed`, computed when the frame is sent.
  `identity_enroll_result` and `identity_revoke_result` are the verdicts for
  `identity_enroll` and `identity_revoke`. `entitlement_advert_result` is the
  private verdict for `entitlement_advert`. `spend_result` is the private
  answer to `spend_request`. Every refusal is the same `not-admitted` shape, and a
  `query` returns a stored answer without creating anything.

A `claim_granted` notification can be a broadcast about another agent's task.
Before treating it as confirmation of a claim, match both `task_id` and `owner`
to the request and require the hub sender. A dependent `wait_request` sent after
an unrelated notification can arrive before the intended claim; the hub then
correctly returns `wait_denied` because that task is not yet held.

A `dark_seat_alert` is a default-on hub broadcast for an identity that owns an
unexpired claim or is the `suggested_owner` of a non-terminal board task but has
no fresh exact-identity `-rx` waiter. The condition must persist for 30 seconds;
the hub then emits one alert per continuous episode with sorted `claims` and
`tasks`, `missing_for_seconds`, and an explicit permanent-arm `remedy`. Re-arming
the waiter or ending all owned work clears the episode, so a later regression can
alert again. This is an operator warning: it neither releases work nor changes
claim or blackboard authority.

The envelope builders and the message-type constants live in
`synapse_channel.core.protocol`; the working agreement is in the repository's
`TEAM_PROTOCOL.md`.

## Handler exception boundary

Malformed JSON, non-object JSON, invalid routing fields, and handler-specific
validation failures receive a typed `error` or refusal frame whenever the
connection can still be addressed. The connection remains usable. A normal
transport disconnect is also expected and is handled without escalating it as a
hub failure. Expected persistence and wire failures are caught at their owning
handler boundary, where the operation can be refused or rolled back without
leaving a false success state.

Unexpected handler exceptions are different: the hub cannot know whether a
custom or newly extended handler partially mutated state before it failed. It
therefore does not broadly catch and continue after such an exception. The
exception propagates to the WebSocket server, which closes the affected
connection (normally with code `1011`), while lifecycle cleanup always
unregisters the socket in a `finally` block. A newly identified recoverable
exception class must be handled locally by its owning handler and accompanied by
evidence that the refusal or rollback leaves no partial state.

## Governed identity-pin reclaim

The request carries `pin_name`, `expected_key_id`, a non-empty `reason`, and an
optional boolean `break_glass`. The requesting socket is already bound to the
envelope `sender`; the hub additionally requires that sender to have proved a
TOFU pin or an operator-managed identity bundle and to hold the ACL permission
`identity-pin-reclaim` on target kind `agent` for `pin_name`. This grant is
always checked by the handler, even when the general ACL compatibility switch
is off. A durable event journal is mandatory.

Without `break_glass`, the target must have no live socket and any opt-in name
ownership lease must have lapsed under the hub's configured offline TTL. With
`break_glass: true`, the same ACL-authorised, exact-key request may revoke the
live socket and lease. The hub write-ahead records an `approved` audit event,
compare-and-swap removes only a pin still matching `expected_key_id`, then
records `applied`; a storage failure or race records `not_applied` and leaves no
false success verdict. An applied action is also broadcast as a body-free
`system` notice. Public key material and replacement key material never enter
the audit or the wire request.

The result carries `applied`, `pin_name`, `expected_key_id`, `break_glass`, an
actionable `payload`, and the applied `audit_seq` when successful. Reclaim only
removes the old binding: the next valid registration proof may establish a new
first-use pin. Because the verb is explicit operator control rather than an
automatically emitted compatibility feature, an older hub simply refuses the
unknown request; clients never send it during ordinary connect or messaging.

Persistence refusals carry `applied: false` and the authored payload
`could not persist the reclaimed pin table`. Enrolment, rotation and revocation
use `could not persist the enrolment store` in their private typed results.
The matching `not_applied` audit uses that same text and links to `approved_seq`;
the result's `audit_seq` refers to the approval, not an applied event.
Exception text and tracebacks remain in server logs. Original authority and
live holders survive, no applied notice is broadcast, and the connection
remains usable. Repair storage before sending a fresh governed request;
repeating an applied change does not apply it again. These verbs have no
idempotency-key replay contract. Dashboard receipts preserve each approval,
refusal and application as distinct events.

## Directed delivery and the mailbox

A `chat` addressed to a `target` — one name, a `project/*` group glob, or a
`project/role` a holder answers to — uses the compatibility broadcast flow by
default, so each client filters for the messages meant for it. With
`--private-directed-messages` (forced by `--team-secure`), the hub instead sends
the frame only to recipients, their `-rx` sidecars, and identities holding the
ACL `observe` grant. The durable journal and configured relay log still retain
the message for audit and replay.

The `welcome` frame advertises `private_directed_messages`. A value of
`true` confirms that the hub restricts live directed fan-out to its
recipient audience. The allowance notifier requires this field before
routing private account notices.

**Immediate receipts.** A `chat` sent with `receipt_requested: true` gets a private
`delivery_receipt` back: `delivered: true` with `recipients` when a consume-live
recipient or its waiter completed a write, or `delivered: false` when none did. A directed
message that matched no live connection is a *dead letter*. A configured journal
retains its chat event; the dead-letter target count itself is bounded process
state. A feed mirror depends on its separate configuration. Journal-backed hubs also include a
stable `receipt_notification_id`. A transport retry may repeat the same id; senders
deduplicate on it rather than interpreting duplicate frames as new outcomes.

**Reconnect replay (the mailbox).** A client that missed directed messages while
offline can ask for them on reconnect. On its *registration* heartbeat it sets:

- `mailbox: true` — request a replay of the directed backlog.
- `since_seq` — the last durable journal `seq` it has already processed; the hub
  advances that identity's receiver watermark and replays only chat after it. A
  missing or malformed value degrades to `0` (the whole retained window). Mail
  addressed to a role the connection holds is replayed from the role's mailbox
  instead (see **Role mailboxes** below), however far back it lies.
- `mailbox_cursor` — `"absent"` when the waiter has no cursor file, sent
  without `since_seq`. The hub does not replay that identity's personal
  history. It anchors at the journal tip (`0` when there is no journal) and
  sends one system frame, payload `mailbox cursor anchored`, with
  `mailbox_anchor` set to that tip and `mailbox_pending_before` set to the
  pending count for the identity read before the watermark advances. Role mail
  is still replayed. An older hub ignores `mailbox_cursor`. With no `since_seq`
  it replays from `0` and sends no anchor frame.
- `mailbox_for` (optional) — the identity whose backlog to replay, when it differs
  from the connection name. A wake-listener connects under a receive-only `-rx` name
  but waits on its bare identity, so it names that identity here; absent or blank,
  the hub replays for the connection name. Roles are always read from the connection.

The hub re-sends each missed directed message as an ordinary `chat` frame marked
`replayed: true` and stamped with its durable `seq`. A client dedups on `seq`, not
`msg_id` — the per-hub `msg_id` counter resets on restart while `seq` is monotonic
within the preserved journal. Replacing the database is not continuity of that
journal generation; retention still bounds replay.
Broadcasts are never replayed, and a hub with no durable journal replays nothing.

**Receiver watermark and pending count.** A mailbox client sends `ack` for every
live or replayed chat admitted by its `mailbox_advance` gate. The frame carries
the durable `seq` and may carry `mailbox_for` so an `identity-rx` sidecar advances
the bare identity, not its connection name. The hub validates that the stored
chat was directed to that logical identity before advancing, and journals the
monotonic cursor as `mailbox_watermark`. A registration `since_seq` advances the
same cursor after the existing mailbox-identity authorisation check.

The additive `who_snapshot.mailbox_pending` field is a per-identity integer map
when the hub has a durable journal, or JSON `null` when the projection is
unavailable. A count is the matching directed chats after the receiver watermark;
it is what `synapse who`, `synapse status`, and `synapse doctor` render as
`N undelivered messages pending for <identity>`. This is deliberately a mailbox
transport fact: it does **not** claim that a model read, understood, or acted on
the message. The hub bounds this projection to 512 recently touched identities;
that cache bound does not delete journal events. The default `synapse who`
presentation independently shows the 20 largest positive counts plus complete
totals, while `--all-mailbox-pending` expands the retained map. Older clients
ignore the WHO field; older hubs ignore the additive ACK identity and keep their
receipt-only ACK behaviour.

**Role mailboxes.** Mail addressed to a role (`project/role`) is pending once,
in the role's own mailbox `role:<project>/<role>`, not at each holder. A chat
is pending in a personal mailbox when a target part matches the name or its
bare project, and in a role mailbox when a target part matches the role (as a
case-sensitive glob, exactly as `is_recipient` matches a bound role); a chat
that matches both is pending in both, so no directed chat leaves every
mailbox. A holder's `ack` advances its personal watermark when the chat matches
its name or project, and the watermark of each role it holds that the chat
matches, each journalled as `mailbox_watermark` with source `ack` and identity
`role:<project>/<role>` for a role. A registration `since_seq` advances only the
personal watermark: a cursor does not prove the connection held the role when
earlier role mail arrived. On a mailbox registration the hub replays the
personal backlog after `since_seq` plus, for each held role, the chats after
the role's watermark (at most 1000 per role), merged by `seq` without
duplicates. A role gets its mailbox once a connection binds it; until then a
target naming it is counted under that plain name, as before, and a new role
mailbox starts at that plain name's watermark. With a journal, a registration
whose accepted role set differs from the connection's last journalled one is
recorded as a `role_binding` event (`identity`, sorted `roles`); a repeat of the
same set and a first empty set write nothing. A restarted hub learns its role
mailboxes from these events, and `synapse mailbox orphans` shows the roles a
quiet name last bound. A binding records what the hub accepted; it grants
nothing. A name equal to a bound role
counts as the role. Names starting with `role:` are reserved
(any case), so a registration under one is refused with 4009. Live agent
identifiers must also match the strict ASCII grammar (1–256 characters, one
segment `[A-Za-z0-9][A-Za-z0-9._-]*` or one namespace-qualified pair
`<project>/<seat>`, and not the bare broadcast word `all`; the dashboard's
operator relay identity `operator:<sender>`, whose `<sender>` meets the same
grammar, is also accepted); non-reserved names
outside that grammar — including Unicode homoglyphs, zero-width or bidirectional
controls, whitespace, globs, and control characters — receive `name_conflict`
and close with code `4009` (`invalid identity`) before authentication or pinning,
while historical journal replay continues to load pre-existing rows verbatim.
Private channel identifiers follow the same bounded ASCII segment grammar (1–200
characters, allowing `:` and `/` separators), and declared roles require two or
more slash-separated ASCII segments (such as `<project>/<role>` or
`<project>/role/<name>`, 1–256 characters; role-grant subjects allow an exact
valid sender or `<project>/*`). WHO lists role
mailboxes under their keys in `mailbox_pending`; role mailboxes share the
512-mailbox bound, and a role that leaves it keeps its watermark (up to 4096
such roles), so its holders are not sent mail that was already acknowledged.

**Chat retry identity.** Chat delivery is **at least once**, and the hub does not
consume `idem_key` for chat. A sender that may retry across reconnects supplies an
optional printable `client_msg_id` of at most 256 UTF-8 bytes. The hub echoes the
normalised value on live delivery, bounded history, the durable chat row, mailbox
replay, immediate / deferred receipt frames, and the durable receipt ledger.

Once a copy from a directly connected sender reaches a live recipient (or a peer
hub's forward outbox), the hub remembers its `(sender, client_msg_id)` with a
digest of the chat's content. That memory lasts up to 24 hours and 4096 pairs and
lives only in the hub process.

- **Same pair, same content:** a retry is not stored, journalled or delivered
  again. The sender receives a `system` frame with `duplicate: true`,
  `client_msg_id`, and the first copy's `msg_id`, plus `seq`, `channel` or
  `forward_id` when the first copy had one. The first copy's delivery receipt, if
  requested, stands.
- **Same pair, different content:** the chat is refused with an `error`.
- **A chat that reached nobody:** it is not remembered, so resending it is a
  redelivery attempt and is routed again.
- **After a restart, outside the retention, or by other paths:** copies are still
  possible, so receivers should keep deduplicating on `(sender, client_msg_id)`.
- **Invalid or missing `client_msg_id`:** plain at-least-once behaviour.
- Chats a peer hub forwards are deduplicated by their `forward_id` instead.
- The hub never treats this caller-chosen identity as authentication or
  authorization.

**Durable ingress quotas.** Optional per-principal sliding-window bounds cap how
many chat events and serialized chat-frame bytes a server-derived quota principal may have
*accepted* inside a window. The hub charges the connect-token fingerprint (or the
open-host bucket), not the free-form sender name, so name rotation cannot multiply
the budget. A refusal is an `error` frame
(`Durable ingress quota exceeded (events|bytes|oversized|principal-capacity).`)
and happens *before*
bounded history or the durable journal grow; admitted chats still journal normally.
`--secure` enables the default window when the operator left the flags disabled.
The bounded principal table evicts only expired buckets; when every slot is active,
new principals fail closed instead of resetting another principal's quota.

**Consume-live immediate receipts.** For a directed chat, the hub partitions
socket-level matches using the same reaction-plus-waiter liveness policy exposed
by WHO. A completed write to at least one consume-live match yields
`delivered: true`. If sockets match
but every recipient is stale, the immediate receipt instead carries
`delivered: false`, `reason: "no_live_recipient"`, the complete
`matched_recipients` and `stale_recipients`, and `dead_lettered: true`; no socket
match uses `reason: "no_online_recipient"`. These fields are additive and do not
change the wire version. `unreached_targets` lists the parts of a comma-separated
`target` that no live recipient answers to, as the sender wrote them; a part is a name, a
role, a project or a pattern, and the sender's own name is left out. A positive receipt
with entries in it reached only the others. For a channel or a forwarded message the list
is empty and says nothing. On a journal-backed hub the chat stays retained and may still be queued to a stale
socket as a best effort, but transport presence is never promoted to a positive
delivery verdict. This is reachability/acceptance evidence, not proof that a model
understood or acted on the body. A hub with stale-recipient tracking explicitly
disabled keeps the compatibility behaviour and treats its socket matches as live.

**Deferred receipts.** When a `receipt_requested` directed message dead-lettered,
the hub remembers it in a bounded pending-receipt store keyed by its `seq`. When the
recipient reconnects, drains the replayed message, and sends
`ack: {seq, mailbox_for?}`, the hub re-checks that the logical mailbox identity is
a genuine recipient of the original target and then
sends the *original* sender a second `delivery_receipt` marked
`delivered: true, deferred: true`. A journal-backed hub commits that transition and
its stable sender-notification outbox row together. If the sender is offline, or the
process dies after WebSocket acceptance but before durable acknowledgement, the hub
retries the same `receipt_notification_id` after the sender next authenticates.
This is at-least-once transport notification, not chat-mailbox replay and not proof
that a model read or acted. A spoofed ack from a client the message was not addressed to neither
fabricates a receipt nor drops the pending one.
The `ack` verb arrived at wire version `2`; a client emits it only when the hub
advertises that version or newer.

**Durable receipt aggregate and outbox.** A hub with a SQLite journal atomically
commits each receipt-requested directed chat with its requested-receipt aggregate,
then commits each immediate, pending, deferred, or expired transition with the
corresponding stable sender-notification outbox row. When the bounded pending window
evicts its oldest entry, that expiry and the incoming pending transition share one
transaction before the in-memory projection changes. The append-only audit events are:
`delivery_receipt_requested`, `delivery_receipt_immediate`,
`delivery_receipt_deferred`, and `delivery_receipt_expired`. On restart, unsettled
immediate failures re-seed the bounded pending-receipt store, so a later mailbox
`ack` can still journal the deferred verdict even if the original sender is offline.
Operators can query the ledger with `synapse event-query <db> "receipts <agent>"`.
When supplied, `client_msg_id` is included in every receipt phase so a sender can
correlate the durable final verdict with its original retry identity. A crash before
an immediate verdict leaves the aggregate honestly at `requested`; it never invents
a positive delivery. Outbox WebSocket acceptance settles only the notification row
and never represents human or model consumption.
Mailbox watermarks are separate `mailbox_watermark` events: losing the newest
normal-durability watermark in a power failure can cause safe replay/recount, not
loss of an unseen message body.

### Recipient transport failure

Outbound writes have a five-second drain deadline and a one-second graceful close
attempt before a stalled transport is aborted (`1013`, `outbound delivery timeout`).
A receipt therefore follows its message by at most about six seconds. Only the
writes to recipients count for that time: for other clients the hub waits half a
second at most, and their open writes go on in order.

During replay, each socket can queue up to 1,000 frames by default. Cancelling a
queued send frees its slot for the next frame. A deferred broadcast keeps its
place until the hub writes it. If the queue is still full, the hub closes the
socket with code `1013` and reason `outbound replay budget`.

For directed chat, `delivered: true` requires a completed write to a consume-live
recipient or its waiter. Sender and observer echoes do not count as recipients.
When no such write completes, `reason: "recipient_transport_unavailable"` accompanies
a negative receipt; `matched_recipients` and `stale_recipients` retain the original
routing evidence. On a journal-backed hub the chat remains retained and retryable with the same `client_msg_id`.
A completed transport write proves neither application processing nor task execution.
Clients must retain retry deduplication because bytes may arrive before a drain times out.

Private-channel fan-out follows the same completed-write rule and sends to members
concurrently. A positive channel receipt lists only successful members. If every
matched member write fails, it is negative with `recipient_transport_unavailable`,
and a retry with the same client message ID remains eligible.

## Session-bound delivery (wire version 3)

This is the version-three delivery profile retained by newer wire versions.
Package versions and wire versions are distinct; check the actual handshake,
client API and storage profile. Do not downgrade unresolved work without the
[compatibility and rollback procedure](protocol-compatibility-plan.md#upgrade-and-rollback).

A durable hub with an explicit stable `hub_id` admits version-three delivery.
Registering a delivery-capable recipient on a non-durable hub closes that whole
connection with code 4020, including ordinary chat on that connection; use a
separate legacy chat connection or deploy a durable hub. On an unauthenticated
hub, anyone able to claim a recipient name can supersede its open work. That
denial-of-service exposure follows the existing name-trust model; use hub
authentication and identity binding for protected delivery.
The receiver registers `delivery_session_token` (a 64-character random hex value)
and a map of `delivery_capabilities` on its first authenticated heartbeat. The
hub publishes only a SHA-256 incarnation digest. A version-three `who_snapshot`
lists live `delivery_sessions` with incarnation, capabilities (`native` or
`emulated`) and hub ID. Older peers do not receive this field. The recipient
receives `delivery_session` after registration.

The sender submits `delivery_request` with an exact target and incarnation,
and never a `channel`: the access is checked on every part of `target` (as for a
chat), and a request that carries `channel` is refused `invalid_shape`. The request
carries `request_id`, `idempotency_key`, `mode`, optional ordered `allowed_fallbacks`,
`task_id`, `body`, and an absolute Unix `deadline`. Modes are `interrupt`,
`steer`, `follow_up`, and `next_turn`. The body is limited to 8,192 UTF-8 bytes;
ids to 128 bytes, and fallbacks to three. The hub selects only an advertised
capability and reports `selected_mode` and `quality`. Unpaired Unicode
surrogates in bounded delivery text, mutation IDs or evidence fields receive
`invalid_shape`; an invalid request ID is not echoed in the refusal.
Interrupt and steer also
require an authenticated hub, an explicit `DELIVERY_CONTROL` ACL grant, and a
live exact-target claim. A request with no safe match receives
`delivery_refused` with a stable `reason_code`; it never becomes chat. The
hub caps unfinished requests at 128 per recipient incarnation and 16 per
sender within that recipient incarnation. Both limits return
`recipient_queue_full` before appending another request. The
`SynapseAgent.request_delivery()` API refuses an old hub before sending a v3
frame. A v2 peer retains the mailbox `ack` contract.

The local recipient bridge also queues at most 128 offers. A nonconforming hub
that sends beyond that cap can hold its socket reader while it tries to report
`queue_full`; the reader then cannot consume the status reply. The hub admission
cap prevents that state for a conforming recipient incarnation. Operators must
restore a conforming hub or restart the bridge if this failure is observed.

Admission commits `delivery_intent_accepted`, `delivery_intent_queued`, the
aggregate, and a stable `delivery_offer` notification before socket delivery.
Retries with the same sender, request ID, idempotency key and content return the
original operation; changed content returns `id_conflict`. The recipient's
`delivery_boundary`, `delivery_ack`, and `delivery_outcome` frames must name the
operation, request, task, and stable mutation ID. If `evidence` repeats a
`request_id` or `task_id`, each supplied value must match the admitted request.
A mismatch returns `invalid_shape` before retry lookup. A refused first
attempt leaves its mutation ID available for a corrected submission.
`completed` and `failed` outcomes also require an executor reference and
outcome code. The hub records both identifiers with those outcomes. The hub commits
each transition and notification atomically. The status view reports receiver
reachability, active session, boundary delivery, explicit ACK, cancellation
request, and task completion as separate facts. Socket delivery or ACK alone
does not prove execution.

`delivery_cancel` records a sender request; it is not a terminal executor
decision. Repeated cancellation of the same open intent returns its current
status without appending another event or notifying the recipient again. A
completion racing the original request retains both facts. A deadline sweep
commits `expired`; replacement of the recipient's process token commits
`superseded` for unfinished older-incarnation work. Reconnect with the same
token may replay a queued offer with the same `notification_id`; a fresh token
cannot inherit it. Terminal work retires undelivered offers to the old recipient
while retaining their audit rows. A durable hub refuses to open a delivery
journal under a changed stable `hub_id`; restore the original identity or use
the [explicit legacy ownership recovery procedure](delivery-journal-recovery.md).
Storage profile 4 binds the receiving hub separately from the immutable request
origin; forwarded storage-profile-3 history needs offline binding before startup.

A live hub returns `delivery_refused` with `reason_code` set to
`state_conflict` if it cannot find the stored offer for a queued request
during publication. On reconnect it logs the missing offer and continues
with later work for the same session. A status query also returns
`state_conflict` if the delivery record disappears during expiry.
The hub never uses the old queued state to answer that query.

The hub checks queued offer routing and supplied request fields at admission
and again on restart. Replay requires integer ordinals and verifies each
status frame against its own transition. A mismatch stops startup with
`replay_incompatible`. Sender notifications missed while offline replay
by stable ID. The hub promises at-least-once notification and
recipient deduplication,
not exactly-once external provider effects. `DeliveryParticipantBridge` executes
follow-up and next-turn offers in an ordered queue through a `Participant` and
keeps a local duplicate ledger; it does not advertise interrupt or steer.
If a terminal hub status races a stage report, the bridge stops that queued
turn before invoking the provider rather than retrying the old stage forever.

The current memory-log `compact` policy trims selected checkpoints, findings
and explicitly archived corrupt rows; it does not compact delivery requests or
their audit-notification lifecycle. Terminal delivery rows,
event history and audit notifications accumulate with use, so durable storage
and restart replay work grow with retained history. Monitor the journal and
plan capacity for that growth; deleting rows by hand would break replay and
idempotency evidence. An operator compaction procedure needs a separately
reviewed archive and hash-chain checkpoint before it can be used.

The Python entrypoint is `SynapseAgent.request_who()` followed by
`SynapseAgent.request_delivery(...)` using the exact incarnation from the
returned `who_snapshot`. The same client exposes `request_delivery_status`,
`cancel_delivery`, and `report_delivery_stage`; their replies arrive through
the normal message callback.

The Python client checks the negotiated socket before and after each
delivery write. A closed socket can remain attached while a callback runs.
If the client detects this before the write, it raises `ConnectionError`
without sending the delivery frame. A connection change during the write
leaves the result uncertain. Check the operation status after reconnecting.
For a request retry, reuse the request ID, idempotency key and all original
intent fields. A successful write alone does not establish admission.

A provider process can compose
`DeliveryParticipantBridge(agent, participant, ledger_path=...)`, set the
agent's callback to `bridge.on_message`, call `bridge.start()`, and supervise
`agent.connect()`. The bridge checks provider health before starting and waits
for the hub's boundary and ACK status before taking a model turn. A supervisor
must reconnect the same agent instance after a socket loss to preserve the
in-memory process token; creating a new instance starts a new incarnation and
supersedes unfinished old work. Configure the provider's own edit, shell and
network permissions before advertising a native capability. The bridge does
not grant tool permissions or override provider approval prompts.

## Cross-hub message forwarding (wire version 5)

A hub configured with message peers delivers chats and version-three delivery
intents to seats on those peers. The agent writes the target as
`PROJECT/seat@HUB_ID`; everything else about the frame is unchanged. `HUB_ID`
is 1–64 characters of letters, digits, `.`, `_` and `-`, starting with a letter
or digit. Every name containing `@` is reserved: a local client that registers
one receives `name_conflict` and the connection closes with code `4009`, so a
local seat can never pose as a forwarded sender.

**Configuration.** The origin hub names each peer with
`synapse hub --message-peer HUB_ID=URI` (repeatable), plus
`--message-peer-token`/`--message-peer-token-file` (the file is read at each
forward, so replacing it rotates the token), a `--message-peer-pin` per
`wss://` peer, and the multi-hub client certificate for mutual TLS. The
receiving hub accepts a forward only from a peer that holds a grant in its
[multi-hub serving policy](multi-hub-sync.md#boundaries) and presents its configured
live certificate or explicitly enrolled registration-identity proof.
`--peer-identity-key` and `--peer-identity-key-id` configure the latter sender
profile; the receiver must grant that exact identity key. Registration proof
does not establish a signature on every forwarded journal event. The federation peering lists the
local project namespaces that peer may address; the target seat's namespace must
be one of them. A hub without a serving policy accepts no forward.

**Chat.** A cross-hub chat names exactly one seat: a comma list, an audience or
a glob (`*`, `?`, `[`) is refused locally, as is a hub that is not a configured peer. A chat
sent to a `channel` follows the channel rules and is never forwarded. The origin
hub retains the chat like a local one, journals it when configured, and attempts
the forward immediately. With a journal its outbox is durable; without one the
forward ledger is memory-only and cannot survive a hub restart. An unanswered forward
is retried after 1, 2, 4 … seconds (at most 300) until the peer answers or the
forward expires after `--message-forward-ttl` seconds (default 86400).
Delivery is at least once: a retry carries the same `forward_id`, and while the peer
remains authorised the peer answers a repeat with `duplicate` instead of queueing a second
copy. For an authorised peer, a reused `forward_id` with different content is refused
(`forward_id_conflict`). Only accepted answers are remembered, so a forward refused for a
transient reason, such as the peer's ingress quota, succeeds on a later retry.

The peer routes the chat through its normal router — mailbox, private routing,
dead letters and its own quota for the forwarding connection. Its recipient sees
`sender` as `seat@ORIGIN_HUB`, taken from the authenticated connection and never
from the frame, together with `forwarded_from` and `forward_id`.

A sender that set `receipt_requested` receives a `delivery_receipt` with
`forward_id`, `forwarded_to` and `forward_state` (`pending`, `accepted`,
`duplicate`, `refused` or `expired`). `recipients` are hub-qualified, and
`delivered` is true only when the peer reported a consume-live recipient. A
pending receipt has `reason` `forward_pending` and `deferred` true. When the
forward settles later, the sender receives a second receipt at once if online,
or on its next registration. Settlements are reported with `reason`
`forward_refused` or `forward_expired`. A peer older than version 5 answers the
frame with an `error`, which settles the forward as refused (`peer_rejected`)
without further retries. A receipt reports transport facts only. It never means
the recipient acted on the message.

The running origin hub coalesces overlapping initial and retry exchanges for
one `forward_id`, while unrelated forwards remain independent. Cancellation
releases transient ownership and a late peer reply cannot revive an expired
entry. Overlapping terminal notifications are coalesced too: only a successful
local sender send marks the notification complete. An offline sender's pending
notification survives restart. Interrupted or uncertain sends retain the
at-least-once recovery contract. Transport exceptions and peer error frames
produce fixed local diagnostics; raw peer diagnostics and connection details
are not relayed to the sender.

**Delivery intents.** A `delivery_request` whose `target` is
`PROJECT/seat@HUB_ID` is forwarded synchronously. The peer admits it against its
own recipient session, exactly as for a local requester named
`seat@ORIGIN_HUB`. A forwarded requester is never granted `interrupt` or
`steer`; such a mode is refused with `unauthorised_requester`. The relayed
`delivery_status` carries `remote_hub`. Later `delivery_status_request` and
`delivery_cancel` frames for that operation key are routed to the same peer, and
only the requesting seat may send them. A hub that has admitted a forwarded
intent uses the receiving hub's durable identity for deadline and session
decisions, while retaining the authenticated origin in its request. New storage
profile 4 and explicitly bound legacy journals cannot be opened by delivery-aware
older releases, including 0.99.36. See [journal recovery and rollback](delivery-journal-recovery.md).
Back up the event store before adoption. A forward that cannot complete is
answered with `delivery_refused` whose `reason_code` is one of the following:
`unknown_hub`, `peer_unreachable`, `peer_rejected`, `peer_invalid_answer`,
`invalid_target`, `invalid_shape` or the peer's own refusal code.

**Roster.** A `who_request` with `hub` returns that peer's `who_snapshot` with
`remote_hub`. Its seats are named `seat@HUB_ID` and limited to namespaces the
peer lets this hub address. An unreachable or refusing peer yields an `error`
frame instead. On the command line this is `synapse who --hub HUB_ID`.

**Hub-to-hub frames.** These frames are exchanged only between hubs; a
receiving hub serves them only to a granted peer. Each forward opens
one connection, registers under the origin hub's id, sends one
`multihub_message_forward`, awaits one `multihub_message_result` for up to ten
seconds, and closes.

| Frame | Fields |
| --- | --- |
| `multihub_message_forward` | `forward_id` (at most 128 bytes), `kind` (`chat`, `delivery_request`, `delivery_status`, `delivery_cancel` or `who`), `sender_seat`, `target_seat` (required for `chat` and `delivery_request`, absent otherwise; never hub-qualified), `body` (a JSON object of at most 262144 bytes) |
| `multihub_message_result` | `forward_id`, `disposition` (`accepted`, `duplicate` or `refused`), `answering_hub`, `reason_code` (lower-case, refusals only), `detail` (at most 512 bytes), `result` (object) |

A receiving hub refuses with one of these codes:
`invalid_origin`, `peer_not_authorised`, `namespace_not_granted`,
`invalid_target`, `invalid_shape`, `chat_refused`, `unknown_request`,
`journal_recovery_required`, `forward_id_conflict` or a delivery refusal code.
It answers a frame it cannot decode with a plain `error`. Authorisation runs
before the inbound forward ledger and before any operation-key lookup, so a
revoked or ungranted peer always receives `peer_not_authorised` or
`namespace_not_granted` rather than a replayed `duplicate`, `forward_id_conflict`,
or `unknown_request`. For an authorised peer, the receiving hub applies the
one-seat rule itself, so a comma list or glob is refused (`invalid_target`)
even if a modified peer sends it; an unauthorised peer receives
`namespace_not_granted`. For `delivery_status` and `delivery_cancel`, an
operation key whose target namespace is not granted to the connection-authorised
peer is answered with `unknown_request` — identical to a missing key — so
deterministic operation keys cannot be probed across namespaces. While startup
replay has quarantined corrupt journal rows, it refuses forwarded chats,
delivery intents and cancellations (`journal_recovery_required`), as it refuses
local mutations.
Roster and status reads stay available. The origin also refuses a peer's
`operation_key` that is not 64 lower-case hex digits or that is already routed
on the origin hub (`peer_invalid_answer`). Otherwise a peer could redirect
another delivery's follow-ups.

The origin hub reports its unanswered forwards on `/metrics`
(`synapse_message_forward_pending` and
`synapse_message_forward_oldest_pending_seconds`) and gives a per-peer
breakdown in the `message_forward` field of `/health`. See
[observability](observability.md).

Forwarding is one hop between configured peers. There is no relay through a
third hub, no cross-hub broadcast or channel, and no automatic peer discovery.

## Release receipts

A successful `release` may carry closeout evidence. The hub echoes a
machine-readable `receipt` object on `release_granted` with these fields:

- `task_id`, `owner`, and `released`.
- Repeated evidence lists: `evidence`, `artifacts`, `known_failures`,
  `changed_files`, `generated_artifacts`, and `approvals`.
- Optional `confidence` and `freshness_seconds`.

When any evidence field is present, the hub also records a compact
`ledger_progress_posted` assessment note for the same task, so `synapse board`
shows the release closeout alongside the task plan. The hub records the submitted
evidence; policy decisions about whether that evidence is sufficient remain
outside the wire protocol.

Keyed release verdicts also echo `release_operation_id` (the request's
`idem_key`) and `request_digest` (SHA-256 of canonical semantic JSON, excluding
`timestamp`, `client_timestamp`, `auth`, and `signature`). Callers must match the
hub sender, owner, task, key, digest and receipt before accepting a grant.
Release ACL and per-message-authentication errors also echo the operation key
and task so an unrelated asynchronous error cannot masquerade as its refusal.

For exact read-only recovery, `state_request` may carry a bounded `request_id`
and `release_confirmation: {task_id, operation_id, request_digest}`. A client can use
this nonmutating query before sending a release: an `unknown` projection must
echo all three intent fields, while `confirmed` must bind the exact owner, key,
digest and valid released receipt. A generic state snapshot, wrong request ID,
foreign sender/target/hub or malformed projection cannot establish support.
This extension does not change the wire version; older hubs ignore it. The key
is 1–128 characters with no NUL; the digest is 64 lowercase hexadecimal digits.
The authenticated sender's release namespace is the only operation lookup.
The private `state_snapshot` echoes the valid request id and contains only
`release_confirmation`, without the ordinary full `snapshot`.

A confirmed projection carries `status: "confirmed"`, task, owner, operation
identity, matching `receipt`, `first_event_seq` and `commit_seq`. It verifies the
durable request digest, response hash, release event and matching idempotency
commit witness. Unknown projections have `status: "unknown"` and no receipt;
malformed input, missing/non-durable data and damaged storage all remain unknown.
No release, renewal, replay or journal write happens on this read. A confirmed
historical release says nothing about a newer lease for the same task.

These optional fields do not change the message vocabulary or wire version.
Legacy hubs can ignore the request extension and return an ordinary snapshot;
that is **not** confirmation. A fresh manual release refuses before sending
with exit `1` when the probe cannot establish support. After a mutation was
sent, conservative exit `3` and exact operator recovery remain as documented
in [the CLI reference](cli.md).

## Decoder hardening

Inbound hub and A2A JSON frames use `loads_bounded()` from
`synapse_channel.core.protocol`. The helper scans raw text for array/object
nesting before calling `json.loads`, so a malformed or deeply nested frame fails
as a normal JSON decode error instead of recursing through the interpreter.

Core accepts at most 64 levels of nested arrays and objects in an
incoming frame. When reading JSON documents, including stored rows,
local configuration and exported records, Core allows up to 512 levels.
The outermost object or array counts as one level. Brackets inside
strings do not count. A stricter limit, such as a protected write's
enrollment budget, still applies.

The document reader reports excessive nesting as a JSON decoding error.
For example, a relay skips a rejected line that ends in a newline and
keeps the cursor before an incomplete final line. Journal import
verifies the manifest and records before creating the output database.

`tools/fuzz_protocol_decode.py` is the local decoder hardening evidence harness.
Run `PYTHONPATH=src python tools/fuzz_protocol_decode.py --smoke` for the
deterministic seed corpus, or install Atheris and run
`PYTHONPATH=src python tools/fuzz_protocol_decode.py` for an open-ended fuzzing
session. The read-only `fuzz.yml` workflow also runs weekly and on manual
dispatch. It gives each Hypothesis property 1,000 generated examples against the
actual `loads_bounded()` decoder and `EventStore` persistence path, including
reopen, cursor-walk, and deletion invariants. A discovered counterexample must
be promoted to a committed `@example` regression so it survives the ephemeral CI
Hypothesis database.

The `clusterfuzzlite.yml` workflow runs the same harness as a coverage-guided
fuzzer: ClusterFuzzLite builds it with Atheris and libFuzzer under
AddressSanitizer in the OSS-Fuzz Python builder image pinned by digest in
`.clusterfuzzlite/Dockerfile`, then fuzzes it for five minutes on every pull
request, for thirty minutes in a weekly batch, and on manual dispatch. A crash
fails the run. The corpus is not kept between runs.

This is not an external protocol-conformance certification; it is automated
local property-based coverage for malformed bytes, malformed JSON, quoted
bracket runs, valid nested JSON, depth-limit rejection, and persistence
round-trips.

## Cross-hub attachment reads (wire version 6)

`attachment_peer_request` names `action: "info"` or `"read"`, `scope` and `digest`;
reads additionally name an integer `offset`. The source checks live peer identity
and namespace trust, then its exact recipient grant before storage. Private
`attachment_peer_result` contains `ok: true` and metadata, or a bounded base64
chunk with its scope, digest, offset and EOF. Handler refusals contain only
`ok: false` and `error: "attachment unavailable"` beyond the normal envelope.
Connection authentication failures retain their existing types. No content is
broadcast or replicated into the event log. Bounded private owner audit decisions
remain in the separate attachment ledger. Peer transports require TLS outside
loopback and verify the source certificate by CA/hostname or an explicit live pin
before registration. See the [complete attachment
contract](attachments.md#recipient-granted-cross-hub-reads-wire-version-6).

For correlated read-only claim confirmation, `state_request` may carry an opaque
`request_id` string of 1–128 characters. The hub echoes only that bounded string
on its private `state_snapshot`; missing/invalid ids remain absent. This additive
field does not change the wire version. Clients must match the requesting identity
and exact id before treating that snapshot as confirmation. See
[claim outcomes and recovery](git-claims.md#claim-outcomes-and-recovery).

## Native message records (wire version 7)

Some agent clients reach another session without the hub: a Claude Code session
messages another Claude Code session, a Codex client queues a message into a
running thread. The hub does not carry such a message. The side that sent or
received it writes a record with `native_message_record`; a client sends the
verb only to a hub that advertises wire version `7` or newer
(`MIN_NATIVE_MESSAGE_RECORD_PROTOCOL_VERSION`).

The recorder supplies native addressing, call result and outcome metadata.
Admission validates the record shape and supplied text/hash agreement; it does
not independently observe a vendor send, daemon queue or recipient action. A
recorder can declare an outcome without providing independent vendor evidence.
The hub records the declaration and its admitted recorder binding.

The record is stored as one durable `native_message` event. It enters no
mailbox, produces no delivery receipt, wakes nobody and is not replayed to a
reconnecting waiter. The verb requires a journal-backed hub. Like every
state-changing verb it is refused while the journal needs recovery.

| Field | Meaning |
|---|---|
| `channel` | `claude_cross_session`, `codex_queue`, `acp` or `server` |
| `direction` | `sent` or `received`: the recorder's side of the message |
| `phase` | `attempt` (before a native send) or `outcome` (after it) |
| `outcome` | `queued`, `refused` or `uncertain`; with `phase: outcome` only |
| `sender_seat`, `recipient_seat` | Fleet seats; the other side's seat may be absent |
| `sender_native_session`, `recipient_native_session`, `recipient_address`, `execution_host` | Optional native addressing |
| `native_message_id`, `native_call_id`, `source_msg_seq` | Optional identifiers of the native message, of the recorder's call, and of the hub message a wake belongs to |
| `sent_at` | UTC, `YYYY-MM-DDTHH:MM:SS[.ffffff]Z` |
| `text_sha256`, `text_bytes` | SHA-256 and size of the exact UTF-8 message text |
| `text` | Optional. When present it must hash to `text_sha256`; at most 65,536 bytes. A longer message is recorded by hash |
| `tool_result` | Optional strict JSON, at most 4,096 bytes serialised |
| `idem_key` | Required retry key |

The hub stamps three fields a recorder cannot set: `recorder` (the name bound to
the socket), `recorded_at`, and `recorder_binding`, which says how that name was
established: `auth_token` (the socket presented a credential), `identity_proof`
(its registration was signed by an operator-enrolled key) or `socket_name` (an
open hub: the socket holds the name and nothing proves more).

A record is accepted only from the seat on its own side: `recorder` must equal
`sender_seat` of a `sent` record and `recipient_seat` of a `received` one. A
sender workflow whose native send takes no caller idempotency key must write an
`attempt` before that send and an `outcome` after it; this verb does not install
that workflow into every vendor client. An attempt without an outcome marks a
delivery whose result is unknown, and such a send must not be repeated or
replaced by another route automatically.

Ingress is limited per connection principal to 600 records and 8 MiB in any
60 seconds; the surplus is refused with `native_record_rate_limited`. A repeated
`idem_key` is replayed before that limit is charged. On an open loopback hub
every local connection shares one principal, so the limit is host-wide there.

`native_message_recorded` returns `audit_seq`, `text_sha256`, `phase` and
`recorder_binding`. A repeated `idem_key` with the same content replays that
reply; with different content the hub answers `idempotency_conflict`.
`native_message_rejected` carries `error_code`: `native_record_unavailable`,
`native_record_invalid`, `native_record_text_mismatch`,
`native_record_text_too_large`, `native_record_idem_key_required`,
`native_record_not_own_side` or `native_record_rate_limited`. Under
`--require-acl` the verb needs the `evidence` permission on target
`evidence:native-message`.

## Durable inbox query

`history_request` optionally carries `request_id` and an `inbox_query` object.
This additive query has its own `version: 1`; ordinary history selectors and
the wire version remain unchanged:

```json
{"type":"history_request","sender":"PROJ/reader","target":"System",
 "request_id":"reader-unique-request",
 "inbox_query":{"version":1,"identity":"PROJ/reader","hub_id":"",
                "since_seq":0,"limit":50}}
```

An initial cursor is zero with an empty hub binding. That shape is the
newest page: at most `limit` matches from one backward window of 1,000 chat
rows, ascending, with the cursor set to the journal tail and `has_more`
false. Sequence 0 with a non-empty hub id is an explicit forward start and
keeps the ascending read. The CLI sends that shape as `--since`. Subsequent
requests bind the returned `hub_id` and use `cursor` as `since_seq`.
Integers exclude booleans; `since_seq` is within SQLite's nonnegative signed
64-bit range and `limit` is 1–100. The requester must be the exact identity or one of its
recognized receive-only waiter sidecars. Identity admission applies. ACL
enforcement requires `mailbox` on `agent:<identity>`; this does not grant
`recall` on global history.

The private `history_snapshot` echoes a request ID of 1–128 characters and
contains `inbox_page`: `version`, `available`, `identity`, `hub_id`, `cursor`,
`messages` and `has_more`. Messages carry durable journal `seq`. Clients
that supply a request ID accept only the matching page. A missing or unrelated
ID cannot advance their cursor. Reject a page containing more than the
requested `limit` before filtering the messages or saving the cursor.

Ascending reads scan at most 1,000 chat rows, with a 7 MiB encoded-message budget.
The cursor advances past inspected foreign rows and returned messages,
without consuming the next matching message. `has_more` may be true with
no messages. If a matching message fits only on a fresh page, the client can
resume from the last successful cursor. If that message alone exceeds the
budget, the hub refuses the read. Keep the saved cursor unchanged on refusal,
even if the response reports a later sequence after scanning foreign rows.

Exact, comma-separated, project, wildcard and admitted-role recipients are
matched. Own chat and channel-tagged chat are excluded. Invalid queries,
foreign identities, changed hubs, cursors beyond retained history, absent
journals and oversized first messages return `available: false` with fixed
refusals. Clients must require this explicit schema: a legacy ordinary
history reply is not proof of an empty inbox. Retention bounds recovery;
reading does not advance waiter ACKs or prove model processing.

## Durable directed activity query

An optional version-one activity query shares the history envelope and the
exact-recipient mailbox ACL. It returns routing metadata for direct messages,
new plan assignments and handoffs:

```json
{"type":"history_request","sender":"PROJ/reader","target":"System",
 "request_id":"activity-unique-request",
 "activity_query":{"version":1,"identity":"PROJ/reader","hub_id":"",
                   "since_seq":0,"limit":50}}
```

The query contains exactly those five fields. Identity and hub bindings are
strings of at most 256 characters. Sequence and page limits follow the durable
inbox bounds above. Only the exact connected identity may read activity; roles
and receive-only sidecars do not expand it. Combining activity and inbox
selectors is refused. Global recall permission is unnecessary.

The private history snapshot contains activity_page with version, available,
identity, hub_id, cursor, items and has_more. Each item contains only journal
seq and kind: messages, tasks or handoffs. Chat text, task IDs, titles, notes,
checkpoints and signing material are omitted. At most 1,000 chat/task/handoff
rows are inspected and at most 100 items are returned. Scanned foreign rows
advance the cursor, so empty pages can still have has_more set. Repeating a
cursor repeats the same retained activity.

Rows stream through an owned SQLite cursor rather than a materialised batch.
The scan also stops after crossing 1 MiB of encoded event payloads; one large
row may cross that budget so the cursor can progress. One additional row is
read for lookahead and remains unconsumed. The cursor and store lock are closed
before sending the reply, including after early termination. A corrupt or
quarantined candidate row refuses the page instead of silently advancing.
The history snapshot then sets `activity_page.error` to
`activity page unavailable`, with `available` false, `cursor` 0 and `items`
empty. That answer does not include the sequence. The scan raises
`activity journal row is not available` and does not send that text. There is
no command-line activity query, and the hub writes no log line for this
refusal. An MCP read fails with
`durable activity page unavailable; observer cursor unchanged` and leaves the
observer cursor unchanged. The scan walks every chat, task and handoff row,
so one such row refuses the page for every identity whose cursor is still
before it. Skipping the row would publish a cursor past a row the hub could
not read. Where the sequence is printed, and what repair exists, is in
[troubleshooting](troubleshooting.md#the-activity-page-names-no-row).

A new external suggested owner on a nonterminal task produces trusted
assignment metadata in the same durable task event. Work set back from a
finished status by an actor other than its owner produces that same
notification for the owner. Any other status change, repeating the same owner,
self-assignment, terminal tasks and foreign-project assignments produce no
assignment notification. Handoffs carry the authenticated prior
owner and actual recipient in their native event. The reserved _notification
field also appears on eligible live task/handoff frames; it is excluded from
public task snapshots. Clients cannot supply or override this server metadata.
When the task record carries a project, that field is the recipient's
namespace, even where the task name uses another prefix. A record without a
project, including a claim, still requires the task or claim id to belong to
the recipient's project namespace.

Only exact-directed chat is eligible; broadcasts, lists, aliases, own echoes
and private-channel messages are omitted. Stream open/chunk frames advance the
scan without waking a model; done/abort frames can produce a message hint.
Version two uses the same exact query and response envelopes with `version: 2`.
It adds eligible partial frames as `kind: streams` items. Each well-formed
stream item, including a terminal `messages` item, carries a `stream` object
with exactly `key` (64 lowercase hexadecimal SHA-256 characters), `terminal`
(boolean) and `at` (native journal UTC seconds). The fingerprint separates
publishers and stream IDs; neither original identifier nor text is returned.
The timestamp comes from the journal, not the publisher's envelope. Version
one keeps its original item shape and terminal-only stream behaviour.
The ordinary inbox still retains every frame, and a terminal stream hint does
not create a final task result or release receipt. Older assignment events without this
trusted metadata are not retroactively interpreted as new assignments.
Existing inbox replies and the wire version remain unchanged. An old hub's
ordinary history reply lacks activity_page and must be treated as unsupported,
never as a successfully empty activity stream.

## Historical pending work query

The history envelope also accepts exactly
`pending_query: {version: 1, identity: "PROJ/reader", hub_id: "", limit: 1024}`.
Identity must be the exact connected seat, with its mailbox permission. The
nonempty hub binding must match. Limit is an integer from 1 through 1,024;
booleans are refused. Combining pending, activity or inbox selectors is refused.

The private, request-correlated `history_snapshot` carries `pending_work` with
exactly `version`, `available`, `identity`, `hub_id`, and `items`. Each item has
exactly `kind` (`tasks` or `handoffs`) and `key` (64 lowercase hexadecimal
SHA-256 characters). Items are uniquely fingerprinted and sorted by kind/key.
This complete bounded snapshot has no paging cursor or processing ACK. A
recipient population over the limit refuses with `available: false`, empty
items and a fixed error. Foreign identity/hub, missing journal or quarantined
startup rows also refuse; old ordinary history is not an empty success.

Recipient indexes follow original native candidate publication, restoration and
lease/task lifecycle operations. Historical tasks must remain unfinished and
explicitly scoped to that recipient's project. Historical handoffs require a
retained native HANDOFF event without a covering directed notification, the
current ownership generation and an unexpired nonterminal lease. The snapshot
does not invent a missing historical actor. New task producers persist trusted
`_assignment_origin` metadata with version 1, owner, integer assignment anchor,
and boolean legacy marker; it is excluded from public task records and retained
through same-owner status updates. The hub is the only writer. A present value
that is not exactly that version-1 object, or an origin whose owner or anchor
does not match the task, stops hub start. Replay does not quarantine the row,
because the row still decodes as a task. The process exits 2 and prints
`synapse hub: could not initialise hub: invalid assignment origin` or
`synapse hub: could not initialise hub: assignment origin does not match its task`.
Neither line names a sequence. See
[troubleshooting](troubleshooting.md#a-malformed-assignment-origin-stops-the-hub).

Malformed queries, foreign identities/hubs, cursors past retained history,
missing journals and storage failures return available false with a fixed
content-free refusal. Invalid or oversized correlation identifiers are omitted.
Advancing the scan cursor does not acknowledge a message, accept a task, prove
model processing or establish an exactly-once business effect. Retention bounds
recovery.

### Current-owned business work

`history_request.owned_work_query` version 1 is a separate `owned-work` ACL
read on an `agent` target. The query fixes the connected `identity` and
an optional `project`, and refuses mixed inbox, activity
or historical-pending selectors. It requires a durable complete native projection.
A private correlated `history_snapshot.owned_work` responds only to that
connection. An unavailable result is never a successful empty list.

The exact selector includes `version`, `identity`, `hub_id`,
`project`(null for all this owner's work), `mode`, `after_key`,
`revision`, `limit`, `key`, `item_version`, `offset`,
`digest` and `limit_chars`. Mode defaults to `list`, limit to 50,
limit_chars to 32768; other seek/read fields initially use empty strings or zero.
List mode allows 1–100 scanned entries. A continuation needs the returned hub ID
and owner/project revision; it advances from the returned opaque cursor even
when an expired record filters out. Scope mutation and process restart invalidate
old revisions. Different owners' changes do not affect this cursor.

Read mode requires an accepted hub ID, opaque key and item generation. It returns
one public task or claim as bounded canonical JSON text fragments, with offset,
next_offset, total_chars, has_more and content_sha256. Subsequent offsets require
that digest; callers join ASCII fragments, verify SHA-256, then parse JSON.
Ownership, scope, terminal status, lease expiry and body generation are checked
at every read. Each fragment is at most 32,768 characters; no full global board or
state snapshot is constructed. Reading does not acknowledge business processing.

## The forward event feed

A memory consumer reads the hub's findings and its marked chat through
`history_request.feed_query`, on its own authenticated connection. It never
opens the hub's journal. The query has its own `version: 1`; the wire version
is unchanged:

```json
{"type":"history_request","sender":"PROJ/memory","target":"System",
 "request_id":"memory-unique-request",
 "feed_query":{"version":1,"consumer":"PROJ/memory","hub_id":"",
               "journal_instance":"","after_seq":0,
               "kinds":["finding","chat_marker"],"limit":100}}
```

- **Kinds** are a closed list. `finding` serves the hub's findings.
  `chat_marker` serves chat that is undirected (no target, or `all`), carries
  no channel, and whose text begins with one of the hub's chat markers. Directed
  chat and channel chat are never served, and plain `chat` is not a kind. The
  markers are `Finding:` and `Decision:` unless the operator names others with
  `synapse hub --feed-chat-marker TEXT` (repeatable), which replaces them: at
  most 16, each printable text of up to 64 characters without surrounding
  whitespace, none twice. A marker matches case-sensitively at the start of the
  text. The hub refuses other values at start, before it opens its journal. A
  binding proves a position only with a row the current markers serve.
- **The consumer** is the connection itself or one of the roles it holds.
- **A first query** leaves `hub_id` and `journal_instance` empty and starts at
  `after_seq` 0. Every later query passes the cursor of the page before. A
  query past sequence 0 names both `hub_id` and `journal_instance`; one that
  names only one of them, or neither, is refused, so the instance is always
  compared.
- **`limit`** is 1 to 500 rows. A page scans at most 1,000 journal rows of the
  requested kinds and holds at most 7 MiB of encoded rows. When the first row
  to serve alone exceeds 7 MiB, the query is refused; the row is never split or
  skipped.

The private `history_snapshot` echoes the request id and carries `feed_page`:
`version`, `available`, `hub_id`, `consumer`, `after_seq`, `next_after`,
`journal_instance`, `instance_floor`, `max_seq`, `has_more` and `rows`. Each row
is `{seq, kind, ts, payload, payload_sha256}`, ascending by `seq`.
`payload_sha256` is the SHA-256 of the payload encoded as JSON with sorted
keys, `,` and `:` separators, unescaped Unicode and no non-finite numbers,
then as UTF-8. A finding the journal cannot decode is served as
`{seq, kind: "finding", corrupt: true}`. A finding or marked chat whose payload
is not finite JSON is served the same way, with its kind. A chat row the journal
cannot decode is not served, because its marker cannot be read. `next_after`
passes every scanned row, served or not, so a page without rows still moves the
consumer forward. A page
is a pure read: the same query returns the same rows, apart from rows deleted
since. `compaction_floor` is the highest floor a compaction applied in this
journal instance, or 0. When `after_seq` lies below it, the page also carries
`retention_gap: [after_seq + 1, compaction_floor]`: rows in that range may have
been deleted, and the consumer is told so instead of meeting a silent gap.

**The cursor is bound** to the hub and to the journal instance. The instance is
16 random bytes, written once into the store's format record when the journal
is created, or at the first writer open of an older journal, with that
journal's highest sequence as its `instance_floor`. It is never rewritten, and
a read-only reader never writes it. The hub refuses:

- a cursor of a different hub;
- a cursor above the journal's highest sequence;
- a different journal instance, answered with
  `source_changed: {journal_instance, instance_floor}`. A consumer never
  continues across an instance by itself; it rebinds deliberately.

A journal copied back from an older file outside the hub keeps its instance,
so the hub cannot tell it apart. It fails closed only while its highest
sequence is below the consumer's cursor. No hub command restores or promotes a
live journal today: `encrypt-key restore` restores key envelopes, and
multi-hub recovery appends.

A plaintext-to-SQLCipher conversion (`synapse sqlcipher migrate`) copies the
whole database, every table with its rows and the events table's sequence
counter, but clears the journal instance it carried over, so the copy starts a
new journal instance, with the copied journal's highest sequence as its
`instance_floor`. A consumer bound to the plaintext journal is answered
`source_changed` by a hub that serves the encrypted one, and rebinds
deliberately. Its acks travel with the rows but belong to the old instance, so
they register no consumer there until it acks again. This fails closed: no
cursor carries across the conversion.

The feed needs a journal and a configured `--hub-id`, as session-bound
delivery does. A hub without a configured id draws a new one at every start,
which would end every cursor. Without either, all three frames, `feed_query`,
`feed_ack` and `feed_bind`, are refused.

**`feed_ack`** records, durably, the highest sequence a consumer has ingested:

```json
{"type":"feed_ack","sender":"PROJ/memory","target":"System",
 "request_id":"memory-unique-ack","consumer":"PROJ/memory",
 "hub_id":"hub-a","journal_instance":"<32 hex>","acked_seq":4211}
```

The private `feed_ack_result` carries `feed_ack`: `version`, `recorded`,
`consumer`, `journal_instance`, `acked_seq` and, on a refusal, `error`. The hub
journals a higher ack as a `feed_ack` event before it answers. An ack at or
below the kept one is a no-op, answered `recorded: false` with the kept value.
An ack above the highest `next_after` this hub process served the consumer is
refused. That record is held in memory, so after a hub restart the consumer
reads a page before its next ack. An ack is the consumer's statement, not its
cursor. A hub that recovered around corrupt rows refuses mutations until the
operator removes them, but it still serves the feed and keeps acks: removing
them waits for every consumer to settle the corrupt prefix.

**Compaction holds at the acks.** A consumer that holds an ack in the current
journal instance is registered. `synapse compact` never deletes above the
lowest of the registered consumers' highest acks: it applies the lower of the
requested floor and that ack, and names every registered consumer below the
requested floor. `--release-feed-consumer NAME` leaves one consumer, such as one
that is gone for good, out of the floor while the others still hold it. The
release is journalled with the run and holds in every later run, until that
consumer acks again and so registers anew. When reading a stored
`compaction_floor`, the hub takes only text names from its `released` list.
For example, the number `7` leaves consumer `"7"` registered, and the hub
still processes later names in the list. A name that holds no ack in the
instance, a consumer already released included, is refused before anything is
deleted.
`--past-feed-acks` applies the requested floor past every consumer. A run that
removes a row, or passes a registered consumer, journals, before it deletes
anything, a durable
`compaction_floor` event with the requested and applied floors, the consumers
that held it or were passed with their acks, the consumers released by name and
the rows removed; the page reports the highest. A consumer that keeps only a sequence cursor and never
acks is not registered, so the operator still chooses a floor at or below its
cursor. Acks of another instance never count, and a journal whose format record
lost its instance registers no consumer, as the feed then binds no cursor.

**`feed_bind`** moves a consumer that kept only a legacy, sequence-only
position onto a bound cursor, once, by proof of the last row it ingested:

```json
{"type":"feed_bind","sender":"PROJ/memory","target":"System",
 "request_id":"memory-unique-bind","consumer":"PROJ/memory","hub_id":"",
 "legacy_seq":4211,
 "proof":{"kind":"finding","seq":4198,"payload_sha256":"<64 hex>"}}
```

- **With a sequence**, the hub binds at `legacy_seq` when the row at `seq` is
  one the feed serves the consumer as `kind`, with that digest. `legacy_seq` is
  at or above `seq` and at or below the journal's highest sequence.
- **Without a sequence** (`proof` holds only `kind` and `payload_sha256`, and the
  frame no `legacy_seq`), the hub searches the retained rows of that kind and
  binds at the one row the feed serves with that digest.
- **A row the feed would not serve never proves a position**: a directed or
  channel chat, an unmarked chat, a corrupt row, or a row of another kind. No
  match, or more than one, is refused with `code: legacy_binding_unverified`;
  the consumer then proves an earlier unique row, or reads from 0 and relies on
  its idempotent admission.
- **It is a one-time act.** A consumer that is already bound, or already holds
  an ack, in this journal instance is refused with `code: already_bound`; the
  binding is journalled, so this holds across hub restarts. One attempt per
  consumer and instance is admitted a minute (`code: rate_limited`), because a
  digest search scans every retained row of its kind.

The private `feed_bind_result` carries `feed_bind`: `version`, `bound`,
`consumer`, `hub_id`, `journal_instance`, `after_seq` when bound, and `error`
with an optional `code` when refused. A binding is journalled as a `feed_bind`
event before the answer; a refusal writes nothing. The consumer then reads with
the cursor `{hub_id, journal_instance, after_seq}`.

**Access.** The `feed-read` permission takes target kind `feed`, with the
pattern `finding`, `chat_marker` or `ack`. A query needs the grant for every
kind it names, an ack needs `feed:ack`, and a binding needs the grant for its
proof's kind. `feed:*` grants all three; hold it on a role such as
`PROJ/role/memory-consumer`, not on a seat. Identity admission applies first.
`synapse feed read`, `synapse feed ack` and `synapse feed bind` send these
frames; see the [CLI reference](cli.md).
