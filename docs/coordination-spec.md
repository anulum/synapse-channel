<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — normative coordination specification
-->

# Coordination specification

This document is the **normative** specification of the SYNAPSE CHANNEL
coordination core. Where [`coordination-model.md`](coordination-model.md)
describes *how the plane composes* and [`protocol.md`](protocol.md) fixes the
*wire shapes*, this document states the numbered **invariants** the single-hub
authority must uphold, the failure semantics around crash, reconnect, and
partition, the per-verb delivery guarantees, and the clock model — each mapped to
the executable test that pins it.

The scope is the authoritative coordination core: claims, leases, epoch fencing,
the durable journal, restart replay, directed delivery, and the boundary between
one hub's authority and a federation of observing hubs. It deliberately does not
restate the identity, ACL, encryption, or interop layers, which have their own
documents.

The [wire and delivery compatibility guide](protocol-compatibility-plan.md)
describes current feature floors and upgrade boundaries. Version-three delivery
is an additional session-bound profile; it does not turn the version-two mailbox
ACK guarantees below into task-outcome evidence.

## Conventions

The key words **MUST**, **MUST NOT**, **SHOULD**, **MAY**, and **REQUIRED** are
used as in [RFC 2119](https://www.rfc-editor.org/rfc/rfc2119). Each invariant has
a stable identifier (for example `INV-ME-1`) that never changes meaning; a
retired invariant is struck through rather than renumbered, so external
references stay valid.

Every invariant carries:

- **Normative** — the rule, in RFC 2119 language.
- **Implementation** — the authoritative code site (`file:symbol`).
- **Pinned by** — the executable test file(s) that would fail if the rule broke.

A `[model]` tag on *Pinned by* means the invariant is additionally exercised by
the machine-checkable state model in `tests/test_coordination_spec_model.py`:
a Hypothesis `RuleBasedStateMachine` that drives the real `SynapseState` through
random claim/renew/release/handoff/update/checkpoint/expiry sequences and asserts
the tagged invariants after **every** step. The drift guard
`tests/test_coordination_spec.py`
checks constants, cited test paths and model invariant identifiers: it fails
if a normative constant here disagrees with the implementation, if a `Pinned by`
test file is missing, or if a model invariant is undocumented. Those checks do
not prove that every prose assertion or runtime boundary is exercised.

A `[lean]` tag means the invariant is also proved in Lean 4 about a model of its
implementation (`formal/lean`); [formal verification](formal-verification.md) names
the theorems, and `tests/test_lean_conformance.py` holds the Python implementation to
the model over an exhaustive small domain.

All times are wall-clock seconds. "Live" means a claim whose
`lease_expires_at` is strictly greater than the current time; a claim at or past
its expiry is not live.

## 1. Single-hub mutual exclusion

A single hub is the sole writer of claim authority. These invariants prevent two
agents from holding conflicting work at once.

### INV-ME-1 — one owner per task

**Normative.** At most one agent MUST hold a live claim on a given `task_id` at
any instant. A `claim` for a task already held live by a *different* agent MUST
be refused (reason code `LEASE_LIVE`), and the incumbent MUST be left untouched.

**Implementation.** `core/state.py:SynapseState.claim` — the live-owner block
refuses when `existing.owner != agent and existing.lease_expires_at > ts`.

**Pinned by.** `tests/test_state_claims.py`,
`tests/test_claim_denial_evidence.py`. `[model]`

### INV-ME-2 — file-scope overlap is refused (ancestry rule)

**Normative.** A claim declaring a file scope (`worktree` + `paths`) MUST be
refused (reason code `SCOPE_CONFLICT`) when any declared path overlaps a path in
another agent's live claim in the same worktree. Two paths overlap when they are
equal, when either is the worktree root (`""`), or when one is a directory
ancestor of the other. Overlap MUST be symmetric and reflexive.

The same guard applies to a `handoff` (INV-CR-2), so no lease-mutating verb can
leave two different owners holding overlapping live scopes; the registry
therefore never contains a different-owner conflicting live pair.

**Implementation.** `core/scoping.py:paths_overlap` (ancestry via
`startswith(prefix + "/")`), `core/state_scopes.py:find_scope_conflict`, refused
in `core/state.py:SynapseState._scope_conflict` on both the claim and handoff paths.

**Pinned by.** `tests/test_scoping.py`, `tests/test_state_scopes.py`,
`tests/test_state_scope_epoch.py`, `tests/test_handoff_scope_conflict.py`,
`tests/test_invariant_properties.py`, `tests/test_lean_conformance.py`. `[model]` `[lean]`

### INV-ME-3 — different worktrees never contend

**Normative.** Two claims in different worktrees MUST NOT conflict, whatever
their paths. Agents editing distinct checkouts are structurally independent.

**Implementation.** `core/scoping.py:scopes_conflict` returns `False` when
`worktree_a != worktree_b`.

**Pinned by.** `tests/test_scoping.py`, `tests/test_state_scope_epoch.py`,
`tests/test_invariant_properties.py`, `tests/test_lean_conformance.py`. `[model]` `[lean]`

### INV-ME-4 — a whole-worktree claim excludes every other claim there

**Normative.** An empty path set claims the whole worktree and MUST conflict with
any other live claim (empty or not) in that worktree.

**Implementation.** `core/scoping.py:scopes_conflict` (empty-set branch).

**Pinned by.** `tests/test_scoping.py`, `tests/test_state_scopes.py`,
`tests/test_invariant_properties.py`, `tests/test_lean_conformance.py`. `[model]` `[lean]`

### INV-ME-5 — per-principal live-claim cap

**Normative.** A single server-derived quota principal MUST NOT hold more than
`MAX_CLAIMS_PER_AGENT` live claims. Rotating an asserted agent name MUST NOT
multiply the budget: the cap is charged to the quota principal, not the
free-form name. A same-principal renewal is exempt (see INV-LL-4).

**Implementation.** `core/state.py:SynapseState.claim` (quota check via
`_claims_owned_by`); the same cap gates `handoff` onto the recipient.

**Pinned by.** `tests/test_state_quotas_leases.py`,
`tests/test_state_lifecycle_handoff.py`. `[model]`

## 2. Epoch fencing

Every lease carries a strictly-increasing generation (`epoch`) so a paused or
superseded owner cannot act on a lease that has moved on.

### INV-EF-1 — epochs are strictly increasing and unique

**Normative.** Every successful `claim` (new, renewal, or takeover) and every
`handoff` MUST stamp a fresh epoch strictly greater than every epoch issued
before it by that hub. Epochs MUST NOT be reused.

**Implementation.** `core/state.py:SynapseState._next_epoch` (monotonic
`_epoch_seq`), stamped at claim and handoff.

**Pinned by.** `tests/test_state_scope_epoch.py`, `tests/test_state_properties.py`.
`[model]`

### INV-EF-2 — a stale epoch is fenced out

**Normative.** When a `release`, `update_task`, `handoff`, or `save_checkpoint`
supplies an `epoch`, the operation MUST be refused unless it equals the claim's
current epoch. A superseded owner therefore cannot drop, mutate, hand off, or
checkpoint a lease that has since been renewed or moved. An operation that
supplies no epoch is checked only against the owner name. The epoch fences it
only when the hub requires fencing (INV-EF-4).

**Implementation.** `core/state.py` — the `epoch is stale` guard in `release`,
`update_task`, `handoff`, and `save_checkpoint`.

**Pinned by.** `tests/test_state_scope_epoch.py`,
`tests/test_state_lifecycle_handoff.py`. `[model]`

### INV-EF-3 — optimistic-concurrency version guard

**Normative.** Each claim carries a monotonic `version`. When `update_task`
supplies `expected_version`, the update MUST be refused unless it matches the
current version, so a stale writer cannot clobber a newer value. A successful
mutation MUST increment `version`; a fresh claim or a handoff MUST reset it.

**Implementation.** `core/state.py:SynapseState.update_task` (version CAS and
bump); reset in the `TaskClaim` constructed by `claim`/`handoff`.

**Pinned by.** `tests/test_state_lifecycle_handoff.py`. `[model]`

### INV-EF-4 — strict fencing requires the epoch (opt-in)

**Normative.** A hub started with `--require-fencing-epoch`
(`require_fencing_epoch=True`) MUST refuse, before any state change, a
`release`, `update_task`, `handoff` or `save_checkpoint` that supplies no
`epoch`. INV-EF-2 then covers every lease mutation, including one from a writer
that names no epoch at all. The shipped client MUST send the epoch of its own
current grant (`claim_granted` or `handoff_granted`) when the caller names none.
`expected_version` (INV-EF-3) stays optional even under this flag. Neither
check can fence a process that writes repository files directly.

**Implementation.** `core/handlers/leasing.py:_refuse_unfenced`;
`client/agent_lease_memory.py` (`AgentLeaseMemory`) holds the lease-epoch
memory, `client/agent_dispatch.py` records a grant, and
`client/agent_outbound_tasks.py` sends the epoch.

**Pinned by.** `tests/test_fencing_epoch.py`: on real hubs, an epoch-less
release from a superseded writer succeeds by default and is refused under the
flag, and the shipped client passes the flag.

### Which requests the epoch fences, and why the others are outside it

*Informative.* An epoch belongs to a lease, so only requests that act on an
existing lease can carry one:

- `release`, `task_update`, `handoff` and `checkpoint` (INV-EF-2, and
  INV-EF-4 under `--require-fencing-epoch`);
- a renewal that names `renew_epoch`. The hub refuses it unless the caller
  still owns the lease, the epoch is the lease's current epoch or the anchor of
  its uninterrupted same-owner, same-scope ownership (`ownership_epoch`), no
  protected custody is outstanding on the task, and the request repeats the
  original paths
  (`core/state.py:SynapseState.renew_claim`). A plain re-`claim` by the holder
  is checked by owner name and stamps a new epoch.

A new `claim` creates the epoch, so it has none to present. The other mutating
requests do not act on a lease, and an epoch would have to invent one. Each
family relies on its own retry and conflict rule instead, as listed in the
[delivery matrix](delivery-matrix.md):

- the progress ledger, findings, recall log, resources and native message
  records use `idem_key` apply-once;
- delivery steps bind `request_id`, `idempotency_key` and `mutation_id` to one
  delivery record. Any `request_id` or `task_id` repeated in stage evidence
  must agree with that record before retry lookup and during journal replay;
- attachments bind the content digest, the `upload_id` and each chunk's
  `offset`;
- identity rotation and pin reclaim name `expected_key_id`;
- a spend request uses an idempotency key scoped to caller, pool, window,
  seat, task and operation;
- a claim forwarded to another hub is applied under that hub's own `claim`
  rule;
- `guard_denial` only records evidence and changes no lease.

None of these rules fences a process that writes repository files directly.

## 3. Lease liveness

A lease is a liveness hint, not a durable reservation: a crashed agent MUST
eventually lose its claim.

### INV-LL-1 — a live claim's lease is always in the future

**Normative.** For every claim in the live registry, `lease_expires_at` MUST be
strictly greater than the time at which it is observed as live.

**Implementation.** `core/state.py` — leases are `ts + ttl`; expiry runs before
every read.

**Pinned by.** `tests/test_state_properties.py`, `tests/test_state_claims.py`.
`[model]`

### INV-LL-2 — expiry frees the task for takeover

**Normative.** Once a lease reaches or passes its expiry, a heartbeat, claim, or
snapshot at that time MUST drop it, and another agent MUST then be able to claim
the task. A retained checkpoint MUST survive the expiry for the next claimant.

**Implementation.** `core/state.py:SynapseState._expire_claims` (heap-driven,
epoch-fenced) and `expired_checkpoints`.

**Pinned by.** `tests/test_state_claims.py`, `tests/test_state_quotas_leases.py`.
`[model]`

### INV-LL-3 — every TTL is clamped into a bounded window

**Normative.** Every requested and default TTL MUST be clamped into
`[MINIMUM_TTL_SECONDS, MAXIMUM_TTL_SECONDS]`. A non-finite (`inf`/`nan`) request
MUST fall back to the default rather than fail open into an unbounded lease.

**Implementation.** `core/state.py:_clamp_ttl`, fed by `safe_float(..., finite=True)`.

**Pinned by.** `tests/test_state_claims.py`, `tests/test_claim_ttl_coercion.py`.
`[model]`

### INV-LL-4 — same-owner renewal is free

**Normative.** An owner renewing its own live claim (a same-owner, same-principal
`claim`) MUST be admitted without a quota charge, even at the live-claim cap,
subject to the normal scope-conflict checks. It MUST set expiry to the current
hub time plus the newly clamped TTL and stamp a fresh epoch. Requesting a shorter
TTL can shorten the previous expiry; renewal does not promise a non-decreasing
deadline. Renewal MUST NOT create a second hold on the task.

**Implementation.** `core/state.py:SynapseState.claim` (`same_principal` bypasses
the quota gate; the task's single entry is replaced in place).

**Pinned by.** `tests/test_state_quotas_leases.py`, `tests/test_state_claims.py`.
`[model]`

## 4. Journal-before-apply (durability)

With a durable journal (`--db`), a mutation's live effect MUST NOT become visible
before its authoritative event is committed.

### INV-JA-1 — publish only after commit

**Normative.** A durable claim-family mutation MUST apply to a private copy of
the state, append its event to the journal off the event loop, and publish the
new live state **only after** the append has committed. A concurrent reader MUST
never observe a provisional mutation whose event has not yet committed.

**Implementation.** `core/state_transaction.py:SerializedStateMutationActor.run`
— `deepcopy` → `mutate(candidate)` → context-preserving executor Future →
`state.publish_from(candidate)`.

**Pinned by.** `tests/test_claim_journal_atomicity.py`,
`tests/test_state_actor_shutdown.py`. `[model]` (the model
exercises the state-transition semantics; atomicity against a real journal is
pinned by the cited suite.)

### INV-JA-2 — a failed append publishes nothing

**Normative.** If the journal append raises, the candidate MUST be discarded and
the live state left unchanged: no grant, no wait, no checkpoint side effect. The
synchronous path MUST roll the touched task back to its pre-mutation snapshot.
A lease that expires during journal I/O MUST remain expired. Its retained
checkpoint MUST come from the captured snapshot, never a failed provisional
checkpoint mutation.

**Implementation.** `core/state_transaction.py` (actor error path;
`durable_state_transaction` restore-on-`BaseException`).

**Pinned by.** `tests/test_claim_journal_atomicity.py`,
`tests/test_state_actor_shutdown.py`.

### INV-JA-3 — cancellation waits for the authoritative outcome

**Normative.** A cancellation arriving while an append is in flight MUST wait for
the worker's authoritative commit before propagating, and MUST NOT close the
journal around an in-flight append or leave a committed event whose live state
was discarded. Repeated caller cancellation and normal event-loop shutdown
MUST preserve this ordering. An append failure MUST discard the candidate
before releasing the actor lock.

**Implementation.** `core/state_transaction.py` (retain the executor Future
independently of runner Tasks; shield and drain its authoritative outcome).

**Pinned by.** `tests/test_claim_journal_atomicity.py`,
`tests/test_claim_grant_recovery.py`, `tests/test_state_actor_shutdown.py`.

### INV-JA-4 — durability is split honestly by workload

**Normative.** The lease/claim family (`claim`, `release`, `task_update`,
`handoff`, `checkpoint`, and durable audit events) MUST commit at
`synchronous=FULL` (durable across an OS crash). High-volume chat and progress
MAY commit at `synchronous=NORMAL` (durable across an application crash). The
store MUST run in WAL mode.

**Implementation.** `core/persistence.py:EventStore.append_batch` (per-write
`PRAGMA synchronous=FULL` for `durable=True`, restored to `NORMAL`); durability
flags set per record in `core/journal.py`.

**Pinned by.** `tests/test_journal.py`, `tests/test_hub_persistence.py`.

## 5. Restart replay

### Pinned installation artifacts and sealed bytes

Trusted supervisors may use `capture_protected_install_artifact` to read one
independently enrolled absolute path. Every opened ancestor and the regular
artifact MUST be owned by UID and GID zero, without group/other write permission.
Traversal MUST refuse symlinks. Private artifacts MUST also refuse group/other
access. The complete bytes MUST match the enrolled lowercase SHA-256 within a
positive individual limit of at most 64 MiB. Returned content is immutable and
omitted from its value's representation; private bytes MUST stay out of logs.
This is capture-time evidence, not continued custody of the source pathname.

`capture_protected_install_artifact_set` requires an independently retained
complete declared path set and private subset. Missing, extra or duplicate pins
MUST refuse. The aggregate limit is positive and at most 1 GiB. Capture returns
the whole set in canonical path order, or raises without publishing a partial
set. It does not infer the manifest from the caller's pins or discover the
application's actual interpreter, loader, import, configuration and trust closure.

`retain_sealed_installation_artifacts` performs that capture before publishing
a read-only path-to-descriptor mapping. Linux memory files carry close-on-exec
and seals against content writes, growth, shrinkage and changes to the seal set.
Their shared inode seals also apply through duplicated descriptors. Consumers
MUST borrow descriptors only within the context and MUST NOT close or replace
them. The context closes every owned descriptor on normal or exceptional exit;
a failed or partial memory-file write MUST NOT publish a descriptor set.
Unsupported sealing profiles MUST refuse before accessing installation bytes.

Captured content and memory-file pages coexist during preparation, so operators
must budget for both copies and allocator overhead. Seals protect byte integrity,
not confidentiality or process isolation. Explicit descriptor handover, forked
or duplicated descriptors can retain access beyond the original context; their
custody and closure belong to the supervisor's process lifecycle. No executable
launch, UID separation, namespace/syscall policy, authority grant, secret
provisioning or complete installed-runtime qualification follows from these APIs.

The Linux profiles in `tests/fixtures/protected_install_artifacts_linux.py`,
`protected_installation_set_linux.py` and `protected_sealed_installation_linux.py`
exercise actual root-owned public OS bytes, kernel seals, explicit child handover,
close-on-exec and resource-limit cleanup. Portable owning modules test enrollment
shape and modeled support guards. Public OS examples are mechanics fixtures;
they do not qualify a complete application installation or private credentials.

#### Native installation artifact APIs

::: synapse_channel.core.protected_write_install_artifacts.ProtectedInstallArtifact

::: synapse_channel.core.protected_write_install_artifacts.capture_protected_install_artifact

::: synapse_channel.core.protected_write_installation_set.ProtectedInstallArtifactPin

::: synapse_channel.core.protected_write_installation_set.capture_protected_install_artifact_set

::: synapse_channel.core.protected_write_sealed_installation.retain_sealed_installation_artifacts

### Native process and mount observations

These Linux APIs are components for an independently supervised writer. They do
not install accounts, a supervisor or a recovery service.

`capture_protected_cgroup_controls` traverses retained directory descriptors to
the actual cgroup v2 root. It captures control ownership and ordinary-domain
type; `verify_protected_cgroup_controls` refuses non-root or writable migration
and delegation controls. Parsed bytes alone establish representation, not
kernel origin or physical custody.

`capture_protected_writer_subtree` binds the current process membership to the
retained subtree inode. `inspect_protected_writer_subtree` samples recursive
population and freeze state without signalling. `stop_protected_writer_subtree`
requires the independently enrolled identity and a finite deadline, writes
`cgroup.kill`, then waits for observed recursive emptiness. The caller MUST
exclude new admission and migration throughout stop and recovery. An empty
sample or a missing leader PID alone MUST NOT release recovery custody.

Kernel capture reads one process-status sample. It cross-checks the real,
effective and saved IDs and supplementary groups against current process
credentials, and retains filesystem IDs, capabilities, no-new-privileges and
seccomp state from that sample. It does not detect later capability or
filesystem-ID changes; the caller must keep credential state fixed throughout.
Descriptor, subtree, namespace and mount-table comparisons refuse changes
observed across their capture. Verification requires the exact independently
enrolled profile, root-owned migration controls, a read-only base and the exact
private data-only writable mounts. It does not authenticate a caller-constructed
observation or independently certify the installation and syscall programme.

`inspect_protected_writer_mount_targets` requires exact retained mountpoint
descriptors, private leaf ownership and root-owned non-writable ancestors.
`apply_protected_writer_mount_restrictions` MUST run only inside an already
separate, single-threaded trusted root-stage child. It recursively makes the
base and submounts private/read-only, then clears read-only only for the exact
enrolled data mounts while setting nosuid/nodev/noexec. It refuses the retained
host namespace and has no legacy remount fallback. A partial failure MUST abort
the child; borrowed descriptors remain owned by the supervisor. The result is
root-stage observation, never proof of the later dedicated writer's admission.

The explicit Linux profiles require procfs, cgroup v2, a systemd user session
and Bubblewrap. Owned transient groups and private namespaces test real
population, termination, descriptor races and mount changes. Controlled
malformed files are bound only in disposable private namespaces to exercise
capture refusals; those files are not represented as genuine kernel evidence.
Successful component tests do not qualify a complete installed authority.

#### Native process and mount APIs

::: synapse_channel.core.protected_write_cgroup_parsing

::: synapse_channel.core.protected_write_cgroup_controls

::: synapse_channel.core.protected_write_subtree

::: synapse_channel.core.protected_write_subtree_stop

::: synapse_channel.core.protected_write_mounts

::: synapse_channel.core.protected_write_kernel_boundary

::: synapse_channel.core.protected_write_mount_attributes

### Durable protected execution evidence

The library execution driver requires native Linux `openat2`; it does not use
portable path-resolution fallbacks. It durably consumes the exact prepared begin once,
before dispatching its declared file operations. Replayed or conflicting
consumption performs no filesystem operation. Each started step has one ordered
result bound to its predecessor and immutable observation bytes. A crash or
failure leaves the retained frontier uncertain; inspection cannot authorize a
retry, rollback, cleanup or settlement.

`inspect_protected_execution_frontier` reads that exact completed prefix and its
first missing, started, failed or unknown step. Undeclared keys and records beyond
the frontier refuse. Observation verification additionally checks closed canonical
bytes, exact operation and postcondition bindings, enrolled roots and physical
identity continuity, including root aliases, creation, rename and absence.
Final-state comparison is a separate sequential descriptor check, requiring
independent writer quiescence and namespace custody before settlement.

`ProtectedWriterSequence` retains a private credential-bound file and serializes
allocations across threads and processes. A value is persisted before return;
restart reopens the same inode and cannot reset its floor. Missing, replaced,
damaged or exhausted state refuses. The operator must enroll creation for a new
writer key/incarnation rather than recreate a lost counter for an old credential.
Its closed version-two record checksums the credential binding and entire
counter. A torn or damaged record refuses before issuing another value; it
cannot fall back to an older value or automatically repair/reset state.
This requires a filesystem honoring `fsync` and independent file custody;
the checksum does not authenticate a maliciously rewritten valid record.
A damaged counter permanently refuses that incarnation, including after reopen.
Recovery means independent enrollment of a new key/incarnation and fresh counter
location, retaining the damaged record; it never means repairing or resetting
the old credential's floor.

The disposable Linux x86-64 writer may install the irreversible descriptor filter
after closing unapproved descriptors and before target access. It denies native
ancillary-message, io_uring and `pidfd_getfd` entrypoints, synchronizes existing threads and is
inherited by descendants; incompatible ABIs refuse or terminate. Existing outside
holders and pre-existing kernel polling rings remain deployment obligations.
These APIs are library mechanisms, without a new wire handler or installed
supervisor. The native profiles in the
[contributor guide](https://github.com/anulum/synapse-channel/blob/main/CONTRIBUTING.md) exercise
actual kernel and storage behaviour; they do not prove isolated installation.

::: synapse_channel.core.protected_write_execution_journal

::: synapse_channel.core.protected_write_execution_observations

::: synapse_channel.core.protected_write_sequence

::: synapse_channel.core.protected_write_descriptor_filter

### Kernel-checked execution composition

`execute_kernel_checked_protected_write` binds the prepared admission to the
existing durable driver, a concrete signed current-status client and the
enrolled immutable execution-evidence store. Evidence operation limits MUST
equal the prepared limits. The copied root-descriptor mapping MUST contain
exactly the enrolled root names; each fresh capture MUST match the prepared
device/inode identities and the independently enrolled kernel policy.

The composition supplies fresh actual capture at every driver isolation check,
including before consumption and immediately before an effect. It does not
accept a caller-provided positive isolation predicate. The driver retains its
one-time consumption, ordered step history, bounded evidence readback and
uncertain-frontier semantics. Borrowed descriptors and stores remain caller
owned on both success and refusal.

The caller MUST run this API only inside an independently qualified trusted
writer launch. The expected kernel policy, authority endpoint and verification
key, persistent sequence source, execution journal, root and subtree
descriptors MUST be enrolled independently of the writer's own declarations.
Source integrity, separate principals, syscall confinement, descriptor custody
and exclusion of outside writable holders remain launch obligations. Signed
current status is a point-in-time read, not revocation fencing. This API
installs no writer or service and grants no settlement or recovery permission.

When configured with `MessageAuthKey`, `ProtectedWriteCurrentStatus` retains a
symmetric HMAC-SHA256 key for the authority response, held by the trusted writer. A
verified response does not establish non-forgery against that writer. Request
binding, freshness and replay checks remain necessary, but they do not turn
shared-key authentication into independent authority attestation.

An explicitly enrolled `EventSignatureKey` selects public-key verification
through the existing Ed25519 event-signature verifier instead. The public-key
profile requires the current domain-separated signature version and MUST refuse
legacy domain-less version-one event signatures. The authority uses
`sign_event_frame`; the writer supplies the public verification entry and
its response replay cache, without receiving the authority's private key. The
result still MUST match the original request digest, authority, continuity,
session, enrolment revision and exact begun reservation. A wrong key, sender,
expired or revoked key, replay or other signature profile refuses the read;
verification never falls back to HMAC. This profile requires the `encryption`
extra and changes neither request authentication nor the seven-verb state
machine. Independent key provenance, signer/process isolation and physical
writer custody MUST still be qualified separately.

The [Linux profiles](https://github.com/anulum/synapse-channel/blob/main/CONTRIBUTING.md#kernel-checked-execution-and-authority-ipc-profiles)
exercise pre-effect refusal, signed status under the descriptor filter, durable
enrolment revocation, delayed-begin refusal and owned process cancellation.
Their component results do not certify an installed writer profile.

::: synapse_channel.core.protected_write_kernel_execution

### Protected frontend control channel

An optional private Unix channel separates the protected WebSocket frontend
from the existing authority ingress. `ProtectedWriteControlServer` opens one
logical `ProtectedWriteRequestSession` per admitted connection, using the same
live enrolment registry, durable nonce ledger, seven handlers and mutation
actor as direct `ProtectedWriteTransport` connections. It creates no second hub,
state or journal. `ProtectedWriteControlGateway` forwards the client's original
UTF-8 request text; the authority independently decodes it, reconstructs its
canonical form and verifies the existing client proof before dispatch. A
frontend-supplied parsed object or authentication assertion grants nothing.

The supervisor independently enrols each process pair's actual Linux PID,
UID and GID, authority continuity and frontend incarnation. Both endpoints
check `SO_PEERCRED` before exchanging commands. It must also retain process
lifetime, the endpoint's complete ancestry and ACLs, and descriptor custody;
these library checks alone do not exclude PID reuse or qualify separate roles.
Operator enrolment issue/revoke control stays on its existing authority-owned local
Unix listener, with the original operator's kernel credentials. It is never
relayed through this frontend. Ordinary hub frames, unsigned client intent and
unknown operation families are refused by the protected channel.

The private `synapse.protected.frontend-control.v1` envelope is length-prefixed
with a four-byte big-endian byte count. Its closed fields are `schema`, `kind`,
`authority_continuity`, `frontend_incarnation`, `connection_id`, `sequence` and
`data`. The authority mints a fresh 256-bit `connection_id` in a `hello` at
sequence zero. Each `request` and its `result` use the next positive integer
sequence on that same connection. A bound `refused` carries empty data and
terminates the channel; no exception text is forwarded. Unknown fields,
duplicate keys, nonfinite or out-of-profile numbers, lone surrogates, foreign
bindings and wrong sequences refuse before dispatch. Embedded request text is
not normalised by the frontend. Existing protected request limits and numeric
rules apply again at authority admission, including strict number spellings.

`ProtectedWriteControlPolicy` requires explicit positive byte, string, depth,
node, deadline, connection and aggregate application payload ceilings. The
server refuses a policy whose decoded string budget is smaller than the
authority's original request/result byte limit, or whose envelope cannot hold
six times that limit plus its exact fixed fields and maximum-correlation
overhead. This conservative bound covers ASCII escape expansion before any
handler can run. Unexpected result encoding or delivery failure after handler
invocation aborts the channel as an unknown outcome; it is never a `refused`
message. Direct transport likewise reports post-invocation handler/result or
enrolment-recheck failures as unavailable (1011), rather than request refusal
(1008). A refusal qualifies only before invoking a handler, or when an
authority-owned `ProtectedWriteRefusalError` proves that the requested mutation
never committed. Recovery marks its synchronous checks and I/O-free response
builders with `protected_write_pre_commit`; a failed journal builder rolls
back before that refusal propagates. This adapter does not enclose awaits or
storage completion. Generic handler, journal and post-handler failures remain
unknown. A frontend cannot supply a refusal marker or a pre-commit assertion.
After sending a request, the client classifies malformed, foreign or
misdirected private replies as unknown too. Only a complete `refused` envelope
with the expected authority/process binding, connection and sequence proves
a known refusal; a generic decoding error does not.
A refusal concerns this invocation only. It never clears an earlier unknown
outcome for the same operation identity; inspect the original durable record.
Only dispatch can propagate the explicit pre-commit refusal. Post-dispatch
validation always stays unknown, including a refusal marker raised by a
registry callback after the requested mutation committed.

The aggregate reservation includes one maximum envelope in each direction per
connection; kernel and WebSocket buffers remain separate listener admission
obligations. There is one pending request per connection and no pending queue.
These are policy ceilings independent of hardware; host admission may only
lower them. Frontend listeners must separately bound external connection
capacity, frame size, receive queue, handshake and close deadlines.

The authority selects the connection and correlation of every response. The
client adapter refuses foreign or stale results. End clients still verify the
authority signature and exact request binding: a compromised frontend can
observe, drop, delay or misdeliver plaintext, so availability and confidentiality
remain frontend-trusted. Private routing metadata alone cannot certify what a
compromised process sends on an external socket.

Use `ProtectedWriteControlServer.serve` with an independently prebound native
socket that is not yet listening, and `open_protected_write_control` for an
owned client context. Listening starts inside the authority so the connecting
frontend observes that process's kernel credentials. Server
shutdown stops accepts, invalidates admission, cancels and drains its owned
requests before caller-owned stores close. Cancellation or a missing response
can leave an admitted mutation durable; inspect its original operation identity
instead of retrying it. Closure is terminal for these objects. This component
launches no actor and offers no replacement or restart API. Before any later
replacement launch, a supervisor must separately prove the previous actor has
ended; control-session mechanics do not satisfy that requirement.

The [native frontend tests](https://github.com/anulum/synapse-channel/blob/main/CONTRIBUTING.md#protected-frontend-control-tests)
exercise process transport and durable authority behaviour. Same-UID component
tests do not establish installed multi-role isolation, signer custody, an
ordinary coordination frontend split or whole-runtime qualification.

::: synapse_channel.core.protected_write_request_session

::: synapse_channel.core.protected_write_refusal

::: synapse_channel.core.protected_write_control_policy

::: synapse_channel.core.protected_write_control_wire

::: synapse_channel.core.protected_write_control_server

::: synapse_channel.core.protected_write_control_client

::: synapse_channel.core.protected_write_control_gateway

### Finite runtime qualification evidence

The source-checkout `tools.protected_runtime_probe` workflow prepares and checks
one finite disposable guest attempt. It is separate from the installed library
entry point above. Its public preparation and analysis commands expose their
arguments without starting a guest:

```bash
python -m tools.protected_runtime_probe.prepare --help
python -m tools.protected_runtime_probe.instrumentation_analysis --help
```

Preparation binds the source capsule, dependency bytes, bootstrap and a fresh
per-attempt guest UUID. The independently reviewed launcher, guest identity,
readonly seed, private disks, evidence return and resource envelope MUST also
match before execution. A prepared packet or a printed guest-side command is
not launch authority. Refusal or failed cleanup MUST preserve uncertainty and
held inputs; it grants no automatic retry, repair or cleanup permission.

| Evidence surface | What it checks | What it does not establish |
| --- | --- | --- |
| Default host-tools prerequisite packet | Its enrolled native prerequisites and finite role-boundary observations | A captured complete runtime or an installed service |
| Captured-runtime packet | Exact captured executable, import closure and package/wheel provenance | Permission to substitute host Python or admit a different source |
| Instrumented captured-runtime attempt | Six process contexts bound to exact enrolled collector and output bytes | An uninstrumented resource/performance result or whole-runtime acceptance |
| Ordinary recording analysis | Report, capsule, sealed dataset and current-source associations before combining private working copies | A protected-operation grant, physical recovery custody or deployment authority |
| Windows/macOS portability artifact | Actual branch observations bound to the successful producer, platform and committed source | Linux peer credentials, native role isolation or whole-scope qualification |

Recording changes the controller's inherited file-size limit and the authority's
shutdown profile; the report MUST keep those differences with the result.
Instrumentation storage exhaustion is an instrumentation error, not a product
result. Bootstrap admission, readonly recapture, collector startup and final
sealing/publication are explicitly outside the recorded coverage scope.
Registered sources and sources with executed arcs MUST remain distinguishable.

Linux indexed CI retains actual probe child observations separately from the
mandatory kernel-writer directories, then binds the combined data in its shard
artifact. The complete application coverage gate applies to `src/synapse_channel`;
it is not a coverage qualification of the probe tools. Portability artifacts
likewise carry observation data without claiming whole-scope coverage. A consumer
MUST check the producer result, source hashes, configuration, platform and data
digest before using either kind of observation; another head or platform is not
an interchangeable result.

The [finite qualification procedure](https://github.com/anulum/synapse-channel/blob/main/CONTRIBUTING.md#finite-linux-runtime-qualification)
defines prerequisites, collection and failure retention. These finite results
do not establish an installed supervisor, writer, recovery service or authorised
read service, complete consumer migration, settlement custody, revocation fencing
or independent action-control admission.

### Known-state recovery inputs and evidence

`inspect_protected_recovery_snapshot` compares every enrolled path with the
exact retained execution prefix. An uncertain step may match its known before
or after state; an undeclared physical effect, partial bytes, changed inode or
unmodelled parent refuses. Root aliases and planned absent children retain their
checked physical ancestry. File and evidence reads have independent aggregate
budgets. Collection is sequential: the supervisor MUST establish and retain old
writer quiescence and filesystem custody before inspection. A matching after
state proves the declared postcondition, not which writer produced it.

`collect_protected_recovery_evidence` stores a closed canonical parent/begin-bound
packet in the enrolled immutable evidence store. `read_protected_recovery_evidence`
reads it without consulting live files and compares the original admission,
begin, execution-start hash, frontier and every completed-prefix digest with the
retained journal. Later journal progress invalidates an older packet. A retained
packet remains historical if current files later change; its digest is not a
current-custody or quiescence receipt.

`prepare_protected_recovery_candidate` checks a fresh-claim child proposal against
those retained observations, the parent's enrolled project/domain, explicit
per-path effects, parent bindings and bounded immutable content. Unknown names
cannot acquire permission from a prefix. It performs no I/O and grants no
admission, begin or custody transfer.

Inside the authority actor, `verify_protected_recovery_admission_inputs` requires
the exact current blocked parent, unchanged candidate bytes and authority domain.
It is one check inside a separate recovery verifier; physical custody MUST still
be established independently. `ProtectedWriteRecoverHandler` rechecks authenticated
service enrollment and a distinct current writer, then uses the sole durable
actor for request-key conflict handling and atomic recovery finalization. Its
operator-enrolled recovery verifier is mandatory. Refusal preserves parent
custody and journals; reusing an admission key produces a signed, request-bound
conflict before the physical verifier runs.

The handler is an explicit embedding API. These mechanisms register no default
listener, install no recovery service and do not make an uncertain old writer
safe to resume. The [native profiles](https://github.com/anulum/synapse-channel/blob/main/CONTRIBUTING.md#known-state-recovery-profiles)
exercise actual kernel/storage behaviour and the existing authenticated loopback
transport; their result is not installed-role or independent physical-custody
qualification.

::: synapse_channel.core.protected_write_recovery_snapshot

::: synapse_channel.core.protected_write_recovery_evidence

::: synapse_channel.core.protected_write_recovery_candidate

::: synapse_channel.core.protected_write_recovery_admission_inputs

::: synapse_channel.core.protected_write_recover_handler

### Retained filesystem observations

`inspect_protected_file` observes a path relative to an enrolled borrowed root
descriptor. `hold_protected_path` retains the exact observed root, ancestors
and optional target without creating or truncating anything. Both accept the
keyword-only `require_openat2`, defaulting to `False` for their existing POSIX
diagnostic contract. When `True`, inspection MUST verify each opened ancestor
and leaf through Linux `openat2` before reading target bytes. Retention MUST
repeat that restricted identity check during revalidation. Unsupported kernels
and userspaces MUST refuse instead of using a weaker opener.

The native profile requires 64-bit `x86_64` or `aarch64` Linux. Resolution uses
`RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS | RESOLVE_NO_XDEV`, compares parent and
leaf device/inode identities, and refuses a present leaf when absence was
expected. Descriptor inputs must be exact nonnegative Python integers in the
C `int` range, preventing ABI truncation to another open descriptor. Every
temporary kernel reference is closed on success and refusal.
Borrowed descriptors remain owned by the caller. This profile does not mount,
create, remove, chmod or write a target.

`ProtectedPathDescriptors.read_bytes()` returns immutable bytes only for an
existing, single-link regular file matching the enrolled size, digest, identity
and mode, under the explicit byte budget. It uses `pread`, preserving the
caller's file offset. It then revalidates the retained chain and content before
returning. A closed context, absent or directory target, changed attachment,
ownership, bytes, observed metadata or exhausted budget MUST refuse. A detached
external root pathname cannot redirect the captured data to a lookalike root.

Compatibility: existing function arguments and the descriptor value's existing
positional field order are preserved; its new internal kernel option is
keyword-only. Capturing bytes adds a final full revalidation read and retains
up to the selected content budget in memory. Operators must select budgets
appropriate to their process resources. No published performance guarantee is
made for this newly exposed primitive.

These values and file descriptors do not grant write or read authority. Current
admission/custody, authenticated service ordering, complete domain validation
and operating-system isolation of bypass writers remain separate requirements.
The checks narrow observation races; they cannot atomically exclude an
unconfined process from changing multi-component filesystem state.

Portable API contracts are exercised in `tests/test_protected_write_descriptors.py`,
`tests/test_protected_write_inspection.py`, `tests/test_protected_write_openat2.py`
and the preparation integration tests. Actual Linux syscall, procfs, inotify
and independent-mutator cases are collected explicitly from
`tests/fixtures/protected_paths_linux.py`; every Linux CI Python lane runs that
complete profile together with default collection. The coverage lane measures
their union in the same invocation before evaluating the existing floor.

#### Native retained-path APIs

::: synapse_channel.core.protected_write_openat2.verify_protected_openat2_path

::: synapse_channel.core.protected_write_inspection.inspect_protected_file

::: synapse_channel.core.protected_write_descriptors.hold_protected_path

::: synapse_channel.core.protected_write_descriptors.ProtectedPathDescriptors

### Durable protected-session enrollment

Protected-session enrollment belongs to the existing `SynapseHub` state,
`SerializedStateMutationActor` and `EventStore`. Issue and revoke MUST append
with `durable=True` before publishing their candidate. A failed append MUST
publish nothing; cancellation follows the actor's authoritative-outcome rule.
Replay reconstructs the complete issue/revoke prefix before protected work.
Missing protected-write configuration, a filtered prefix, unsupported schemas,
unknown protected events, reused identifiers and revocation without a live
predecessor MUST refuse reconstruction.

The closed `synapse-protected-write.enrollment.v1` issue schema retains the
session's authority, principal, target, revision, transaction, proposal digest,
verbs, expiry, writer incarnation, key ID and key fingerprint. Revocation
retains its schema and exact session ID. Neither event carries secret bytes.
Session IDs, key IDs and domain-separated key fingerprints cannot be reused,
even after revocation. A principal with an unrevoked writer incarnation cannot
receive a second one. Expiry withdraws admission but does not replace explicit
revocation of the old incarnation.

`ProtectedSessionScope` validates metadata without constructing a credential.
`ProtectedEnrollmentRecord` adds retained key identity and revocation.
`ProtectedSessionEnrollment` binds that scope to the actual operator-held key.
Projection requires an unexpired, unrevoked record, a finite trusted time and
the matching unrevoked single-principal key. Missing or changed retained keys
produce no usable enrollment.

`ProtectedEnrollmentControl.issue_from_metadata` accepts only the scope fields
and `key_id`, with sorted unique verbs and an explicit `writer_incarnation`
field. It binds them to an already retained key indexed by session ID. The
caller MUST authenticate the operator before invoking issue or revoke. This
primitive does not expose an operator listener or establish account/key
isolation. An admission handler MUST use the current projection and recheck
it under the authority actor before mutation.

Migration: `ProtectedSessionEnrollment` preserves its twelve original
positional parameters. `writer_incarnation` is keyword-only. Signed `begin`
and `settle` now require a nonempty server-side incarnation equal to their
existing body field. Callers enabling those verbs must bind the enrollment at
issue time. Other verbs retain their existing scope checks. No wire field or
protocol version changes in this delivery.

The authority implementation is Python. Native clients continue to use the
existing signed envelope; no client-side journal or parallel grant registry is
introduced. Behavioral evidence is in
`tests/test_protected_write_enrollment_control.py`,
`tests/test_protected_write_enrollment_journal.py`,
`tests/test_protected_write_session_scope.py` and
`tests/test_protected_write_session_auth.py`. These exercise actual SQLite
reopen/replay, issue races, failed appends, signed admission and durable revoke.

#### Native enrollment APIs

::: synapse_channel.core.protected_write_session_scope.ProtectedSessionScope

::: synapse_channel.core.protected_write_session_auth.ProtectedSessionEnrollment

::: synapse_channel.core.protected_write_enrollment_journal.ProtectedEnrollmentRecord

::: synapse_channel.core.protected_write_enrollment_control.ProtectedEnrollmentControl

A hub restart MUST reconstruct authority from the log, and MUST NOT resurrect
state the live hub would have bounded away.

### INV-RR-1 — replay rebuilds live authority

**Normative.** On startup a journalled hub MUST rebuild its claims, task
lifecycle, checkpoints, blackboard, and idempotency guard by replaying the
event log, and MUST expire any lease already past its expiry at restart time.

**Implementation.** `core/hub.py` (`seed_hub_state`) over
`core/journal_replay.py:replay`.

**Pinned by.** `tests/test_hub_persistence.py`, `tests/test_journal.py`.

### INV-RR-2 — bounded caps are re-applied on replay

**Normative.** Replay MUST re-apply the live bounds — blackboard note caps,
bounded chat history, and the mailbox identity cap — so a restart cannot
reconstruct an unbounded in-memory view from an append-only log.

**Implementation.** `core/journal_replay.py:replay` → `core/ledger.py:restore_progress`
(three drop passes), bounded history seed, `mailbox_pending` LRU restore (the
journal's mailbox mentions, watermarks and role bindings replayed in order, from
the stored mentions rather than the chat bodies).

**Pinned by.** `tests/test_journal.py`, `tests/test_hub_state_seed.py`,
`tests/test_mailbox_restore_order.py`.

### INV-RR-3 — denial evidence is audit-only on replay

**Normative.** `claim_denial` and `guard_denial` events are durable audit
records only. During replay they MUST NOT create or alter any lease; they survive
restart as evidence and nothing more. Operator-relay and identity-pin-reclaim
audits likewise MUST NOT create or alter a lease. A validated pending inbound
operator-relay audit MAY restore only the separate two-person approval ledger as
specified by INV-RR-4.

**Implementation.** `core/journal_replay.py:replay` (no registry branch for the denial
kinds; they fall through untouched).

**Pinned by.** `tests/test_claim_denial_evidence.py`, `tests/test_journal.py`.

### INV-RR-4 — pending relay quorum restores without restoring approval

**Normative.** A journal-backed two-person relay ledger MUST restore a pending
first principal only from a complete inbound `pending` audit. A terminal audit
for the same action/namespace/task MUST clear it. Outbound, malformed, or
contradictory evidence MUST NOT create or retain a quorum, and replay MUST NOT
restore an approved verdict. A second principal still MUST pass current peer,
scope, and namespace-ownership authorization before the action applies.

**Implementation.** `core/journal_replay.py:replay` folds operator-relay audit rows
through `core/operator_relay_approval.py:RelayApprovalLedger.restore_audit`;
`core/hub_state_seed.py` publishes the bounded reconstructed ledger.

**Pinned by.** `tests/test_operator_relay_approval.py`,
`tests/test_hub_state_seed.py`, `tests/test_hub_operator_relay.py`.

### INV-RR-5 — durable event kinds are append-only

**Normative.** A released `EventKind` value MUST NOT be removed, renamed or given
another value. Every journal an older release wrote still names it, and a
multi-hub follower relies on an older hub sending only kinds every newer Core
still knows. A kind that is no longer written MUST be deprecated by keeping it.
A new kind is appended.

**Implementation.** `core/journal.py:EventKind`; the recorded kinds are in
`tests/fixtures/released_event_kinds.json`, complete at 0.99.70.

**Pinned by.** `tests/test_event_kind_append_only.py`.

## 6. Crash, reconnect, and partition semantics

### INV-CR-1 — a retried mutation applies once

**Normative.** On a journal-backed hub, a reconnecting agent that carries an
`idem_key` on a covered mutation MUST have its authoritative events and exact
response committed in one FULL-durability SQLite transaction. Covered mutations
include the claim family, resource offers, guard-denial evidence, and task-board
declare, update, and progress writes, accepted memory writes, and authorized
single-person or two-person operator-relay verdicts. The operation key MUST be
namespaced by the authenticated sender and normalized message type. An identical retry MUST replay
the stored response without a second mutation, including after restart. Reusing
that operation key with a different canonical request digest MUST return a stable
value-free `idempotency_conflict` and apply nothing. Operation rows are retained
indefinitely in this release. Keyed and unkeyed writes to the same in-memory
subject MUST share one serialized candidate-publication boundary, so a write
cannot be lost behind an in-flight durable commit. If cancellation arrives after
commit, every live in-memory projection covered by that commit MUST publish before
cancellation propagates. Unkeyed operations remain at-least-once; a hub without a
journal provides process-local response suppression only. Epoch/version checks
coordinate protocol clients but do not fence a process that writes repository
files directly.

**Implementation.** `core/atomic_operations.py`,
`core/persistence.py:EventStore.commit_operation`,
`core/state_transaction.py:SerializedStateMutationActor.run_atomic`, and
`core/hub_ledger_guard.py`; the operator-relay handler re-runs current transport
authorization before replay, and the typed ledger client plus `synapse task`
commands expose stable keys without generating replacements across manual retries.

**Pinned by.** `tests/test_atomic_operations.py`,
`tests/test_atomic_operation_handlers.py`,
`tests/test_atomic_operation_killpoints.py`, `tests/test_idempotency.py`, and
`tests/test_hub_ledger_guard.py`, `tests/test_hub_operator_relay.py`.

### INV-CR-2 — handoff is atomic

**Normative.** A `handoff` MUST transfer ownership directly to the recipient with
no release/re-claim window in which a third agent could grab the task. The moved
claim MUST keep its scope, status, and checkpoint, MUST be stamped with a fresh
epoch (fencing the giver out), and MUST reset the version for the new owner. A
handoff MUST also honour file-scope mutual exclusion (INV-ME-2): it MUST be
refused when the moved scope collides with a live claim held by an agent *other
than the recipient*, so a transfer can never hand the recipient files a third
party still holds. The recipient's own overlapping claims never block the move.

**Implementation.** `core/state.py:SynapseState.handoff` (fresh epoch, version
reset, and the same `_scope_conflict` guard the claim path uses, evaluated
against the recipient).

**Pinned by.** `tests/test_state_lifecycle_handoff.py`,
`tests/test_handoff_scope_conflict.py`, `tests/test_state_properties.py`. `[model]`

### INV-CR-3 — a re-claimed task resumes from its checkpoint

**Normative.** A task taken over after its lease lapses MUST resume from its last
saved checkpoint rather than restarting; a normal `release` (task finished) MUST
drop the retained checkpoint so a later unrelated claim of the same id does not
resurrect stale resume state.

**Implementation.** `core/state.py` (`expired_checkpoints` carried across expiry;
cleared on `release`).

**Pinned by.** `tests/test_state_claims.py`, `tests/test_state_lifecycle_handoff.py`.
`[model]`

### INV-CR-4 — a contested namespace fails closed

**Normative.** When the configured assertion feed reports two hubs owning a
namespace (a known partition), the ownership resolver MUST contest and refuse every grant rather than allow a
conflicting one. An ungoverned namespace (no assigned owner) MUST also grant
nothing. (Cross-host safety is stated fully in §9.)

**Implementation.** `core/namespace_ownership.py:resolve` (`CONTESTED` and
`UNGOVERNED` outcomes, deny-by-default).

**Pinned by.** `tests/test_namespace_ownership.py`,
`tests/test_hub_claim_forwarding.py`.

### INV-CR-5 — a disconnected holder keeps its claims only for the lease window

**Normative.** A claim MUST survive its holder's disconnect. While the holder has
been offline for less than the hub's lease window (`lease_offline_ttl`, default
3600 s, the window name-ownership leases use), a conflicting claim MUST be refused.
The state snapshot MUST mark the claim with `holder_online: false` and
`holder_offline_seconds`. Once the holder has been offline for the whole window,
the next claim attempt on the hub MUST release all of that holder's claims first,
evaluating live socket presence and the monotonic clock under the hub's
serialized state-mutation lock so a holder that reconnected while waiting on
the lock is not evicted. Each release MUST be journalled as an ordinary release
in one atomic durable batch transaction, so replay agrees even if persistence
fails mid-batch, and MUST be announced with `released_by: "hub:holder-offline"`. A holder that
reconnects inside the window resets it. After a hub restart the window runs from
hub start. The lease TTL remains the upper bound.

A claim the owning hub granted on a peer hub's forward is held by a claimant
connected to that peer, never to the owner, so its holder for this rule MUST be the
forwarding peer: the claim stands while that peer is connected, and the window runs
from the peer's departure. The owner MUST record the forwarding peer with the claim
in its journal, so a restart keeps the binding, and the state snapshot's holder
marks MUST follow the same holder. A claimant that renews directly on the owner
becomes a local holder.

**Implementation.** `core/claim_holder_presence.py` (`liveness_subject`), called from
`handlers/leasing.py:handle_claim` and `handlers/multihub_claim.py`; departures from
`hub_connection.py:unregister` and, when an operator takes the name away, from
`hub_clients.py:revoke_name`; state marks in `handlers/snapshots.py`; the
forwarding peer recorded as `TaskClaim.via_peer` (`core/state_models.py`).

**Pinned by.** `tests/test_claim_holder_presence.py`,
`tests/test_federated_claim_liveness.py`, `tests/test_hub_identity_enrollment.py`.

## 7. Per-verb delivery guarantees

Delivery guarantees differ by verb, on purpose, and the difference is normative.
[The delivery matrix](delivery-matrix.md) lists every request type with its
delivery, retry key, clock and durable record.

### INV-DG-1 — chat is at-least-once; a named retry is accepted once

**Normative.** Chat delivery is at-least-once. The hub MUST NOT consume `idem_key`
for chat. A sender that may retry SHOULD carry a printable `client_msg_id`; the
hub MUST echo it on every copy. Once a copy from a directly connected sender has
reached a live recipient (or a peer hub's forward outbox), the hub remembers its
`(sender, client_msg_id)` in process memory for at most 24 hours and 4096 pairs.
A later chat with that pair and the same content MUST NOT be stored, journalled or
delivered again: the hub answers the sender with a `system` frame carrying
`duplicate: true`, the `client_msg_id` and the first copy's `msg_id` (and `seq`).
The same pair with different content MUST be refused. A retry of a chat that
reached nobody is a redelivery attempt and MUST be routed again. A chat without a
`client_msg_id` keeps plain at-least-once delivery. Receivers SHOULD still
deduplicate by `(sender, client_msg_id)`: a retry after a hub restart or outside
the retention, and copies arriving by other paths, are not covered. `client_msg_id` MUST
NOT be treated as authentication.

**Implementation.** `core/handlers/messaging.py` (`_normalize_client_msg_id`,
`route_chat`); `core/chat_dedupe.py`; `CHAT` is absent from
`hub_ledger_guard.py:_MUTATING_TYPES`.

**Pinned by.** `tests/test_hub_core_chat.py`, `tests/test_chat_dedupe.py`.

### INV-DG-2 — keyed coordination verbs are apply-once

**Normative.** `claim`, `release`, `task_update`, `handoff`, `checkpoint`,
`guard_denial`, resource mutations, `ledger_task`, `ledger_task_update`, and
`ledger_progress` carrying an `idem_key` MUST obey the journal-backed atomic
apply-once boundary in INV-CR-1. Their transport may still be retried; their
committed effect and canonical response cannot separate. Unkeyed requests remain
at-least-once.

**Implementation.** `core/hub_ledger_guard.py:_MUTATING_TYPES`, the covered
handlers, and `core/persistence.py:EventStore.commit_operation`.

**Pinned by.** `tests/test_atomic_operation_handlers.py` and
`tests/test_atomic_operation_killpoints.py`.

### INV-DG-3 — a directed message dead-letters rather than vanishing

**Normative.** A directed message that matches no consume-live recipient MUST
be recorded in the bounded dead-letter diagnostic ledger. With a durable journal,
its chat event MUST remain available for replay while retained. A reconnecting
mailbox receiver MUST be able to request the retained directed backlog it missed,
bounded by a monotonic
receiver watermark it advances by acknowledging (`ack`) or by a registration
`since_seq`. A registration that sends `mailbox_cursor` `"absent"` and omits
`since_seq` MUST NOT replay that identity's personal history: the hub anchors
at the journal tip and names the pending count in `mailbox_pending_before` on
the `mailbox_anchor` system frame. An older hub ignores `mailbox_cursor`,
replays from `0`, and sends no anchor. Presence MUST NOT be promoted to a
positive delivery verdict, and
the pending count is a transport fact, not proof a model read the message.
Mail addressed to a role MUST be pending once, in the role's mailbox
`role:<project>/<role>`, and remain replayable to a later holder until a holder
acknowledges it; mail addressed to a name and a role is pending in both.
Without a journal, restart persistence and durable mailbox watermarks are absent.
Compaction and configured history/identity bounds still limit recovery; the
diagnostic target count itself is process-local and bounded, not a durable queue.

**Implementation.** `core/handlers/chat_delivery.py` (dead-letter record),
`core/handlers/heartbeat.py` and `core/handlers/mailbox_replay.py`
(registration replay, `since_seq` and absent-cursor anchor),
`core/mailbox_pending.py:MailboxPendingTracker` (monotonic watermark, replay,
restart projection), `core/role_mailbox.py` (role mailbox keys and the
personal/role split).

**Pinned by.** `tests/test_hub_mailbox_pending.py`, `tests/test_hub_core_chat.py`,
`tests/test_hub_role_mailbox.py`, `tests/test_role_mailbox.py`.

### INV-DG-4 — durable audit kinds have an explicit receipt disposition

**Normative.** Every declared durable `EventKind` MUST be classified as either
receipt-bearing or intentionally non-receipt, and the two sets MUST be disjoint. A
claim denial, guard denial, dead-letter escalation, identity-pin reclaim or
identity-key enrolment MUST project its existing bounded audit payload through
the universal receipt read side with the original sequence and timestamp.
A claim-set denial, cell federation refusal or fail-closed operation MUST
retain those same anchors and project only the fields in the
[refusal receipt table](cli.md#refusal-receipt-kinds).
Projection MUST NOT invent
success, model action, or an undisclosed raw task/path value. Ordinary state,
chat, memory, and idempotency events remain explicitly non-receipt rather than
silently falling out of the feed.

Identity-change receipts preserve `approved`, `not_applied`, `denied` and
`applied` as separate states. An approval never proves application. Storage
refusal details contain only authored text; diagnostics remain in server logs.

**Implementation.** `core/universal_receipts.py` defines the exhaustive
`UNIVERSAL_RECEIPT_EVENT_KINDS` / `NON_RECEIPT_EVENT_KINDS` disposition and the
audit projections; `dashboard_store_feeds.py:build_receipts_feed` and
`core/event_query.py` consume the shared receipt-bearing set.

**Pinned by.** `tests/test_universal_receipts.py`,
`tests/test_cli_event_query.py`, `tests/test_dashboard_store_feeds_activity.py`
and `tests/test_identity_persistence_refusal_runtime.py`.

## 8. Hub and federation clock model

### INV-CK-1 — the hub clock is authoritative for ordering

**Normative.** For an inbound `chat`, the hub MUST overwrite the envelope
`timestamp` with its own wall clock; that hub stamp is the only value used to
order retained history and the dead-letter ledger. A finite client instant MAY be
kept as advisory `client_timestamp`; a non-finite or malformed client value MUST
be discarded. A Byzantine future or backdated client stamp therefore MUST NOT
poison ordering.

**Implementation.** `core/handlers/messaging.py` (`_stamp_chat_times`,
`_client_timestamp` — NaN/non-finite discard).

**Pinned by.** `tests/test_chat_timestamp_coercion.py`,
`tests/test_hub_core_chat.py`.

### INV-CK-2 — the signed-frame skew budget

**Normative.** Under the default frame-authentication profile, a signed frame carries a timestamp
that MUST fall inside the skew budget: no older than
`DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS` in the past and no more than
`DEFAULT_MESSAGE_AUTH_FUTURE_SKEW_SECONDS` in the future, relative to the
verifying hub's clock. A frame outside the window MUST be rejected as `EXPIRED`.
This is the `-10 s / +1 s` budget: a generous allowance for a slow producer and a
tight allowance for a fast one, since a future-dated frame is the more
suspicious.

**Operations.** Every host that produces or verifies signed frames MUST run and
monitor a clock-synchronization service (for example chrony,
`systemd-timesyncd`, or another NTP implementation). The operational target MUST
be tighter than the asymmetric `-10 s / +1 s` acceptance window, especially the
one-second future allowance; the protocol budget is a rejection boundary, not a
substitute for synchronized clocks. An embedded replay cache can set a different
past/future window; an Ed25519 trust bundle uses its supplied cache. Record those
effective values rather than infer them from the defaults. An operator that cannot prove a host's
clock is synchronized SHOULD stop signed traffic from that host until the
offset is corrected. Apply the same discipline to every hub in a multi-host or
federated deployment because verification is relative to the receiving hub's
clock.

**Implementation.** `core/message_auth.py` (window constants; the past/future
comparison returning `VerificationResult.EXPIRED` on both the frame-auth and
event-signature paths).

**Pinned by.** `tests/test_message_auth.py`, `tests/test_hub_per_message_auth.py`.

### INV-CK-3 — only the authoritative hub's clock sets and ends a lease

**Normative.** The hub that owns a task's namespace (INV-MH-1) MUST stamp a
lease's start and expiry with its own wall clock and judge expiry against that
same clock. No time field of a claim frame (its `timestamp`, a supplied
`claimed_at`, `lease_expires_at` or `lease_duration_seconds`) may move the lease;
only `ttl_seconds`, clamped by INV-LL-3, sets its length. A clock difference
between a client and the hub therefore cannot shorten or lengthen a lease, and
leases need no client skew leeway. A client that times its own lease, such as
`synapse lock`, MUST time it by the relative `lease_duration_seconds` on its own
monotonic clock, measured from before its request and less a stop allowance
(`STOP_ALLOWANCE`, 5 s), never by the hub's absolute timestamps.

**Residual: the hub's own clock.** A step of the hub's wall clock moves every
lease with it. A forward step ends leases early: another agent, or a new
process of the same name, may then claim the task. Epoch fencing (INV-EF-2,
required under `--require-fencing-epoch`) stays the primary safety: the earlier
holder's release, update, handoff or checkpoint carries the old epoch and is
refused. A backward step lengthens leases and never frees one; a renewal keeps
the lease's duration. A renewal first expires stale leases at its own instant,
so a lease that expired with nothing else happening in between cannot be
renewed back to life. The hub's host MUST therefore run the same clock
synchronisation INV-CK-2 requires and SHOULD slew rather than step its clock.
Displays that compare a lease's `lease_expires_at` with the viewer's clock
(`synapse locks`, the dashboard) are diagnostic and may be off by that
viewer's skew. A lease is coordination, not a filesystem lock.

**Implementation.** `core/state.py` (`claim`, `renew_claim`, `_expire_claims`
use the hub clock), `core/handlers/leasing.py` (the grant reports
`lease_duration_seconds`), `cli_lock_supervision.py` (`lease_duration` and the
monotonic renewal deadline).

**Pinned by.** `tests/test_lease_clock_skew.py`, `tests/test_cli_lock_supervision.py`,
`tests/test_fencing_epoch.py`.

## 9. Multi-host claim safety

Federation observes and merges append-only logs; it MUST NOT arbitrate authority.
The weaker cross-host behaviour is stated here honestly rather than implied to be
stronger than it is.

### INV-MH-1 — authority lives on exactly one hub and never merges

**Normative.** Leases, claims, and name ownership MUST live on exactly one hub. A
merge of federated logs MUST NOT transfer authority: there is no consensus round
and no quorum. Each project namespace MUST have at most one authoritative owning
hub, and only that hub grants claims inside it.

**Implementation.** `core/namespace_ownership.py`, `core/multihub_merge.py`
(grow-only union preserving each event's authoring hub).

**Pinned by.** `tests/test_hub_claim_ownership.py`,
`tests/test_namespace_ownership.py`.

### INV-MH-2 — a peer's claim is advisory only

**Normative.** A claim arriving from a peer's log MUST be recorded as observed
(advisory) state and MUST grant nothing locally. A real claim request MUST be
routed to the namespace's owning hub, never satisfied from the observed fold.
When relaying a peer's forwarded-claim verdict back to the local claimant, the
forwarding hub MUST verify that the verdict's `task_id`, `namespace`, and
`owner_hub_id` match the forwarded request, verify that any embedded grant
`task_id` and `owner` match the request and claimant, and filter relayed grant
fields through `ALLOWED_CLAIM_GRANT_FIELDS`, failing closed on mismatch.

**Implementation.** `core/multihub_fold.py` (`ObservedClaim`, advisory-only),
`core/hub_frame_gates.py` (fail-closed authorisation by ownership),
`core/multihub_claim_forwarding.py` (`ClaimForwarding`: forward to the owner and
relay the verdict), `core/multihub_claim_transport.py`, and
`core/handlers/multihub_claim.py` (serving half).

**Pinned by.** `tests/test_multihub_fold.py`, `tests/test_hub_claim_forwarding.py`.

### INV-MH-3 — cross-host routing is deny-by-default

**Normative.** Whether a hub forwards a claim to a peer, and whether it accepts a
forwarded claim, MUST be deny-by-default: the owning hub grants only after both
peer authorisation and a namespace-ownership check pass. A namespace absent from
the ownership map is ungoverned and MUST grant nothing.

**Implementation.** `core/handlers/multihub_claim.py`
(`_authorise_forwarded_claim`, `_owns_namespace`), `core/namespace_ownership.py`.

**Pinned by.** `tests/test_hub_claim_forwarding.py`,
`tests/test_namespace_ownership.py`.

### INV-MH-4 — two default hubs provide no cross-host mutual exclusion

**Normative.** Two hubs started with default settings — no configured namespace
ownership map and no `--multihub-watch` peer — provide **no** cross-host mutual
exclusion. Each such hub enforces only its own in-memory lease table; the same
`task_id` and file scope MAY be claimed independently on each. Cross-host claim
safety is present **only** when the operator has configured namespace ownership
(and, for observation, watch peers). Ownership maps must agree between hubs;
the watch feed cannot detect a conflicting peer that has never been observed.
A deployment that needs cross-host mutual
exclusion MUST configure ownership; it MUST NOT assume the single-hub invariants
of §1 span an unconfigured federation.

**Implementation.** `core/namespace_ownership.py` (`UNGOVERNED` fails closed for
*forwarding*, but a default hub does no forwarding and grants locally),
`core/multihub_watch.py` (watch runs only when a peer is named explicitly),
`core/name_ownership.py` (the lease table is single-hub, in-memory by design).

**Pinned by.** `tests/test_hub_claim_forwarding.py`, `tests/test_name_ownership.py`.

### INV-MH-5 — one federated event identity binds one content fingerprint

**Normative.** For an observed peer log, `(hub_id, seq)` MUST bind the authoring
hub, sequence, exact timestamp, event kind, and complete payload to one canonical
SHA-256 fingerprint. An exact duplicate MUST be idempotent. Different content at
one identity MUST raise a typed integrity failure before any event, observed view,
cursor, protocol metadata, or clock metadata from that batch becomes live. The peer
MUST remain quarantined across reconnect and durable restart until an explicit,
audited recovery names a new log generation or accepted checkpoint. Evidence MUST
contain bounded metadata and both fingerprints, never the event payload. Timestamp,
arrival order, authentication, or lexical digest order MUST NOT select a winner.
New events in an exclusive cursor response MUST be contiguous; an unseen sequence at
or below the cursor, a gap, or rollback MUST fail before publication.
A peer whose journal instance changes after the follower read rows from it MUST be
treated the same way: nothing from that batch becomes live, and the peer stays
quarantined, with the cause `journal_instance_changed` and the digests of both
instances as evidence, until the same explicit recovery rebinds it to the new journal.

**Implementation.** `core/multihub_equivocation.py` (canonical fingerprint,
typed failures, batch validation), `core/multihub_follower.py` (candidate publish,
quarantine, explicit recovery), `core/journal.py` (durable bounded evidence),
`core/multihub_watch.py` (standing-watch refusal).

**Pinned by.** `tests/test_multihub_equivocation.py`,
`tests/test_multihub_merge.py`, `tests/test_multihub_follower.py`,
`tests/test_multihub_watch.py`, `tests/test_journal.py`,
`tests/test_multihub_journal_instance_change.py`.

### INV-MH-6 — divergent observed task heads stay visibly unresolved

**Normative.** For every observed task id, later same-hub sequence records and
valid content-bound cross-hub parent edges MUST remove only their proven
ancestors from the candidate heads. When at least two remaining heads have
different canonical task-record fingerprints, the projection MUST expose one
unresolved, payload-free conflict object containing each contender's hub,
sequence, timestamp, record fingerprint, event fingerprint, and bounded parent
status. Equal heads MUST converge without a conflict. The object MUST NOT expose
the losing task payload, grant authority, infer concurrency from a missing edge,
or apply an automatic resolution policy. Timestamp order chooses only the
display among unresolved heads.

**Implementation.** `core/multihub_fold.py` (`ObservedBoardConflict`, verified
head fold), `cli_multihub.py` (bounded text and JSON projection).

**Pinned by.** `tests/test_multihub_fold.py`,
`tests/test_multihub_follower.py`, `tests/test_cli_multihub.py`.

### INV-MH-7 — task parent edges are content-bound and same-task

**Normative.** An additive task `causal_parent` MUST contain exactly a non-empty
bounded hub id, positive sequence, and lowercase SHA-256 fingerprint of the
complete parent event. The hub MUST reject malformed references before changing
the local board or journal. The observed fold MUST accept the edge only when the
named `(hub_id, seq)` event exists, its canonical complete-event fingerprint
matches, and both events name the same task. A missing, mismatched, wrong-task,
or self-parent reference MUST suppress no contender. Parent metadata MUST remain
outside the compatible projected task record. One accepted edge proves only the
recorded observation relation it names; absence of an edge MUST NOT be called
concurrency.

Malformed-parent refusals MUST be private to the requesting connection and
MUST NOT consume a durable operation key. Only explicitly typed, deliberately
authored validation reasons may be echoed. Unexpected parser faults MUST return
`Causal parent validation failed; task was not changed.` without exception text;
diagnostics remain in server logs. A corrected write MAY reuse its key.

**Implementation.** `core/task_causality.py` (bounded wire value and task/event
separation), `core/handlers/planning.py` (ingress and atomic journal binding),
`core/multihub_fold.py` (content verification and ancestry).

**Pinned by.** `tests/test_task_causality.py`,
`tests/test_atomic_operation_handlers.py`, `tests/test_multihub_fold.py`,
`tests/test_client_ledger_envelopes.py`, `tests/test_cli_tasks.py`.
The private refusal, same-key recovery, replay and restart journey is pinned by
`tests/test_planning_causal_refusal_runtime.py`.

> **Note — the name-ownership lease is single-hub.** The `--lease-offline-ttl`
> ownership lease (close code `4016`, "name owned") protects a name across
> reconnects on **one** hub; it does not span hubs. Cross-hub name continuity is
> the separate trust-on-first-use key-pinning layer (close code `4013`), not this
> lease. Note that close code `4013` is overloaded across identity-binding
> failure, a genuine key change, a registration signature that the hub read too
> late, and hub-at-capacity refusal; only `4016` is unambiguous.

## 10. Operation attempts

An executor asks the hub to open an attempt of a declared operation before its
effect. These invariants hold for every executor that asks; one that never asks
is not stopped by them.

### INV-OA-1 — one journalled answer per request, from a closed order

**Normative.** A well-formed `operation_attempt` request on a journal-backed hub
MUST receive exactly one answer: the first of `stopped`, `not_claim_holder`,
`stale_epoch`, `unknown`, `not_approved`, `approval_stale`, `approval_expired`,
`approver_unauthorised`, `operation_closed`, `attempt_exists`,
`earlier_attempt_unreconciled` and `approved_fresh` that applies. The answer's
`operation_attempt_answered` row and the stored answer MUST be committed in one
FULL-durability transaction under the request's key, refusals included. A repeat
with the same key MUST return the stored answer unchanged and journal nothing; a
changed request under that key MUST be `idempotency_conflict`. A request without
a key, or otherwise malformed, MUST be answered `invalid_request` and journal
nothing.

**Implementation.** `core/operation_attempts.py:decide`,
`core/handlers/operation_attempts.py`, and the atomic path of INV-CR-1.

**Pinned by.** `tests/test_operation_attempts.py`,
`tests/test_hub_operation_attempts.py`.

### INV-OA-2 — nothing an answer reads is written between the reading and the answer

**Normative.** The hub MUST read the claim, the declared operation and its
attempts, the approval notes and the verdict records, decide, and commit the
answer while holding its single mutation lock. Claims, progress notes and
operation records MUST be written under that same lock, so none of them can be
journalled between a request's reading and its answer.

**Implementation.** `core/handlers/operation_attempts.py` through
`run_atomic_operation`; `core/handlers/operation_records.py` through
`state_mutations.run_subject`; the lock order is stated in both modules.

**Pinned by.** `tests/test_hub_operation_attempts.py`
(`test_a_verification_never_lands_between_the_reading_and_the_answer`).

### INV-OA-3 — one approval admits one attempt, and one attempt is open at a time

**Normative.** `approved_fresh` MUST open the attempt and record the consumed
approval's journal sequence in the same transaction. A later request on that
approval MUST be `attempt_exists`, also after the attempt has ended, and so MUST
every request while an attempt of the operation is open, under any approval.

**Implementation.** `core/operation_attempt_ledger.py:AttemptLedger.view`.

**Pinned by.** `tests/test_operation_attempt_ledger.py`,
`tests/test_hub_operation_attempts.py`.

### INV-OA-4 — the approval is judged when it is used

**Normative.** At each request the hub MUST evaluate the verdict gate on the
approval as it stands now, compare the intent's deadline with its own wall
clock, and refuse an approver that is the intent's actor or of another project.
A switched-off gate, an approval that came through a bypassed gate, and a wall
clock earlier than the declaration MUST give `unknown`. No other loss of the
hub's clock is detected; the host keeps its clock synchronised (INV-CK-3).

**Implementation.** `core/operation_attempt_facts.py:current_approval`,
`core/operation_attempts.py:decide`.

**Pinned by.** `tests/test_operation_attempt_facts.py`,
`tests/test_hub_operation_attempts.py`.

### INV-OA-5 — an attempt stops being open only by its executor, by its verified effect, by a seal, or by a recomputed applied read-back

**Normative.** An attempt MUST stop being open only when its own executor
publishes an outcome of `not_started`, `confirmed_done` or `confirmed_failed`,
when an identity other than the declarer publishes a `verified` verification,
which closes the operation, when the hub keeps a seal of it (INV-OA-6), or when
the hub keeps an `applied` read-back whose marker recomputes to `applied`, either
for an attempt the named stop listed (INV-OS-6) or, without a stop, for an
attempt that no row had ended. The verification MUST NOT count
as the end of the attempt itself: its executor can still report, and INV-OA-6
still admits its seal. An outcome from any other identity MUST end nothing. After an attempt ends, no attempt MUST open until an
identity other than the declarer publishes a verification whose effect is
`observed` or `absent`; when a verification carries a non-empty `marker_object`,
the hub MUST recompute the marker blob from `(operation_id, attempt_id,
intent_sha256)` (checking only the named attempt when `attempt_id` is present,
accepting `applied` for `observed`/`absent` and `sealed` only for `absent`),
bind a matching observation exclusively to that attempt regardless of whether
the verification arrives before or after the attempt's `seal`, terminal
`outcome` or recomputed closing `stop_readback` (without ending or sealing an
open attempt from the verification alone, and without reconciling any other
attempt), and reconcile nothing when `marker_object` fails recomputation. An
unscoped verification (no non-empty `marker_object`) MUST reconcile only
currently ended attempts and never pre-reconcile an open one. When an attempt's
marker recomputed to `applied`, the
operation MUST NOT open a new attempt (`earlier_attempt_unreconciled`, never
`approved_fresh`) even after an `absent` observation reconciles the stop, and
MUST NOT close until an independent `verified` verification arrives (an operator
moves forward from an applied-then-moved branch by declaring an explicit
successor operation against the moved branch head). The declarer's own verifications MUST count for neither. Because an attempt's
marker ref is create-only, any independent verification whose `marker_object`
recomputes to an attempt's `applied` blob (`observed` or `absent`) paired with
a kept `operation_sealed` or recomputed `sealed` `stop_readback` on that same
attempt — and symmetrically any independent `absent` verification whose
`marker_object` recomputes to an attempt's `sealed` blob paired with a
recomputed `applied` `stop_readback` on that same attempt — MUST record a
contradiction in either arrival order and across restarts, surfacing an
`operation_contradiction` attention item and, under `--ladder`, an
`incorrect_acceptance` trigger on the first contradicting row (while normal
matching marker pairs, unscoped verifications, cross-attempt verifications,
declarer self-verifications and mismatched markers MUST NOT contradict). Every
contradiction-recording ledger path (`AttemptLedger.note_seal` with required
keyword-only `seq: int`, and every other contradiction site) MUST refuse
`seq < 1`. The ledger MUST be rebuilt from the
journal at start without consulting any clock, and MUST yield the same ledger
and stop state across every legal arrival order of an attempt's end and
marker-bearing verification records.

**Implementation.** `core/operation_attempt_ledger.py`, fed by
`core/handlers/operation_records.py`, `core/attention.py`, and
`core/handlers/operation_attempts.py`.

**Pinned by.** `tests/test_operation_attempt_ledger.py`
(`test_marker_verification_and_end_permutations_give_identical_ledger_and_stop_state`,
`test_marker_matching_isolates_attempts_and_rejects_mismatched_markers`,
`test_marker_blob_disagreement_contradicts_in_both_directions_and_orders`,
`test_note_seal_and_contradictions_require_positive_seq`),
`tests/test_attention.py`
(`test_operation_contradiction_projects_critical_open_attention`,
`test_marker_verification_and_seal_contradiction_projects_critical_open_attention`),
`tests/test_hub_operation_attempts.py`, `tests/test_operation_seals.py`,
`tests/test_operation_stop_readbacks.py`,
`tests/test_cli_operation_stop_seal.py`
(`test_an_applied_read_back_ends_the_attempt_reaches_at_rest_and_allows_only_a_successor`,
`test_an_applied_attempt_closes_only_after_an_independent_verified_observation`,
`test_a_marker_verification_before_seal_still_reconciles_and_reaches_at_rest`,
`test_a_marker_verification_before_applied_read_back_reconciles_on_read_back`,
`test_a_delayed_marker_verification_never_reconciles_a_later_attempt`,
`test_applied_marker_verification_and_sealed_marker_contradict_in_both_orders`,
`test_sealed_marker_verification_and_applied_read_back_contradict_in_both_orders`).

### INV-OA-6 — a seal names exactly one unended attempt's sealed marker and reconciles nothing

**Normative.** The hub MUST keep a `seal` record only from an identity that
holds `operation-seal` on the task, which the handler enforces also on a hub
without an ACL policy, where no identity holds it. The record MUST be refused
`attempt_unknown` when the named operation has no such attempt, and
`attempt_ended` when a journal row already ended it. An observation that closed
the operation is no such row: an attempt whose executor never reported MUST
still be sealed. An `applied` read-back that names no stop MUST be kept under the
same conditions, by the same holder and from the same reserve, and MUST be refused
`readback_mismatch` unless its marker recomputes to the attempt's `applied` blob;
any other read-back MUST name its stop. The hub MUST recompute, in the stated
object format, the id of the `sealed` marker blob of that operation, attempt
and declared intent digest, and MUST refuse as `seal_not_observed` a record
whose object or ref differs, whose observation is not `landed` or
`landed_earlier`, or whose operation was declared without an intent. A kept
seal MUST end the attempt in the same `operation_sealed` journal row and draws
from the per-attempt seal reserve (`1` per opened attempt, isolated from the
operation's 32-row general cap). It MUST NOT reconcile the
attempt: INV-OA-5's verification by another identity still decides when a new
attempt may open. An outcome the executor publishes after the seal MUST end
nothing, and a repeat of the sealed attempt's request MUST return its stored
answer with the attempt state `sealed`.

**Implementation.** `core/operation_seals.py`,
`core/operation_records.py:seal_refusal`,
`core/handlers/operation_records.py`,
`core/operation_attempt_ledger.py:AttemptLedger.note_seal`.

**Pinned by.** `tests/test_operation_seals.py`,
`tests/test_hub_operation_seals.py`, `tests/test_hub_operation_settlement.py`
(`test_a_seal_ends_an_attempt_whose_worker_is_gone_after_the_effect`),
`tests/test_cli_operation_applied_marker.py`.

### INV-OA-7 — an operation is read only by holders on the task

**Normative.** An `operation_state` request MUST be answered only to an
identity that holds `operation-read`, `operation-evidence` or `operation-seal` on
the named task, which the handler enforces also on a hub without an ACL policy.
`operation-read` MUST grant no writing request. Any other identity MUST receive
`not_authorised` and no attempt, state, closure, approval or intent. An
operation not declared on the named task MUST be answered `unknown_operation`.
The answer MUST list each attempt's id, executor and state (from the closed set
`open`, `applied`, `sealed`, `ended`, `reconciled` or `closed`, with `none`
when no attempt exists in `live.attempt_state`), the `approval_seq` it consumed,
whether a row ended it, whether the operation is closed, and the latest approval note about its intent
with its author and reason, and MUST journal nothing. When the request asks for it,
the answer MUST carry the canonical text of the declared intent if and only if the
SHA-256 of that text is the declared `intent_sha256`; otherwise it MUST carry an
empty text and one of `no_intent`, `row_unreadable` and `digest_mismatch`.

**Implementation.** `core/handlers/operation_state.py`,
`core/acl.py:may_read_operations`,
`core/operation_intent_text.py:read_declared_intent`,
`core/operation_attempt_ledger.py:AttemptLedger.summary`,
`core/operation_attempt_ledger.py:ATTEMPT_STATES`.

**Pinned by.** `tests/test_hub_operation_seals.py`,
`tests/test_hub_operation_read.py`,
`tests/test_operation_attempt_ledger.py`
(`test_attempt_states_pin_the_wire_set_and_applied_precedence_survives_restore`).

### INV-OA-8 — the seal comes before its record, and only an operator removes it

**Normative.** `synapse operation seal` MUST read the attempt's state from the
hub, write the `sealed` marker and read it back before it sends the record, and
MUST send no record unless the read-back answer is `landed` or
`landed_earlier`; a seal in place without a record is therefore possible and
safe, a record without a seal is not. When the effect landed first, it MUST seal
nothing and record the `applied` marker it read back, which ends the attempt as
what it is. `synapse operation unmark` MUST remove a
marker only when the hub reports the operation closed and does not say that no row
ended the attempt, and only while the
marker holds this attempt's `applied` blob, by a compare-and-delete on that
exact object; it MUST NOT remove a `sealed` marker.

**Implementation.** `cli_operation_seal.py`,
`git/attempt_marker_changes.py:remove_applied_marker`.

**Pinned by.** `tests/test_cli_operation_seal.py`,
`tests/test_cli_operation_applied_marker.py`,
`tests/test_git_attempt_marker_changes.py`.

### INV-OA-9 — a Git verification with an attempt reads its marker beside the branch

**Normative.** A `git_publication` verification given an attempt MUST read the
branch and the attempt's marker in one listing and MUST key that listing by the
exact ref names, ignoring other refs; a malformed line MUST make the result
`not_checked`. The result MUST be `verified` only when the branch is the
requested commit or contains it and the marker holds this attempt's `applied`
blob. A `sealed` marker MUST read as an absent effect, not verified. The
requested commit on the branch with no marker MUST read as an observed effect
that is not checked, so it reconciles an ended attempt (INV-OA-5) and closes
nothing. An ancestry that cannot be read in the local repository MUST NOT be
guessed. Without an attempt the verification MUST be unchanged.

**Implementation.** `result_verification.py:verify_git_publication`,
`result_verification_attempt.py`, with the reading of
`core/attempt_markers.py:observation`.

**Pinned by.** `tests/test_result_verification_attempt.py`.

### INV-OS-1 — a stop lists every unsealed, unreconciled attempt in its scope when it is recorded

**Normative.** An `operation_stop` of a scope that is not stopped MUST be
journalled as one `operation_stopped` row whose `listed` names every attempt,
in each unclosed operation the scope contains, that is neither `sealed` nor
independently `reconciled` at that row's commit — including an attempt whose
executor already reported a terminal outcome. The hub MUST read those attempts
and commit the row while holding the mutation lock that requests to open
attempts take, so an attempt opened between the list and the row cannot exist.
A stop of a stopped scope MUST be answered `already_stopped` and record no new
stop; the answer MUST expose the standing stop's `standing_seq`, `epoch`,
computed `state`, and the attempts from that standing stop's own recorded list
that remain neither `sealed` nor independently `reconciled`, so a second
`synapse operation stop --seal` run can seal them under `standing_seq` without
opening a new stop or epoch (while plain `synapse operation stop` keeps exit
code `1`). A stop MUST NOT end an attempt.

**Implementation.** `core/handlers/operation_stops.py` through
`run_atomic_operation`, `core/operation_attempt_ledger.py:AttemptLedger.open_in`,
`core/operation_attempt_ledger.py:AttemptLedger.standing_listed`.

**Pinned by.** `tests/test_hub_operation_stops.py`
(`test_an_attempt_opened_between_the_list_and_its_record_cannot_exist`,
`test_the_lock_orders_a_stop_and_an_attempt_and_the_list_is_taken_under_it`,
`test_standing_listed_reads_only_the_stop_s_own_list_while_still_open`),
`tests/test_cli_operation_stop_seal.py`
(`test_a_second_stopper_seals_what_a_standing_stop_listed_under_its_sequence`).

### INV-OS-2 — a stopped scope answers `stopped` first and admits no approval

**Normative.** While a scope that contains an operation is stopped, every
request to open an attempt of it MUST be answered `stopped`, whatever the
claim, the clock and the approval say, naming the narrowest stopped scope and
its stop's journal sequence. An undeclared operation id MUST be contained only by
`installation`. A resume MUST lift only the scope it names. An `approved`
approval note of an intent that an operation in a stopped scope declares MUST
be refused and journalled as `verdict_record_refused`, with the verdict gate on
or off; a rejection MUST be admitted.

**Implementation.** `core/operation_attempts.py:decide`,
`core/operation_stops.py:scopes_of`,
`core/handlers/verdict_admission.py:progress_refusal`.

**Pinned by.** `tests/test_operation_attempts.py`, `tests/test_operation_stops.py`,
`tests/test_hub_operation_stops.py`.

### INV-OS-3 — no approval older than the stop line opens an attempt

**Normative.** The stop line of an operation is the largest journal sequence of
any `operation_stopped` or `operation_resumed` row of a scope that contains it.
An approval whose journal sequence is below the line MUST be answered
`approval_stale`, naming the scope and the line, so an approval granted before
a stop, or during it, opens no attempt after the resume.

**Implementation.** `core/operation_attempts.py:decide`,
`core/operation_attempt_ledger.py:AttemptLedger.stop_facts`.

**Pinned by.** `tests/test_operation_attempts.py`, `tests/test_hub_operation_stops.py`.

### INV-OS-4 — only a non-actor holding `operation-resume` lifts a stop, and every answer is a row

**Normative.** A resume MUST be refused `not_permitted` unless the resumer
holds `operation-resume` on the scope, which the handler enforces also on a
hub without `--require-acl`, where without an access file no identity holds
it. It MUST be refused `actor_of_scope` when the resumer declared an operation
the stop listed or one with an unsealed, unreconciled attempt in the scope.
Once the hub has recorded `stop_unsettled` for that stop, the same refusal
MUST also cover every declarer and executor of an operation the scope
contains. The resume row MUST name `stop_origin` as `person` or `trigger`.
The resume's `case` MUST be recorded as stated. Every answer except `invalid_request` and `no_journal` MUST be
journalled with the stored answer in one transaction under the request key; a
repeat MUST return the stored answer. Under `--require-acl` the access gate
MUST refuse a stop without `operation-stop` and a resume without
`operation-resume` on the scope before the verb.

**Implementation.** `core/handlers/operation_stops.py`, `core/acl.py:scope_grant`.

**Pinned by.** `tests/test_hub_operation_stops.py`.

### INV-OS-5 — stops are restored from the journal and survive retention

**Normative.** The hub MUST rebuild every scope's standing stop, epoch, listed
operations and line from the journal at start, without consulting any clock.
Compaction removes checkpoints, findings and unreadable rows only, so it MUST
NOT remove a stop or resume row; an export MUST carry them.

**Implementation.** `core/operation_attempt_ledger.py:AttemptLedger.apply_event`,
`core/compaction.py:compact`.

**Pinned by.** `tests/test_operation_stops.py`, `tests/test_hub_operation_stops.py`
(`test_a_stop_survives_compaction_a_restart_and_the_export`).

### INV-OS-6 — a stop trusts markers, not reports

**Normative.** An attempt leaves a stop's list only through its marker at the
system of record or an independent observation: an executor's outcome report
MUST NOT omit an attempt from `listed` when a stop is recorded, and an attempt
a stop listed MUST count as closed for that stop only through a kept
`stop_readback` of `sealed` or `applied`. An executor's outcome, a verification
and an `unsealable` or `unread` read-back MUST NOT close it. The hub MUST keep
`unsealable` only for an operation whose declared effect has no marker at a
system of record, decided from the declaration, MUST answer a repeated
`(stop_seq, attempt_id)` read-back carrying the same result with the kept row
without writing a second row, and MUST refuse a different result once a closing
read-back is kept. When a kept `stop_readback`'s marker fields recompute to
`sealed`, the hub MUST mark the attempt `sealed` and, if the executor's outcome
claimed `confirmed_done` on that attempt, MUST surface the contradiction in hub
attention (`operation_contradiction`) and as an `incorrect_acceptance` trigger
when `--ladder` is enabled. When a kept `stop_readback`'s marker fields
recompute to `applied` for an attempt the named stop listed, the hub MUST end
the attempt as `applied` (not `sealed`, keeping it listed until independently
observed and never overwriting an already `sealed` attempt or vice versa), MUST
refuse any new attempt on that operation (`earlier_attempt_unreconciled`, never
`approved_fresh`) without closing it until an independent `verified`
verification arrives, and if the executor's outcome claimed `not_started` in
either `state` or `external_effect` on that attempt (in either arrival order),
MUST surface the contradiction in hub attention (`operation_contradiction`) and
as an `incorrect_acceptance` trigger when `--ladder` is enabled (whereas an
independent `absent` / `not_verified` observation after the branch moved MUST
reconcile the attempt without raising a contradiction). `unsealable` and
`unread` read-backs end no attempt here, and no read-back grants authority.
Stop-completion records MUST NOT be starved by an executor's 32-row general
limit: `seal` MUST draw from a per-attempt seal reserve (`1` per opened
attempt), terminal read-backs (`sealed`, `applied`, `unsealable`) MUST draw
from a per-listed-pair closing read-back reserve (`1` per
`(stop_seq, attempt_id)` listed across `operation_stopped` rows, while `unread`
remains in the 32-row general cap), and independent reconciling, closing or
post-close contradicting verifications (`sender != declarer`) MUST draw from a
reconciliation reserve of `2 + 2 * k` rows (`k` = opened attempts), restored in
journal sequence order; any exhausted bucket MUST refuse with `record_limit`
naming the bucket. Residual: another identity holding `operation-evidence` on
the task may spend reconciliation reserve slots up to `2 + 2 * k` with real
reconciling observations, bounded by the task's ACL grant.

**Implementation.** `core/operation_attempt_ledger.py:AttemptLedger.open_in`,
`core/operation_attempt_ledger.py:AttemptLedger.stop_closed`,
`core/operation_attempt_ledger.py:AttemptLedger.note_readback`,
`core/operation_attempt_ledger.py:AttemptLedger.attempt_count`,
`core/operation_attempt_ledger.py:AttemptLedger.listed_pair_count`,
`core/operation_records.py:OperationLedger`,
`core/operation_records.py:is_reconciliation_verification`,
`core/operation_records.py:evidence_refusal`,
`core/operation_records.py:seal_refusal`,
`core/operation_records.py:stop_readback_refusal`,
`core/operation_records.py:kept_stop_readback`,
`core/operation_stop_readbacks.py:recompute_readback_result`,
`core/operation_stop_readbacks.py:marker_reads_applied`,
`core/attention.py:project_hub_attention`.

**Pinned by.** `tests/test_operation_stops.py`,
`tests/test_operation_records.py`,
`tests/test_operation_seals.py`,
`tests/test_operation_stop_readbacks.py`,
`tests/test_operation_report.py`,
`tests/test_attention.py`,
`tests/test_cli_operation_stop_seal.py`
(`test_an_attempt_reported_before_the_stop_is_listed_sealed_and_its_late_effect_refused`,
`test_a_reported_attempt_is_sealed_anyway_and_the_late_effect_is_refused`,
`test_two_concurrent_stop_and_seal_runs_keep_one_seal_one_read_back_and_both_exit_zero`,
`test_a_confirmed_done_outcome_against_a_sealed_marker_surfaces_a_contradiction`,
`test_an_applied_read_back_ends_the_attempt_reaches_at_rest_and_allows_only_a_successor`,
`test_an_applied_attempt_closes_only_after_an_independent_verified_observation`,
`test_a_not_started_outcome_against_an_applied_marker_surfaces_a_contradiction`,
`test_a_saturated_executor_cannot_block_seal_read_back_or_reconciliation`,
`test_an_unsealable_stop_read_back_and_closure_succeed_after_32_executor_outcomes`,
`test_honest_ten_attempt_sequence_never_exhausts_reserves_after_executor_flood`).

### INV-OS-7 — the seal first, then its record

**Normative.** `synapse operation stop --seal` MUST create each listed
attempt's `sealed` marker at the system of record and read it back before it
sends any record for that attempt. The hub MUST recompute the `sealed` or
`applied` blob and the marker ref from the operation, the attempt and the
intent digest it holds, and refuse a read-back that names any other. A
`sealed` read-back of an attempt that is still open MUST wait for the seal
record, which names the stop's `stop_seq` and is kept only when that stop
listed the attempt; if `seal` is refused `attempt_ended` because the attempt
ended concurrently after `operation_state`, `stop --seal` MUST treat that
refusal as non-fatal and proceed to record `stop_readback` (all other `seal`
refusals MUST remain fatal).

**Implementation.** `cli_operation_stop_seal.py`,
`core/operation_records.py:seal_refusal`,
`core/operation_stop_readbacks.py:readback_mismatch`.

**Pinned by.** `tests/test_cli_operation_stop_seal.py`,
`tests/test_operation_seals.py`.

### INV-OS-8 — a stop's state is computed from records, reported on each advance, with its profile

**Normative.** A stop's state MUST be `stop requested` until every listed
attempt has a kept `sealed` or `applied` read-back, then `no new effect` until
every listed attempt is reconciled by an identity other than its declarer or
its operation verified, then `at rest`. A stop that lists nothing MUST be `at
rest`, and its `operation_stop_state` row MUST be committed in the stop's own
transaction. The hub MUST journal `operation_stop_state` when a kept record
advances a stop and MUST NOT journal one otherwise. A resume MUST record the
state computed at it as `resumed_from`, and the stop MUST keep that state.
Every report MUST state its profile; it MUST NOT state `isolated` without
evidence of the isolated profile, which the hub does not keep.

**Implementation.** `core/operation_stop_states.py`,
`core/operation_attempt_ledger.py:AttemptLedger.stop_state`,
`core/handlers/operation_records.py`, `core/handlers/operation_stops.py`.

**Pinned by.** `tests/test_operation_stop_states.py`,
`tests/test_cli_operation_stop_seal.py`.

### INV-LD-1 — a scope's level is a record with an epoch, and an operation's is the lowest

**Normative.** A scope MUST be at `A1` until an `operation_level` record sets
it, and each record MUST carry the scope's previous epoch plus one. Only an
identity holding `operation-level` on the scope MAY set it, which the handler
MUST enforce also without `--require-acl`. With the ladder off a by-hand raise
of more than one level MUST be refused `not_one_level` before the cap is read,
and one level above the ratified cap, `A2`, MUST be refused
`above_ratified_cap`. An automated identity's by-hand raise MUST be refused
`not_a_person`. With `--ladder on` a raise within the cap MUST be refused
`raise_needs_judgement`, since a raise there goes through judgement
(INV-LD-6); and a raise MUST be refused while the scope, or a scope containing
it, stands stopped. A step down MUST NOT be refused for any of these. An operation's level MUST be the lowest
level of the scopes that contain it. The levels MUST be restored
from the journal at start.

**Implementation.** `core/handlers/operation_levels.py`,
`core/operation_attempt_ledger.py:AttemptLedger.level_facts`.

**Pinned by.** `tests/test_operation_levels.py`, `tests/test_hub_operation_levels.py`.

### INV-LD-2 — the approver's kind is fixed at admission from the role grants

**Normative.** An admitted `approved` approval of a SHA-256 subject MUST be
journalled with its approver's kind: `person` when the role grants allow the
approver `<project>/person`, else `automated`. The kind MUST NOT be read from
the note, and a later change to the grants MUST NOT change it. An approval
without a kind row MUST count as `automated`.

**Implementation.** `core/handlers/verdict_admission.py:progress_refusal`,
`core/operation_attempt_facts.py:current_approval`.

**Pinned by.** `tests/test_operation_attempt_facts.py`, `tests/test_hub_operation_levels.py`.

### INV-LD-3 — an automated approval dies with a change of level, a person's does not

**Normative.** An `automated` approval whose journal sequence is below the
operation's level line, the latest `operation_level` record of any scope that
contains it, MUST be answered `approval_stale`, naming the scope and the line.
A `person` approval MUST NOT be made stale by a change of level; the stop line
still covers it.

**Implementation.** `core/operation_attempts.py:decide`.

**Pinned by.** `tests/test_operation_levels.py`, `tests/test_hub_operation_levels.py`.

### INV-LD-4 — a raise's count is computed, countable, and read only after its window

**Normative.** Criteria MUST name only countable items, and an item outside
the vocabulary MUST be refused at declaration. The count MUST be computed from
the ledger at each request and never stored, and MUST read only what happened
after both the criteria's journal sequence and the scope's latest step down.
A verification by an operation's declarer, and any outcome report, MUST NOT
count as a verified effect. Criteria and judgements MUST be restored from the
journal at start.

**Implementation.** `core/operation_level_criteria.py`,
`core/operation_attempt_ledger.py:AttemptLedger.level_counts`.

**Pinned by.** `tests/test_operation_level_criteria.py`,
`tests/test_hub_operation_level_raise.py`.

### INV-LD-5 — no actor judges its own count

**Normative.** A judgement MUST be refused `judge_is_actor` to the criteria's
author and to the declarer or executor of any operation the count reads, and a
raise MUST be refused on a judgement whose judge has since become one. The
judge's independence class MUST be recorded as `unassessed` while the hub
holds no facts to assess it.

**Implementation.** `core/handlers/operation_level_raise.py`,
`core/operation_attempt_ledger.py:AttemptLedger.level_actors`.

**Pinned by.** `tests/test_operation_level_criteria.py`,
`tests/test_hub_operation_level_raise.py`.

### INV-LD-6 — a person raises one level on a met judgement and a count taken again

**Normative.** A raise by judgement MUST be one level, MUST NOT go above the
ratified cap `A2` (criteria for a level above it MUST be refused
`above_ratified_cap` too), MUST be granted by a person holding
`operation-level`, MUST NOT be kept while the scope or a scope
containing it is stopped, and MUST rest on a `met` judgement of the same
criteria made inside the count's window. The count MUST be taken again at the
raise, not at the judgement, and MUST meet every item. The record MUST name
the judgement, the criteria's digest, the counts and what the hub could not
count.

**Implementation.** `core/handlers/operation_level_raise.py`.

**Pinned by.** `tests/test_hub_operation_level_raise.py`.

### INV-LD-7 — a trigger and its step down are one transaction

**Normative.** The hub MUST journal an `operation_trigger` row and every
`operation_level` row of its step down in one transaction, under the lock that
admits approvals and opens attempts; a failure of any row MUST leave none. With
`--ladder on`, an incorrect acceptance, an operation past its deadline with an
ended attempt and no independent verification, and a stop still `stop
requested` past the stop bound MUST each write their trigger, once, from the
hub's own records; an executor's report MUST NOT prevent one, and a deadline or
bound that passed before the watcher started MUST NOT. Without the option the
hub MUST write none of these. A step down MUST restart the count of a raise.

**Implementation.** `core/handlers/operation_triggers.py:record_trigger`,
`core/persistence_events.py:EventWriter.append_linked`,
`core/operation_attempt_ledger.py:AttemptLedger.due_triggers`.

**Pinned by.** `tests/test_operation_triggers.py`, `tests/test_hub_operation_triggers.py`.

### INV-LD-8 — under the ladder option no automated approval follows a trigger or opens an attempt at A1

**Normative.** With `--ladder on`, an `approved` note of an automated approver
on an intent whose operation is at `A1` MUST be refused, at admission and again
when the note is journalled, so that every automated approval admitted for an
operation lies below the level line of any trigger that lowered it. At
`operation_attempt` time, the hub MUST ALSO refuse (`approver_unauthorised`) to
open an attempt on an automated approval while any scope containing the
operation stands at `A1`, even when the approval was recorded before the
operation was declared or before `--ladder on` was enabled. A person's approval
MUST NOT be refused for its level. Without the option the rule is not claimed.

**Implementation.** `core/handlers/verdict_admission.py:progress_refusal`,
`core/handlers/verdict_admission.py:ladder_recheck`,
`core/handlers/operation_attempts.py:_facts`,
`core/operation_attempts.py:_the_approval`,
`core/operation_attempt_ledger.py:AttemptLedger.floor_scope`.

**Pinned by.** `tests/test_hub_operation_triggers.py`,
`tests/test_hub_ladder_a1_attempt_floor.py`.

### INV-LD-9 — an actor may always ask for its own step down

**Normative.** An actor of a scope MUST be able to lower it, recorded as an
`actor_request` trigger with its step down; any other identity MUST be refused
`not_an_actor`, and a level that is not lower `not_lower`.

**Implementation.** `core/handlers/operation_level_lower.py`.

**Pinned by.** `tests/test_hub_operation_triggers.py`.

### INV-ST-1 — only an authenticated outsider with the grant settles an attempt

**Normative.** An `operation_admission`, `operation_custody` or
`operation_custody_withdrawal` MUST be refused `unauthenticated` unless a credential of
the connection proves its name (a connect token that names the seat, or a registration
signed by a key enrolled for it; a token that admits any name proves none),
`actor_forbidden` to the declarer of the operation and to the executor of any of its
attempts, whatever they hold, and `not_authorised` without `operation-admit` or
`operation-custody` on the task. The
handler MUST enforce all three also on a hub without `--require-acl` or without an
access file. A request with a missing or an unknown field MUST be refused
`invalid_request`; no field may state who the caller is or which intent the attempt
was opened for.

**Implementation.** `core/handlers/operation_settlement.py`,
`core/settlement_requests.py`,
`core/coordination_settlement.py:CoordinationSettlementLedger`.

**Pinned by.** `tests/test_hub_operation_settlement.py`,
`tests/test_hub_settlement_expected_answers.py`,
`tests/test_settlement_requests.py`.

### INV-ST-2 — an admission names the state it has judged

**Normative.** An admission MUST be refused `stale_state` unless its
`observation_seq` is the latest verification that names the attempt and comes from no
actor, its `admission_index` is the number of the attempt's admissions, its
`parent_generation` is the generation the hub reads, and that generation fits the
rules that the intent names. The attempt MUST have ended in a row that names it.
`admitted` MUST follow a positive observation whose row stands after the row that ended
the attempt. An attempt MUST have at most two
admissions, the second with another verdict. The decision, the row and the stored
answer MUST be made under the lock that orders every durable change, so that two
requests from the same state leave one row.

**Implementation.** `core/coordination_settlement.py`,
`core/handlers/operation_settlement.py`.

**Pinned by.** `tests/test_hub_operation_settlement.py`,
`tests/test_coordination_settlement.py`.

### INV-ST-3 — a refusal of the hub leaves no row

**Normative.** A refused settlement request MUST write nothing to the journal, MUST
count towards no limit and MUST NOT be stored under its key. An answer that added a
row MUST be stored with it in one transaction, and the same request MUST return it
without a second row.

**Implementation.** `core/handlers/operation_settlement.py`.

**Pinned by.** `tests/test_hub_operation_settlement.py`,
`tests/test_cli_operation_settlement.py`.

### INV-ST-4 — an attempt is eligible only while every row says so

**Normative.** An attempt MUST be reported eligible only when its latest admission is
`admitted`, no `operation_fail_closed` row names it, the attempt ledger holds no
contradiction at or after the admitted observation that names the attempt or no attempt
at all, its latest observation is positive and its custody is retained under exactly
that admission. The answer MUST be derived from the journal alone and
MUST be the same after a restart. An admission, a custody, a withdrawal or a closing row
MUST count only when the hub would write exactly this row from the state before it.

**Implementation.** `core/coordination_settlement.py`.

**Pinned by.** `tests/test_coordination_settlement.py`,
`tests/test_settlement_reads_the_hub_journal.py`,
`tests/test_hub_settlement_expected_answers.py`,
`tests/test_cli_operation_applied_marker.py`,
`tests/test_settlement_vectors.py`.

### INV-ST-5 — a contradiction that finds no place still ends the eligibility

**Normative.** When the hub refuses a verification of a named attempt only because the
records of the operation are full (`record_limit`), and that verification is a
contradiction, the hub MUST write one `operation_fail_closed` row with the reason
`capacity_refusal` before it answers, and MUST write no second one for the attempt.
`record_limit` MUST be answered only when nothing else is wrong with the record.

**Implementation.** `core/handlers/operation_records.py`,
`core/operation_records.py:evidence_refusal`.

**Pinned by.** `tests/test_hub_operation_settlement.py`,
`tests/test_operation_records.py`.

## 11. Task status lifecycle

### INV-TS-1 — a terminal task status is final

**Normative.** A status update MUST name a known status (`claimed`, `working`,
`input_required`, `done`, `failed`); any other target, and any move from an
unknown status, MUST be refused. `done` and `failed` are terminal: a terminal
task MUST NOT move to another status, though re-affirming its status is allowed.
Every non-terminal status MUST be able to reach a terminal one.

**Implementation.** `core/lifecycle.py:can_transition`.

**Pinned by.** `tests/test_lifecycle.py`, `tests/test_invariant_properties.py`,
`tests/test_lean_conformance.py`. `[lean]`

## Normative constants

These values are part of the contract. The drift guard
`tests/test_coordination_spec.py`
fails if any row disagrees with the implementation.

| Constant | Value | Source |
| --- | --- | --- |
| `MINIMUM_TTL_SECONDS` | `30.0` | `core/state.py` |
| `MAXIMUM_TTL_SECONDS` | `2592000.0` (30 days) | `core/state.py` |
| default lease TTL | `3600.0` (1 hour) | `core/state.py:SynapseState` |
| `MAX_CLAIMS_PER_AGENT` | `128` | `core/state.py` |
| `MAX_DECLARED_PATHS` | `512` | `core/scoping.py` |
| `DEFAULT_WORKTREE` | `""` (root) | `core/scoping.py` |
| `DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS` | `10.0` (past) | `core/message_auth.py` |
| `DEFAULT_MESSAGE_AUTH_FUTURE_SKEW_SECONDS` | `1.0` (future) | `core/message_auth.py` |
| `DEFAULT_LEASE_OFFLINE_TTL` | `3600.0` | `core/name_ownership.py` |
| `DEFAULT_RESOURCE_TTL_SECONDS` | `300.0` | `core/state_resources.py` |
| `WIRE_PROTOCOL_VERSION` | `7` | `core/protocol.py` |
| `NAME_OWNED_CLOSE_CODE` | `4016` | `connect_failures.py` |
| `DEFAULT_MAX_MSG_BYTES` | `1048576` (1 MiB, largest inbound frame) | `core/hub_defaults.py` |
| `MAX_JSON_DEPTH` | `64` (deepest JSON nesting a frame may have) | `core/protocol.py` |
| `DEFAULT_MAX_CLIENTS` | `256` | `core/hub_defaults.py` |
| `DEFAULT_MAX_CONNECTIONS_PER_HOST` | `32` | `core/hub_defaults.py` |
| `IJSON_MAX_INTEGER` | `9007199254740991` (largest integer a signed frame may hold) | `core/aef_canonical.py` |
| `SESSION_NONCE_BYTES` | `18` (random bytes in a connection's session nonce) | `core/frame_signing.py` |
| `BAD_SIGNATURE_LIMIT` | `5` (refused frames that close a signing connection) | `core/frame_signature_gate.py` |
| `RECHECK_INTERVAL_SECONDS` | `5.0` (signing-key re-check period) | `core/frame_signature_gate.py` |

## The machine-checkable model

The claim/lease/fencing invariants above (`INV-ME-*`, `INV-EF-*`, `INV-LL-*`, and
the atomic-handoff and checkpoint-resume rules `INV-CR-2`/`INV-CR-3`) are checked
mechanically, not only by example. `tests/test_coordination_spec_model.py`
defines a Hypothesis `RuleBasedStateMachine` that:

1. drives a real `SynapseState` through randomised sequences of `claim`, renew,
   `release`, `handoff`, `update_task`, `save_checkpoint`, and time advancement;
2. maintains an independent shadow model of expected ownership, epoch, and
   expiry; and
3. asserts every tagged invariant as a Hypothesis `@invariant` after each step,
   plus a final "everything expires" sweep.

Hypothesis searches for a sequence that breaks an invariant and shrinks any
counterexample to a minimal reproducer. Each `@invariant` names the `INV-*`
identifier it enforces, and the drift guard asserts every enforced identifier is
documented here. That guard checks identifier coverage and constants, not the
semantic meaning of every sentence or every production boundary.
