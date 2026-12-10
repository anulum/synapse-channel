<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — per-message authentication runtime
-->

# Per-message authentication runtime

Per-message authentication is implemented for mutating hub frames as
an opt-in HMAC-SHA256 runtime. It runs after WebSocket connect authentication.
`synapse hub --token` still gates admission, and `--require-message-auth` then
requires a signed frame for every mutating verb except `heartbeat` and the
peer-hub requests. The exact set is `DEFAULT_SIGNED_MESSAGE_TYPES` in
`core/message_auth.py`. [Coverage and upgrading older clients](#coverage-and-upgrading-older-clients)
explains the exemptions and `--message-auth-coverage legacy`.

The default remains off for compatibility and for loopback-only single-operator
use. Operators opt in explicitly:

```bash
synapse hub \
  --db ~/synapse/hub.db \
  --token "$SYNAPSE_TOKEN" \
  --message-auth-key main:"$SYNAPSE_MESSAGE_AUTH_SECRET":project/agent \
  --require-message-auth
```

Clients can sign mutating frames by constructing `SynapseAgent` with
`per_message_auth_key_id` and `per_message_auth_secret`. The client then signs
every covered frame, chat included. Heartbeat frames remain ordinary envelopes.

This runtime does not encrypt payloads, does not replace TLS, does not create
per-agent identity, and does not enforce ACLs. The
[signed events and mTLS](signed-events-mtls.md) runtime adds an Ed25519
signed-event verification path for selected mutating frames, but the HMAC path
described here remains the stable CLI-facing frame-authentication mode.

## Coverage and upgrading older clients

`--require-message-auth` covers **every mutating frame**. The set is
`DEFAULT_SIGNED_MESSAGE_TYPES` in `core/message_auth.py`, and the Python client
signs exactly that set. It covers every verb the registry marks as mutating:
chat, channel membership, the ledger, operation levels and records, identity
enrolment and revocation, acknowledgements, waits and spend requests, as well
as the coordination, delivery, attachment and resource frames. It also covers
the two attachment reads.

Four mutating types stay outside it, on purpose:

| Type | Why it is exempt |
|---|---|
| `heartbeat` | The connect frame. Identity proof and identity binding cover its sender. |
| `multihub_claim_request`, `multihub_message_forward`, `attachment_peer_request` | Requests from a peer hub. Verified peer trust authenticates them, not a client key. |

A registry test holds the set equal to the verb registry. A new mutating verb is
therefore covered unless someone exempts it on purpose.

Clients released before full coverage sign only the first tranche: claims,
releases, task updates, handoffs, checkpoints, the delivery-journal frames, the
attachment frames and the resource offers. On a fully covered hub, their unsigned
chat (or any other newly covered frame) is refused, with
`verification_result: "missing"` and this text:

```text
per-message authentication failed: missing (this hub requires a signature on every mutating frame; upgrade the client, or start the hub with --message-auth-coverage legacy)
```

A frame of the first tranche keeps its plain `per-message authentication failed:
missing`. Receiver sidecars that send `ack` need the per-message key as well.

For an upgrade window, `--message-auth-coverage legacy` keeps the first tranche
only:

- **It needs `--require-message-auth`.** Without it, startup is refused.
- **It warns** when `--require-acl` or `--require-role-claim` is set, because
  ACL and role decisions on the unsigned frames then rest on the connection's
  sender.
- **Paranoid mode refuses it.**

The federation gate does not widen with the client. A cross-domain frame is
admitted on a verified event signature only for the first tranche
(`FEDERATION_SIGNED_MESSAGE_TYPES`). Admitting more verbs across domains is a
separate decision.

## Trust model: connect-once versus per-frame

`--token` authenticates connection admission. Per-message HMAC is an additional
opt-in gate for selected frames, alongside separately configured identity and
ACL checks; token admission alone does not imply that every later frame is
accepted. A loopback bind limits network reachability, not access to one local
operator: other local processes and accounts may reach it. Decide the required
controls from that deployment's trust boundary.

Enable `--require-message-auth` when that assumption no longer holds:

- **More than one party can reach the hub** — a shared workstation, a bound
  non-loopback host, or any deployment where distinct agents connect. Per-frame
  HMAC means a hijacked or reused socket cannot mint state-changing frames without
  the key.
- **Authorship must be attributable** — when a claim, release, or task update has
  to be bound to a key rather than merely to whoever holds the connection.
- **You federate.** Cross-domain frames *require* per-message authentication to
  bind authority: a cross-domain frame on a hub without it is refused
  `signature_not_verified` (see [the federated trust model](federated-trust-model.md)),
  so a federating hub always sets `--require-message-auth`. The hub enforces this
  at start-up: `--federation-store` whose peerings grant cross-domain scope refuses
  to start without `--require-message-auth`, unless `--federation-observe-only`
  declares the store is loaded for diagnostics and deny-closed refusal only.

When configured, the token gates admission in every mode; per-message
authentication adds a per-frame check for the protected types listed above. It is
not a substitute for TLS on an untrusted network — see the boundaries below.

## Frame authentication profile

An authenticated frame remains an ordinary protocol envelope with an `auth`
object:

```json
{
  "sender": "project/agent",
  "target": "System",
  "type": "claim",
  "payload": "",
  "timestamp": 1782648000.0,
  "task_id": "TASK-1",
  "auth": {
    "alg": "hmac-sha256",
    "kid": "main",
    "nonce": "base64-url-nonce",
    "sequence": 1,
    "timestamp": 1782648000.5,
    "value": "hex-hmac"
  }
}
```

The **authenticated frame** bytes come from a **canonical frame**: JSON with
sorted keys and compact separators, with `auth.value` excluded and all other
`auth` fields included. The message authentication code binds the frame type,
sender, target, payload, key id, nonce, sequence, and authentication timestamp.

Each configured **key id** maps to one HMAC secret and at least one allowed
sender. The CLI requires
`--message-auth-key KEY_ID:SECRET:SENDER[,SENDER...]`; embedded callers must
configure `MessageAuthKey(..., senders=...)`. Empty sender bindings fail
closed.

## Replay controls

Per-message authentication includes replay protection:

- A **nonce** makes each authenticated frame unique for a key id and sender.
  The replay identity is the triple `(key_id, sender, nonce)`.
- The **signed sequence metadata** is authenticated so it cannot be rewritten
  in transit. By default it is **not** a monotonic replay floor: nonce
  uniqueness remains the identity. That avoids false replay failures after a
  client reconnect resets an in-memory sequence counter.
- A **timestamp window** rejects signed frames outside
  `--message-auth-window-seconds` seconds in the past plus a small future clock
  skew allowance. The default past window is `10.0` seconds and the default
  future skew is `1.0` second (approximately a `-10 s / +1 s` signed-frame
  budget relative to server time). Federation availability assumes clocks stay
  inside that budget.
- A bounded **replay cache** records recent nonces. The default
  `--message-auth-replay-capacity` is `4096` entries. After expired entries are
  evicted, a full live cache rejects new signed frames rather than evicting
  in-window nonces and reopening replay.
- The existing idempotency key remains part of mutating retry semantics; it is
  not a replay-protection system by itself. The reusable signed client emits a
  fresh idempotency key on signed mutating frames that did not already provide
  one.

### Capacity planning and principal fairness

The replay capacity is global to one hub, not partitioned by key or sender. This
keeps memory bounded and never discards a live nonce, but authenticated senders
share the same admission budget. Once the live window contains 4,096 accepted
nonces, every new authenticated mutation is refused until at least one entry
expires. The refusal deliberately uses the existing `replayed` result so a
caller cannot use error detail to distinguish a known nonce from capacity
pressure.

The secure flood limits bound how quickly that condition can occur; they do not
reserve replay capacity per principal. Under the default 10-second replay
window, one host can admit at most `100 + 500 × 10 = 5,100` frames from its
initial burst and sustained allowance. Four fully active principals remain just
below cache capacity (`4 × (20 + 100 × 10) = 4,080`), while five can reach the
host ceiling and fill the cache after an idealised `(4,096 − 100) / 500 = 7.992`
seconds. This is an admission envelope derived from configured token buckets,
not a throughput benchmark; protocol processing and scheduling can only delay
the point at which it is reached.

The alternatives have different replay guarantees:

| Policy | Memory bound | In-window replay resistance | Fairness consequence |
| --- | --- | --- | --- |
| Current global fail-closed cache | Fixed global cap | Preserved | One sender set can consume the shared budget. |
| Per-principal quotas alone | Quota × active principals | Preserved within each quota | Fair per principal, but total memory is not globally bounded. A second global admission rule is still required. |
| Bounded LRU eviction | Fixed global cap | **Broken** | Evicting a live nonce lets the evicted signed frame verify again; this policy is rejected. |
| Larger global cap | Higher fixed global cap | Preserved | Moves the saturation point linearly but does not isolate principals. |

For that reason the runtime retains the current fail-closed policy. Operators
who expect more than four principals to sustain authenticated mutations near
the secure ceilings should size `--message-auth-replay-capacity` from the
configured replay window and aggregate admitted rate, while keeping a finite
global bound. A future fairness policy must combine per-principal reservations
with a global cap and prove that it never evicts an in-window nonce.

### Runtime default: durable with a journal, process-local without one

When `--require-message-auth` is paired with `--db`, the CLI automatically
opens a separate FULL-synchronous nonce ledger at `<DB>.message-auth.db`.
Accepted nonce history therefore survives a hub restart. `--db-key-file`
protects both the authoritative journal and this derived replay ledger through
SQLCipher; the CLI never silently creates a plaintext replay sidecar beside an
encrypted journal. Override the location with `--message-auth-replay-db`.

Without either `--db` or `--message-auth-replay-db`, the cache remains
**in-memory only** and the CLI prints a warning. A restart then clears accepted
nonce history, so a captured signed frame still inside the timestamp window can
verify again. The tighter default window and signed-client idempotency keys
bound that compatibility residual. Durable command idempotency is separate: a
journal-backed hub may replay an already-applied mutating response by
idempotency key without restoring per-message-auth nonce memory.

### Clock steps cannot reopen an evicted nonce

Eviction and freshness share one floor. Each replay authority keeps a
high-water mark `H` that only grows, evicts a nonce only when its timestamp is
below `H - window`, and refuses every timestamp below `H - window` as
`expired`. An evicted nonce therefore stays inadmissible whatever the wall
clock does later. The durable ledger writes `H` in the same transaction as the
eviction, so the floor survives a restart.

`H` advances with a clock anchored to monotonic time. It follows the wall clock
down at once and up while the wall clock is at most one second ahead. A larger
forward difference counts only after it has held for `max(60 s, 6 × window)`,
a derived constant. A forward step reverted within that time evicts nothing
and refuses nothing afterwards. One that holds longer is taken as a real
correction. If it is reverted later anyway, frames stamped with the true time
are refused until the wall clock passes the floor again: a refusal window of
about the step's size, never a replay.

Two cases fail closed by design and show the same refusal window:

- **a restart while the wall clock is ahead:** the new process anchors to the
  wall clock it finds, so the floor rises; after the step back, frames stamped
  with the true time are refused until the clock catches up;
- **the first open of a ledger written before the mark existed:** the floor is
  taken from its newest retained timestamp, and if that row dates from a
  forward glitch, the floor starts that high.

A refusal below the floor while the wall clock has stepped back is logged once
per episode: "refused a frame below the hub's replay floor; hub clock stepped
back", with the floor, the wall clock and the size of the step. Encrypted
payloads below the floor are refused `stale`.

### Optional durable nonces and sequence floors

The hub CLI attaches `DurableMessageAuthReplayStore` automatically when
`--require-message-auth` and `--db` are both present. Embedders may attach the
same store directly to `MessageReplayCache`. Sequence floors remain **opt-in**
through `--message-auth-sequence-floor-mode`:

| Mode | Behaviour |
|------|-----------|
| `off` (default) | Sequence is metadata only; durable store (if attached) still persists nonces. |
| `compat` | Floor advances on accept; a lower sequence with a **new** nonce is still admitted (reconnect-safe). Same nonce remains `replayed`. |
| `strict` | `sequence <= floor` for that `(key_id, sender)` is refused as `sequence_mismatch`. Clients must keep counters monotonic across restarts. |

The Python client derives its sequence from the clock without persisting a
client-side floor.
Each frame's sequence is the wall clock in microseconds, or one more than the
previous frame if the clock has not advanced
(`core.message_auth.next_message_auth_sequence`). This is monotonic within one
client state. After a restart, `strict` accepts the new sequence only if the
clock-derived value exceeds the retained hub floor. Clock rollback or a restart
in the same microsecond can produce `sequence_mismatch`; this rule alone does
not guarantee stateless monotonic restart. Where that guarantee is required,
the client policy must reserve sequences durably before transmission and
coordinate all producers using the same key and sender. The built-in clock-only
policy does not supply that custody. Clients up to Core 0.99.31 numbered frames from 1 in every
process and are refused by `strict` after a restart. A custom client must also
keep its sequence increasing across restarts; an in-memory counter or the same
clock rule alone does not establish that guarantee.

Durable I/O faults fail closed (verification refuses the frame). Capacity-full
behaviour matches the in-memory cache. `compat` and `strict` are refused at
startup unless a durable replay path exists; an in-memory sequence floor would
misrepresent its restart guarantee. Server replay-floor durability and the
client's sequence-generation policy are separate requirements.

Verification produces stable **verification result** strings: `ok`, `missing`,
`expired`, `unknown_key`, `revoked_key`, `bad_authentication`,
`sender_mismatch`, `sequence_mismatch`, and `replayed`. Hub refusals return an
`error` frame with `verification_result` set to the refusal reason.

## Key lifecycle

The runtime keeps keys local and explicit:

- Add one or more `--message-auth-key KEY_ID:SECRET:SENDER[,SENDER...]` values
  to the hub.
- Rotate by adding a new key id for new clients while keeping the older key id
  available until its replay and operational retry windows have passed.
- Embedded callers can mark a `MessageAuthKey` as revoked; frames naming that
  key id fail with `revoked_key`.
- Do not put secrets in shell history, service files, logs, receipts, or
  diagnostics. Prefer environment files or a local secret manager when running
  a long-lived service.

### Rotating keys without a restart (`--message-auth-key-set`)

`synapse hub --message-auth-key-set PATH` reads the keys from an owner-only
JSON key set instead of the command line. Each entry names its key id, the
owner-only file that holds its secret (a relative path is resolved against the
set file's directory), the senders that may sign with it, and an optional
validity window; the set file itself holds no secret:

```json
{"version": 1, "keys": [
  {"key_id": "agent-a-2026-11", "secret_file": "agent-a-2026-11.key",
   "senders": ["project/agent-a"], "not_after": "2026-12-01T00:00:00Z"},
  {"key_id": "agent-a-2026-12", "secret_file": "agent-a-2026-12.key",
   "senders": ["project/agent-a"], "not_before": "2026-11-25T00:00:00Z"}
]}
```

- The hub checks the set file and every secret file it names every second.
  Replacing the set file, or only a secret file, rotates the keys without a
  restart; the change is in force from the next check, so within about one
  second. A file that fails validation, or a secret file that is missing,
  empty, linked or readable by others, is not applied: the last accepted keys
  stay in force.
- A verification never reads a file or waits for the journal. It looks the key
  up in the set in force, which a check replaces whole, so it sees the old set
  or the new one, never a mixture. The files are read and the audit rows are
  written in worker threads, off the hub's serving loop. A key revoked by
  editing the file therefore stays usable until the next check.
- A key before its `not_before` is unknown (`unknown_key`); a key at or past
  its `not_after` is refused `expired`; a key removed from the file is unknown.
- The replay cache, and its durable ledger when configured, is never reset by a
  reload: a frame admitted once stays refused `replayed` for the whole window,
  even if its key is removed and later added back.
- To rotate one sender, list the new key beside the old one with a later
  `not_before`, move the client to it, then remove the old key or let it reach
  its `not_after`.
- With a journal the hub writes audit rows that hold key ids and names, never a
  secret: `message_auth_key_set_applied`, `message_auth_key_set_rejected`,
  `message_auth_key_expired` (once per key while one hub process runs) and
  `message_auth_key_retiring_admission` (once per key, sender and hour while
  one hub process runs, when a frame is verified with a key that a newer key
  valid for the same sender is meant to replace).
- Those rows are queued where they arise and written at the next check, so an
  expiry or a retiring admission is journalled up to about one second after the
  verification that saw it. A row the journal refuses stays queued for the next
  check, and the hub writes the queue once more when it stops serving. The
  queue holds at most 4096 rows; if the journal stays unavailable longer, the
  rows past that are counted, and `message_auth_key_audit_overflow` records the
  count once the journal takes rows again.
- It cannot be combined with `--message-auth-key` or `--message-auth-key-file`.
  The secure, team-secure and paranoid presets and the attachment posture
  accept it as per-message authentication. Embedded hubs pass
  `MessageAuthKeySet(path)` as `per_message_auth_keys`.

Lost-key recovery remains an operator action, not a hub action.

## Relationship to signed events

Per-message authentication and signed events solve different problems:

- Per-message authentication rejects a bad incoming frame before it mutates hub
  state.
- The embedded signed-event alternative verifies protected incoming frames.
  Later verification needs the complete original signed envelope and explicit
  trust, time and replay context. Ordinary claim journal snapshots omit that
  envelope; exports, relay or postmortem reconstruction do not restore it.
  Row MACs, Merkle commitments and native AEF receipts are separate evidence
  mechanisms, not the original sender signature.

An exposed deployment may need both. The hub gate can now accept either a valid
HMAC `auth` envelope or a valid Ed25519 `signature` envelope when an embedded
runtime provides a signed-event trust bundle. CLI trust-bundle loading remains
future work, so command-line operators still use `--message-auth-key` for this
runtime.

## Per-connection identity signatures (`--require-signed-frames`)

With `--require-signed-frames`, every frame after a connection's registration
must carry a `frame_signature` made with the identity key that proved the
connection: an operator-enrolled key (`--identity-trust` with
`--require-identity-binding`) or the key pinned to the name on first use.
That includes read requests and types the hub does not know. Handling any
frame on a registered connection refreshes the sender's presence and
liveness and clears its dead-letter record, so no frame passes unsigned. The
key is not checked against a project scope, as at registration: the
`<project>/<agent>` sender name the key must list already fixes the project.

The envelope is `{version: 1, algorithm: "ed25519", key_id, hub_id,
session_nonce, seq, value}`. `hub_id` and `session_nonce` come from the
connection's `welcome`, and `seq` starts at 1 and must grow on every signed
frame of the connection. The signature covers the prefix
`synapse-channel:frame-signature:v1` and a NUL byte, followed by the RFC 8785
(JCS) bytes of the whole frame with only `frame_signature.value` left out. So a
signed frame may hold integers only within ±(2**53 − 1) and only finite
numbers, and its strings may not hold lone surrogates. The shared vectors in
`tests/fixtures/frame_signature_vectors.json` pin these bytes for every
client.

The hub checks the frame as it arrived, before registration touches any field,
and looks the key up again for each frame. A refused frame gets an `error`
whose `verification_result` is one of these:

| `verification_result` | Meaning | Connection |
| --- | --- | --- |
| `frame_signature_required` | No `frame_signature` | stays open |
| `frame_signature_malformed` | The envelope is incomplete, or the frame holds a value RFC 8785 cannot represent | stays open |
| `frame_signature_wrong_key` | Signed with a key other than the one that proved the connection | stays open |
| `frame_signature_wrong_hub` | Signed for another hub | stays open |
| `frame_signature_wrong_session` | Signed for another connection | stays open |
| `frame_signature_replayed` | `seq` not above the last accepted one | stays open |
| `frame_signature_invalid` | The signature does not verify | stays open |
| `frame_signature_key_untrusted` | The key was revoked, expired, no longer names the sender, or its pin changed | closed (4013) |
| `frame_signature_no_identity` | The connection registered without a verified identity signature | closed (4013) |

A connection that only listens sends no frame to check, so the hub also
re-checks every signing connection's key without one: at once after any
online enrolment, rotation or revocation (`synapse identity enroll` and
`synapse identity revoke`), and every five seconds while it serves, which
catches a key that expired: a listening connection stays open at most about
five seconds after its key expires. A connection whose key no longer
qualifies gets `frame_signature_key_untrusted` and is closed with 4013. A
connection that is already going away and cannot be told or closed is
logged; it stops neither the re-check of the others nor the hub. This includes the
connection that rotated or revoked its own key: it receives its result
first, then reconnects with the new key. A connection evicted by an
operator's change to its key keeps the rotation close code 4018. Reclaiming
an identity pin already closes the name's live connection.

After five refused frames on a connection, counted in total and not only in
a row, the connection is closed with 4013. When
`--require-message-auth` is also set, a frame in its protected set needs both
the HMAC `auth` envelope and the frame signature. The frame signature covers
`auth` as well.

A refused keyed `release` names its `release_operation_id` and `task_id`, as
every other refusal of a release does, so `synapse lock` and `synapse release`
can report "refused" instead of "unknown". Those fields are read from the
frame as received, before any signature is trusted, so a
`frame_signature_*` refusal means only that one frame was refused. On a
connection that someone else can write to, the refused frame may not be the
client's own. `synapse lock` still reports that the lease may remain held.
With either command, `synapse release --confirm-only` reads the operation's
durable outcome.

A hub with the flag says so in every welcome with
`"frame_signatures": "required"`. The Python client signs on its own from that
welcome: every `synapse` command, the MCP server and the waiter sign each
frame after registration with the key they registered with, and send
unchanged frames to a hub that does not ask. A value a signature cannot cover
(an integer beyond ±(2**53 − 1), a non-finite number or a lone surrogate) is
refused before anything is sent. The JavaScript client (`clients/js`) signs
the same way when it is given a `frameSigner` (see `docs/js-client.md`) and
rejects `connect()` to such a hub without one. The Go client (`clients/go`),
the VS Code extension and the cockpit do not sign yet; a hub with the flag
refuses their frames with `frame_signature_required`, and the error tells the
client to upgrade.

The hub refuses to start with `--require-signed-frames` when it serves
multi-hub peers (`--multihub-serving-policy`, `--relay-peer`, `--message-peer`).
A peer hub proves itself with its certificate and has no identity key to sign
with. It also refuses to start without the `encryption` extra. On a hub
without operator identity binding, `--require-signed-frames` already refuses
a registration that proves no key; `--require-identity-proof` refuses it on
its own, without requiring signed frames (see `docs/identity-and-acl.md`).

## Boundaries

The implemented runtime proves that a covered mutating frame was signed by a
configured HMAC key holder inside the accepted timestamp window. It does not
encrypt payloads, does not replace TLS, does not replace the signed-event trust
bundle for multi-host tamper evidence, does not replace per-agent identity,
does not replace ACL enforcement, does not sandbox connected agents, and does
not make a shared-token hub safe on an untrusted network by itself.

The protected set covers every mutating frame except `heartbeat` and the
peer-hub requests. Under `--message-auth-coverage legacy` it is the first
tranche. It runs after WebSocket admission and hub
sender resolution; it does not authenticate initial name binding, presence,
heartbeat traffic, or takeover of a live identity.

The separate opt-in [identity and ACL controls](identity-and-acl.md) bind enrolled
keys and check permitted verbs and targets on their documented surfaces. HMAC
alone proves possession of a configured shared key, not which individual key
holder acted, and does not install those identity or permission controls.

The local-first tradeoff is key-management complexity. Loopback-only single
operator use can stay unsigned. Exposed deployments need explicit keys, sender
binding, replay cache bounds, key rotation, revocation procedures, diagnostics,
and operator review before per-message authentication is treated as one part of
a broader hardening profile.
