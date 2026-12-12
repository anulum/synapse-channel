<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Multi-hub sync (CRDT) research

Synapse today is single-hub authoritative: one hub owns presence, claims, the
board, and the durable event log, and every agent talks to it. This research lane
asks whether several hubs — across hosts or domains — could synchronise their
coordination state while keeping the two invariants that make Synapse worth using:
**claim safety** (authoritative hubs do not grant overlapping live file scopes)
and **local-first** (a hub stays correct and usable offline for the work it owns).

The honest answer drives the whole design: most coordination state can be merged
conflict-free, but **claims cannot** — granting a lease is mutual exclusion, the
exact opposite of a conflict-free merge. So the design splits state by what is
actually CRDT-suitable and routes claims through ownership, not gossip.

## Runtime status

What exists is single-hub plus operator-managed peering, not state sync:

- One **`SynapseHub`** is the authoritative source of truth; the durable SQLite
  event log is replayed on restart so a single hub already survives crashes.
- Multi-host deployments can use **mutual TLS peer trust bundles** (see [signed
  events and mTLS](signed-events-mtls.md)) to authenticate peer hubs, and the
  [federated trust model](federated-trust-model.md) scopes which domain owns which
  project namespaces.
- The **relay log** and **`synapse ingest`** export the event stream read-side,
  which is the seam a downstream consumer (or a peer) could replay.

The opt-in multi-hub primitives route a claim to its owning hub and detect a known ownership
partition at runtime from the peers observed asserting a namespace. The hub populates that
feed itself: `synapse hub --multihub-watch PEER=URI` (repeatable, requiring
`--namespace-owner`) runs a standing follower (`core/multihub_watch.py`) that polls each
named peer on a bounded interval and folds the observed claims into the assertions the
ownership gate consumes. A peer's claim stops asserting once that peer's own journal reaches
the claim's lease, so a lapsed claim does not hold a namespace partitioned. A peer that journals nothing
after its lease has passed keeps asserting until it does; a silent or unreachable peer is
resolved by the operator re-establishing ownership. Naming a peer is the operator confirmation for the always-on
outbound connection — nothing is auto-discovered — and a failed poll keeps the last
successful observation, so an outage never lets a contested namespace silently resume
granting. A non-UTF-8 wire frame, or an event carrying an empty `kind`, lone UTF-16
surrogates, or non-finite numbers, fails only that poll closed — leaving the peer's
cursor unadvanced and the last successful observation intact — while the standing watch
keeps polling and does not quarantine the peer unless equivocation is proven. When the hub has a durable journal, entering or changing a contested
namespace appends `multihub_partition` at FULL durability; a successful,
non-empty history refresh from every persisted contestant that proves the namespace
uncontested appends `multihub_heal`. An empty or failed refresh is not healing evidence. An
unresolved partition is restored into the refusing assertion feed after restart,
and an entirely failed poll cannot manufacture a heal. Both events project through
the universal-receipt view as `federation` evidence without changing coordination
replay. An operator can still wire the feed by hand (`asserting_owners` over a
follower's view) in library deployments. The
honest-peer read-side merge layer, the cross-host event-log pull that lets one hub *observe* another over
a real connection, the **serving-side** gate that lets a hub refuse to serve its log to an
untrusted peer from the live connection, the **claim-forwarding** path that routes a claim to
its owning hub and relays the verdict, and **runtime partition detection** that refuses a
contested namespace, have shipped:

- `core/multihub_merge.py` — the content-bound event-log union: it tags each event with
  its authoring hub, binds `(hub_id, seq)` to a canonical fingerprint of the complete
  event, merges honest append-only logs into a grow-only set, replays them in the
  deterministic `(ts, hub_id, seq)` order, and reports the per-hub resume cursor.
  Exact duplicates collapse; different content at one identity raises a typed
  equivocation error and no arrival-order or timestamp winner is selected.
- `core/multihub_fold.py` — folds that merged order into the observed mergeable view: the
  board (verified causal heads, then display-only last-write-wins among unresolved heads),
  the grow-only progress ledger, and the
  **observed claim** view — the latest claim each peer reports, tagged with its hub, marked
  advisory, cleared on release or once the granting hub's own journal reaches the claim's
  `lease_expires_at`, and **never granted**. Only the granting hub's clock counts.
  The follower compares integer expiries exactly, including renewals beyond
  the precision or range of floating-point timestamps. It can observe a lapse
  before the granting hub's release event arrives. A claim is observed by its public
  fields only: a hub serves, and a follower keeps, the public view of each claim,
  task update, checkpoint and handoff event
  (`core/multihub_public_view.py`), so the credential-derived quota principal and the
  forwarding peer stay in the owner's own journal. The board contract is explicitly
  non-authoritative: JSON exposes its policy, complete event fingerprint, and each
  displayed task's winning `(timestamp, hub_id, seq)` provenance. Task writes may name
  one content-bound parent. The fold verifies the parent event identity, complete-event
  fingerprint, and task id before removing that proven ancestor from the candidate heads;
  a unique causal head wins even when its clock is behind. It emits a payload-free
  unresolved conflict when remaining heads have different task-record fingerprints.
  Missing, malformed, or mismatched parents suppress nothing. The conflict proves
  disagreement, not concurrency: absent edges and NTP/clock-skew metadata are not vector
  clocks or causal proof.
  Partition detection uses a stricter sibling fold keyed by `(hub_id, task_id)`, so a
  release from one hub cannot erase another hub's equal-named task from the authority
  signal even though the general display view remains last-writer-wins by task id.
- `core/multihub_follower.py` — a read-only `MultiHubFollower` that tracks a per-peer
  `seq` cursor, fetches a peer's events past it through an injected transport
  (`store_fetcher` reads a peer `EventStore` over its `read_since` seam), folds the union,
  and returns the observed view. Network fetchers also expose the peer's latest
  wire-version negotiation and welcome-frame clock skew, so a follower can report
  whether timestamp-ordered evidence is being read across materially skewed hubs.
  Observe-only by construction: it grants no claim and, losing a peer, simply stops
  advancing that peer's cursor — the fail-closed posture. The complete fetched batch is
  validated before publication: an equivocation freezes the prior view and cursor,
  quarantines the peer, and, when a journal is configured, records bounded digest-only
  evidence. Quarantine survives restart and only an explicit operator recovery naming a
  new log generation or accepted checkpoint clears it. Gaps and unseen rollback sequences
  also fail before publication. It is exposed to operators as `synapse multihub observe`
  (the walkthrough below).
- `core/multihub_wire.py`, `core/handlers/multihub.py`, and `core/multihub_transport.py` —
  the cross-host pull: a request/snapshot message pair on the hub server lets a peer ask for
  the events past a cursor, and `network_fetcher` drops a network reader into the same
  follower in place of `store_fetcher`. `core/multihub_federation.py` gates the pull
  through the optional library authoriser (federation policy composed with peer
  verification). `network_fetcher` defaults to no pull-side authoriser; the CLI
  `synapse multihub follow` selects an endpoint and optional token/server pin,
  rather than installing that library policy automatically.
- `core/multihub_serving.py` — the serving-side mirror of that gate. A hub configured with a
  `MultiHubServingPolicy` reads the certificate the peer presents on the **live** mutual-TLS
  connection, or accepts the explicitly configured registration-identity alternative,
  and runs `authorise_multihub_peer`. The optional library pull-side policy uses
  the same composition. A peer without its configured grant or valid identity proof is
  answered with an empty snapshot — the same shape as "no new events", without
  disclosing log contents. Connection/handshake metadata remains a separate
  surface. A hub with no policy refuses every peer — the gate is fail-closed by
  default.

The production CLI loads that policy through `--multihub-serving-policy FILE`.
The strict version-one JSON names one audited federation store, one client CA,
and exact sender/domain/namespace/signing-key grants. Relative paths resolve
beside the policy; unsafe, symlinked, duplicate, unknown, or inconsistent input
refuses startup. Native TLS requests a client certificate for multi-hub frames
while ordinary local clients may still connect without one; the multi-hub gate
then denies a missing, revoked, wrongly pinned, or out-of-scope identity.

A grant may also name an `identity_key_id`. That peer then proves its sender
without a client certificate:

- The hub must run with `--identity-trust FILE --require-identity-binding`.
- That bundle must hold the key, unrevoked, bound to the grant's `sender`.
  Otherwise the hub refuses to start, because the grant could never be met.
- The peer signs its first frame with that key: `synapse hub
  --peer-identity-key`, or a Fleet follower's `identity` key.
- The hub records the key a registration was verified under against the bundle,
  never a trust-on-first-use key. The identity key then stands in for the
  certificate. The serving policy still evaluates the configured peering,
  namespace and credential grants. This registration proof does not establish
  an Ed25519 signature on every request or returned journal event.
- A signature survives a TLS-terminating proxy, where a client certificate does
  not. The grant proves the peer for log pulls and for forwarded claims,
  messages, operator relays and dead-letter forwards alike.
- A grant without `identity_key_id` still requires the live certificate, and its
  peering still needs a certificate pin.
The policy, federation store, and client-CA file must each be owned by the
effective hub service user and use mode `0400` or `0600`. Core captures all
three through full-component no-follow descriptor reads; OpenSSL receives the
captured CA bytes and never reopens the configured path.

An admitted log pull reads the selected hub's complete retained journal window,
not a per-project projection. The grant's namespace is an admission check,
not an event filter. Share a journal only with a peer entitled to that data;
private-channel membership does not turn this export into tenant isolation.
Attachment bytes have their separate recipient grant below.

### Content identity, quarantine, and recovery

The honest-peer convergence contract requires one immutable value for every
`(hub_id, seq)`. Core fingerprints the authoring hub, sequence, exact timestamp,
event kind, and recursively type-tagged payload. Mapping insertion order does not
change the digest; payload type changes do. Wall-clock time remains display metadata
and never resolves a collision.

If an authenticated, pinned, or signed peer presents a second fingerprint for an
accepted identity, authentication does not excuse the conflict. The follower validates
the whole candidate batch before replacing its event union, cursor, protocol metadata,
or clock-skew metadata. It then refuses the batch, retains the prior observed state,
and blocks subsequent automatic polls for that peer. A durable watcher appends one
`multihub_equivocation` record with the peer, sequence, both SHA-256 fingerprints,
local detection time, and observer identity; it never stores the event payload. These
rows and explicit recoveries project through `universal-receipts` as `federation`
evidence.

Recovery is a ceremony, not a reconnect. The operator must identify who accepted the
recovery, provide a reason (stored only as a digest), and name the log generation or
checkpoint the operator accepted. Core commits `multihub_equivocation_recovery` before
discarding that peer's old observed history and cursor. The next poll begins from zero
after that recorded ceremony; the current wire does not independently attest the
generation label. A stronger signed hash chain with previous-event digests and checkpoint
verification remains future work; this containment detects collisions and cursor-shape
violations but does not claim Byzantine consensus.

For the built-in durable watcher, stop the local hub and run:

```bash
synapse multihub recover --journal ./hub.db --peer-id west \
  --operator incident-commander --reason "checkpoint verified" \
  --new-log-generation west-generation-2
```

Restart only after that command succeeds. It refuses an unknown or already recovered
peer and cannot silently clear a live process's in-memory quarantine.
Recovering one peer leaves other peers' quarantines in place. If the command
reports a journal error, check the journal and the recorded recovery events
before retrying. A second invocation for an already recovered peer exits
with code 2 without appending another recovery.

```json
{
  "version": 1,
  "federation_store": "federation.json",
  "client_ca_file": "client-ca.pem",
  "grants": [
    {
      "sender": "syn-west",
      "domain_id": "west.example",
      "namespace": "PROJECT",
      "signing_key_id": "PROJECT:hub:2026-07"
    },
    {
      "sender": "fleet-behind-proxy",
      "domain_id": "fleet.example",
      "namespace": "PROJECT",
      "signing_key_id": "PROJECT:fleet:2026-09",
      "identity_key_id": "fleet-behind-proxy-2026-09"
    }
  ]
}
```

Outbound secure routes share one paired owner-only identity configured by
`--multihub-client-certfile` and `--multihub-client-keyfile`. Every such watch,
claim, or relay route must also carry its named SHA-256 server pin. Claim and
relay maps stay independent, and the relay connector is also used for the
content-free dead-letter escalation pointer. Captured client material is loaded
at process startup; rotate it by restarting the Core hub.
Use `--require-relay-reason` to make every governed action explain itself and
`--require-two-person-relay` to hold it for a distinct trust-domain principal;
these policies apply equally to direct and routed relays. On a journal-backed
hub, a validated inbound pending audit restores only the first-principal quorum
after restart. A later terminal audit removes it, and malformed or contradictory
evidence restores no quorum. Keyed pending, applied, and completed-quorum no-op
verdicts exact-replay only after the current peer certificate, relay scope, and
namespace ownership are authorised again.

- `core/multihub_watch.py` — the hub's own standing follower: polls each operator-named
  peer over that same pull, folds the observed claims with the gate's namespace
  derivation, and holds the per-namespace asserting-hub view partition detection
  consumes. Opt-in via `--multihub-watch`; fail-closed for authority (a failed poll
  keeps the last successful observation; a non-UTF-8 frame or an event with an empty
  `kind`, lone surrogates, or non-finite numbers fails only that poll closed with the
  cursor unadvanced while the watch keeps polling and without quarantining the peer
  unless equivocation is proven).
- `observed_peers.py` — the operator-surface adapter for the same read-only pull:
  `synapse who`, `synapse status`, `synapse state`, and `synapse dashboard` accept
  repeatable `--observed-peer HUB=URI` flags, fold each peer locally, and render
  the result as `observed@HUB` advisory state without changing the local hub. When
  the peer advertises a usable welcome timestamp, the row and JSON payload include
  local-minus-peer clock skew alongside cursor lag.

## Observing a peer — a two-hub walkthrough

The read-side layer above lets one operator *observe* another hub's coordination with no
cross-hub service running. On a single machine — or any shared filesystem — run two hubs
with separate event stores, do some work on each, and read the other's state.

### 1. Run two hubs

Each hub owns its own durable event store (`--db`):

```bash
synapse hub --port 8876 --db ./east.db &
synapse hub --port 8877 --db ./west.db &
```

### 2. Coordinate on each

Declare a task on each hub, and claim a file scope on one:

```bash
synapse task declare build --title "Build the wheel" --uri ws://localhost:8876
synapse git-claim build --paths src/ --uri ws://localhost:8876

synapse task declare docs --title "Write the docs" --uri ws://localhost:8877
```

### 3. Observe the peer

East's operator reads west's coordination, read-only, straight from its event store:

```bash
synapse multihub observe --peer-db ./west.db --peer-id west
```

```text
observing peer 'west' — 1 tasks, 0 progress notes, 0 observed claims
board (verified causal heads; display LWW among unresolved heads — non-authoritative):
  [open] docs — Write the docs [display source west#1 @ 1]
```

And west's operator observes east — including east's claim, which appears as an
*observed* claim, never granted locally:

```bash
synapse multihub observe --peer-db ./east.db --peer-id east
```

```text
observing peer 'east' — 1 tasks, 0 progress notes, 1 observed claims
board (verified causal heads; display LWW among unresolved heads — non-authoritative):
  [open] build — Build the wheel [display source east#1 @ 1]
observed claims (advisory — not granted):
  build -> <agent> @ east
```

`observe` reads the peer's event store through the same `read_since` seam the follower
uses — SQLite WAL lets it read alongside the live peer hub — and prints the folded state.
It grants nothing: a peer's claim is advisory here, and a real claim is still made on the
owning hub. Add `--json` for a machine-readable `ObservedState`. The JSON retains the
existing `board` records and adds `board_policy` plus per-task `board_provenance`, including
the complete `event_fingerprint` needed by `task declare|update --causal-parent`. Consumers
must not use the display winner as authoritative task truth. A `causal: true` provenance
means a verified parent chain selected a unique head, not that the observed board grants
local authority.

If two hubs publish different updates to the same parent, both updates
remain visible as contenders. The parent cannot win even if its clock ran
ahead. A subsequent update on one hub can resolve the conflict by citing
the other update as its causal parent. Its local sequence already covers
the first update. If explicit references create a cycle, the fold discards
those references for that task and keeps the per-hub sequence order.

Malformed parent metadata is privately refused before a local task write or
retry-key result is committed. Authored validation reasons are preserved;
unexpected parser faults return fixed text. A corrected request can reuse the
same key. Invalid observed parent metadata remains `invalid` provenance and
never suppresses a contender; the typed refusal keeps `ValueError` compatibility.

### 4. Follow a peer over the network

When the peer is on another host with no shared filesystem, `follow` pulls its event log
over a real connection instead of reading a file. It asks the peer for the events past a
cursor and folds the same observed view:

```bash
synapse multihub follow --peer-uri wss://west.example:8876/ --peer-id west
```

```text
observing peer 'west' — 1 tasks, 0 progress notes, 0 observed claims
board (verified causal heads; display LWW among unresolved heads — non-authoritative):
  [open] docs — Write the docs [display source west#1 @ 1]
```

`follow` is the network counterpart of `observe`: it drops a network fetcher into the same
follower, so it grants nothing either and a peer's claim stays advisory. Pass `--token` for
a secured peer hub, `--limit` to bound the batch, and `--json` for the machine-readable
`ObservedState`. The peer's serving policy independently admits the requesting
connection or returns an empty refused view. A token or server pin alone does
not satisfy a configured client-certificate/registration grant. The bare CLI
does not provision those credentials or install the library pull-side
`peer_authoriser`; configure a compatible Core/Fleet or library peer profile.
When a library authoriser is supplied, its denial stops the fetch before connecting.

For a `wss://` peer whose certificate is self-signed or private-CA, pass
`--pin sha256:<hex>` to trust the peer by its live certificate pin instead of a
CA chain — the same pin recorded in the peer's federation bundle and printed by
`synapse federation fetch`:

```bash
synapse multihub follow --peer-uri wss://west.example:8876/ --peer-id west \
  --pin sha256:9b1f63a2c8d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d8e9f0
```

The pin is compared against the certificate presented on the TLS socket before
any snapshot frame is decoded; a mismatch, a missing certificate, or a plaintext
`ws://` URI fails the pull closed and the follower's cursor stays unadvanced.
The library counterpart is
`synapse_channel.core.multihub_transport.pinned_connector`.

On connect, the network fetcher also reads the peer hub's advertised
`welcome.protocol_version`. A mismatch does not fail the pull: the fetcher logs an
operator-visible warning, records the negotiated lowest-common wire version for
the `MultiHubFollower`, and keeps optional features gated to that effective
version. Peers that omit the field are treated as legacy wire version `1`.

### 4a. Add observed peers to operator surfaces

The day-to-day operator surfaces can show the same advisory peer state without
switching to the dedicated `multihub` command:

```bash
synapse who --observed-peer west=wss://west.example:8876/
synapse status --json --observed-peer west=wss://west.example:8876/
synapse state --observed-peer west=wss://west.example:8876/
synapse dashboard --observed-peer west=wss://west.example:8876/
```

Each command fetches the peer with the multi-hub log request path, folds the
events locally, and labels output `observed@west`. A peer outage renders an
unreachable peer row; it does not make the local hub unhealthy and does not
grant, revoke, or route a local claim. Use `--observed-token` for secured peers
and `--observed-timeout` to bound each pull. For a self-signed `wss://` peer, add
`--observed-pin HUB=sha256:<hex>` (repeatable) — the same pull-side certificate
pin as `multihub follow --pin`; a pin naming a hub that `--observed-peer` does
not fetch is refused, so a typo cannot silently leave the real peer unpinned. When the peer's welcome frame
carries a finite timestamp, `who` rows include `skew=+/-Ns`, `status` includes
the largest observed absolute skew, and JSON outputs carry
`clock_skew_seconds`.

### 5. Trace causality across the hubs

With both logs at hand, `synapse causality causes ./east.db west:9 --peer west=./west.db`
answers the causality queries over the *merged* logs: events keep their global identity
`hub:seq`, the recorded relations (lifecycle, dependency, contention) are derived over the
deterministic merged order, and an edge whose endpoints two different hubs authored is
tagged `federation` with the underlying relation as its basis — so a release on one hub
that satisfied a `depends_on` claimed on another renders as `federation:dependency`. The
same honesty boundary as the fold applies: cross-hub precedence is ordered by event
timestamps across the hubs' clocks (there is no shared sequence), so a federation edge is
clock-ordered evidence, and the query observes and grants nothing. See
[the CLI guide](cli.md) for a worked cross-hub example.

For encrypted journals, supply one owner-only key file with `--db-key-file`.
The primary and all peers must use the same SQLCipher key. A rejected key
stops the whole query before it prints any results.

If the operator has measured peer skew from `synapse doctor --federation-peer`
or an observed-peer pull, pass it into the offline causality report:

```bash
synapse causality causes ./east.db west:9 \
  --peer west=./west.db \
  --clock-skew west=-6.4 \
  --skew-warn-seconds 5
```

The report then adds a clock-skew warning when the absolute skew exceeds the
threshold; `--json` carries the same warning in `clock_skew`, and `--dot` emits
it as a Graphviz comment. The warning does not change the graph. It tells the
operator that cross-hub ordering is timestamp evidence outside the configured
clock-agreement bound.

### Where this stops

The cross-host event-log pull above now ships, so a hub can *observe* another over a real
connection. Serving admission is enforced independently; a configured library
pull-side authoriser adds its own pre-connect check (`MultiHubServingPolicy`, see
[Boundaries](#boundaries)). Opt-in claim forwarding also ships: a hub configured with
`--namespace-owner` and `--claim-peer HUB_ID=URI` routes a remote-owned claim to that
namespace's owning hub and relays the owner's verdict. A claimant that holds the live lease
and repeats its claim through the peer renews the lease on the owner, as a direct repeat does;
a supervised renewal (`renew_epoch`) still needs a direct connection to the owning hub.
Cross-hub messaging ships as well:
with `--message-peer HUB_ID=URI` agents address seats on a peer as `PROJECT/seat@HUB_ID` (see
[Messages across hubs](#messages-across-hubs)). What remains outside this design is
automatic peer discovery, global consensus, and a merge that could turn observed peer state
into local claim authority.

## State, split by what merges

Coordination state is not one thing; each kind has a different merge story.

- **Durable event log** — append-only and the natural sync unit. Each hub's events
  carry a hub id and a per-hub monotonic sequence, so the union of two logs is a
  grow-only set keyed by `(hub_id, seq)`. Replaying the union in
  `(timestamp, hub_id, seq)` order is deterministic, but that total order is not a
  vector clock and does not establish cross-hub causality. The grow-only union is
  the one piece that is genuinely CRDT-shaped.
- **Presence** — last-writer-wins per agent, keyed by hub id; an agent is present
  on the hub it connected to, and a peer view is advisory.
- **Progress notes and the board plan** — notes are grow-only. The observed board
  verifies optional content-bound, same-task parent references and removes proven
  ancestors. It uses whole-record LWW ordered by `(timestamp, hub_id, seq)` only
  among the remaining unresolved heads, with visible winner provenance. It is
  useful for a convergent operator view but is not authoritative task state;
  unrelated or incompletely linked heads remain unresolved and are not called
  concurrent. Their fallback LWW display selection remains non-causal. A
  clock-ahead older ancestor cannot override its verified causal descendant.
- **Capability cards** — LWW per agent id, mergeable.
- **Claims** — **not mergeable.** A claim is a lease that must be unique per file
  scope; two hubs independently granting the same scope is precisely the collision
  the claim exists to prevent. Claims need ownership or consensus, never a merge.

## Claims without a merge

Because claims are mutual exclusion, the design routes them by **namespace
ownership**, reusing the domain model the federated trust model already defines:

- Operators configure exactly **one authoritative hub** per project namespace
  in a consistent ownership map. Within that profile, claims are granted only
  by the configured owner; observed peer claims cannot become a local grant.
- A peer hub does not grant claims for a namespace it does not own; it can read the
  owning hub's claim state (advisory, eventually consistent) but routes a real
  claim request to the owner.
- Cross-namespace work that needs scopes from two owners is a coordinated, explicit
  hand-off between owners, not a silent merge.
- When the assertion feed detects two hubs claiming a namespace, the configured
  ownership gate **refuses new grants** until the conflict is resolved. It cannot
  detect a misconfigured peer that has never been observed.

The configured owner grants within its uncontested namespaces without a network
round-trip. A persisted contested namespace remains refused through an outage.
The *observed* view of other namespaces is eventually consistent; there is no
global consensus or fencing of independent external processes.

The resolution behind this rule ships in `core/namespace_ownership.py`: a
`NamespaceOwnership` map records the single owning hub per namespace and resolves a
namespace to *local* (grant here), *remote* (a named peer owns it), *ungoverned*, or
*partitioned*, the last two failing closed. A hub configured with such a map enforces
it on the grant path — a claim whose namespace (derived from the agent identity, as the
ACL derives it) the hub does not own is refused with a `claim_denied` naming the owning
hub, so the caller knows where to route it; a hub with no map grants every namespace, as
a single hub does today. The networked half now ships too, opt-in: a hub configured with
`claim_peers` (a route to each owning hub) forwards a remote-owned claim from the
origin half (`core/multihub_claim_forwarding.py`) over a connection through
`core/multihub_claim_transport.py`, the owner grants it on the serving side
(`core/handlers/multihub_claim.py`), and the verdict is relayed to the claimant — a grant
carrying the owner's authentic lease. An unreachable owner falls back to the refusal that
names the owner, fail-closed. Runtime partition detection ships too, opt-in: a hub wired with
an `observed_asserting_hubs` feed resolves a namespace a peer is observed contesting to
*partitioned* and refuses the claim, even on its own local grant path; `asserting_owners`
builds that feed from a follower's observed claims. What is **not** yet built is the hub
auto-discovering peers: the hub populates the feed only from the operator-named standing
follower configured by repeatable `--multihub-watch PEER=URI` flags.

## Messages across hubs

Messages are not state, so they need no merge. They are forwarded directly to the hub
that hosts the recipient. An agent addresses a seat on a peer as `PROJECT/seat@HUB_ID`.
The origin hub forwards a chat, a version-three delivery intent or a roster request over a
per-forward connection (`core/message_forward_transport.py`) to the peer named by
`synapse hub --message-peer HUB_ID=URI`. The receiving hub
(`core/handlers/message_forward.py`) serves it under the same `MultiHubServingPolicy`
that gates claim forwarding and event-log serving. The peer must hold a grant and present
its configured certificate or registration-identity proof, and the target's project namespace must be listed in the
peer's federation peering.

- **Bounded outage recovery.** On a journal-backed hub, chat is written to a persistent outbox
  (`core/message_forward_ledger.py`) before its first attempt and retried with backoff
  until the peer answers or the forward expires (`--message-forward-ttl`, default 24 hours).
  A hub without a journal uses an in-memory ledger. Expiry, storage failure and
  loss of the selected store remain boundaries; this is not unlimited delivery.
- **Retained-answer deduplication.** A retry carries the same `forward_id`, and the receiving
  hub replays its retained record of `(origin_hub, forward_id)`. This does not
  establish exactly-once external effects across every crash or store loss.
- **Bound origin attribution.** A forwarded sender appears as `seat@ORIGIN_HUB`, with the origin
  taken from the authenticated connection. Local seats may not use `@` names. A forwarded
  requester never gains active task control (`interrupt` or `steer`).
- **The sender learns what happened.** A requested receipt reports `pending`,
  `accepted`, `duplicate`, `refused` or `expired`. A settlement reaches an offline
  sender on its next registration.

On a running origin hub, an initial attempt and overlapping retry sweeps share
one exchange for the same durable forward. Other forwards remain independent.
Cancellation releases that exchange's transient ownership; a later retry keeps
the same `forward_id`. Expiry remains final even if an already running peer
exchange answers later.

Terminal sender notifications also share one owner. A successful local send
marks the notification complete; an unavailable sender leaves it pending for
registration, including after an origin restart. This prevents duplicate
healthy projections; it does not turn an interrupted or uncertain send into an
exactly-once guarantee. Transport failures and peer error frames produce fixed
diagnostics for the sender, the receipt and the forward ledger, never raw
exceptions or peer connection details. The cause goes to the origin hub's own
log as a warning on the `synapse.message_forward` logger, written as a quoted
literal so a peer cannot add lines to the log and cut to 400 characters. The
peer URI appears as `scheme://host:port/path`, without its userinfo or query,
and the connect token is masked.
The existing health and metrics backlog counts include pending entries whose
exchange is currently running; transient ownership adds no durable outbox state.

`synapse who --hub HUB_ID` shows a peer's roster as far as the peer lets this hub see it.
Forwarding is one hop between configured peers, with no relay chain, cross-hub broadcast
or discovery. The wire contract is in the
[protocol reference](protocol.md#cross-hub-message-forwarding-wire-version-5).

## Sync transport

Sync rides the existing seams rather than inventing a new protocol surface: a peer
replays another hub's event log from a cursor (the `ingest`/relay seam),
authenticated by the mTLS peer trust bundle, and folds the mergeable state in.
Because an honest append-only log is the CRDT-shaped unit, "sync" is mostly "replay
the peer's log since my cursor, verify its content bindings, and apply the folds";
conflicting identities fail closed instead of merging, and only namespace-ownership
changes need an explicit, operator-confirmed step.

A peer serves its log through the public view (`core/multihub_public_view.py`, version
`public-v3`), and a follower applies the same view to everything it fetches. The view
denies by default, by kind. A kind with a named follower consumer is served with only the
fields its consumers read, the operation records lose their request keys, and
`ledger_task` is served unchanged. Every other kind keeps its sequence, time and kind, and
arrives as the stub `{"_withheld": "public-v3"}`, so the log stays contiguous while
principals, session identifiers and token identifiers stay in the owner's own journal. A
new kind is withheld until it is listed with its consumer.

| Kind | Fields served | View |
|---|---|---|
| `claim`, `task_update`, `checkpoint`, `handoff` | the public claim snapshot (`TaskClaim.as_dict`) | public-v2 |
| `release` | the public claim snapshot and `via` | public-v2 |
| `ledger_progress` | `author`, `kind`, `posted_at`, `task_id`, `text` | public-v2 |
| `entitlement_advert` | `advert`, `advertiser`, `advertiser_key_id`, `hub_id` | public-v2 |
| `multihub_partition` | `contesting_hubs`, `local_hub_id`, `namespace`, `outcome`, `owner_hub_id`, `transition` | public-v2 |
| `multihub_heal` | `local_hub_id`, `namespace`, `observation_refreshed`, `outcome`, `owner_hub_id`, `previous_contesting_hubs` | public-v2 |
| `delivery_receipt_immediate` | `delivered`, `message_seq`, and `dead_lettered` | public-v2; `dead_lettered` from public-v3 |
| `delivery_receipt_deferred`, `delivery_receipt_expired`, `delivery_receipt_requested` | `delivered`, `message_seq` | public-v2 |
| the operation records (`operation_declared` and the seven others a follower reads) | every field except `request_key` | public-v2 |
| `ledger_task` | every field | public-v2 |
| every other kind | none: the stub `{"_withheld": "<view>"}` | public-v2 |

`dead_lettered` is the one field `public-v3` adds, for the dead-letter count of a
mirror's fleet health. It adds one bit to an undelivered receipt: that the message was
directed. The receipt's target, recipients and reason stay in the owner's journal.

Every released view stays available, frozen, by version: `public_event_view(event,
version=...)` for each of `PUBLIC_VIEW_VERSIONS`. Upgrading followers before owners
covers a view that withholds more; it does not cover a view that grows. A follower that
predates `public-v3` applies its own view and reads a `public-v3` owner exactly as it read a
`public-v2` owner, without the new field. A follower that keeps rows durably, and stored a
row under `public-v2`, must compare a row it reads again under `public-v2`, because the
`public-v3` row carries the new field.

To commit a log as a follower sees it, `run_root(path, view=public_event_view)` (exported from
`synapse_channel.federation_api`) projects each event before hashing it and streams the store, so
the root over the public view is built in bounded memory and equals `build_root` over the
projected events. The view must return each event with its own sequence number; a view that
changes one is refused with `ValueError`.

## Local-first guarantee

An uncontested namespace assigned to the local hub can operate without a peer
round-trip. A persisted contested namespace keeps refusing new grants during
an outage until the required healing evidence arrives; offline operation does
not bypass that safeguard. Sync adds an *observed* view of
peer namespaces and a merged history; it never makes a hub depend on a peer to do
its own work within that configured authority. Static ownership maps and
observed assertions are not global consensus, and cannot detect a peer never
successfully observed. Claims do not fence arbitrary external writes.

## Boundaries

The read-side (merge, fold, follower), the cross-host event-log pull (`observe` and
`follow`), the optional library pull authoriser and independent serving gate
(`MultiHubServingPolicy` validates its configured connection proof), the
namespace-ownership resolution with its local grant-path enforcement
(`NamespaceOwnership`), the cross-hub claim forwarding that routes a remote-owned claim to its
owning hub and relays the verdict (`claim_peers` + `forward_claim` +
`handle_multihub_claim_request`), and runtime partition detection that refuses a contested
namespace when fed observed assertions (`observed_asserting_hubs` + `asserting_owners`) are
implemented — and so is the hub feeding those assertions itself from a standing follower of
its own (`core/multihub_watch.py`, opt-in via `--multihub-watch`). The design stays
deliberately conservative.

- **Claims are not a CRDT.** Mutual exclusion is not conflict-free; the design uses
  single-owner-per-namespace, not claim merging, and fails closed on an ownership
  partition. The ownership resolution, the local refusal of an unowned namespace, the
  forwarding of a remote-owned claim to its owner, refusing a contested namespace on
  observed assertions, the hub's own standing follower feeding those assertions
  (`--multihub-watch`), and durable partition/heal transition evidence all ship.
- **The merge assumes honest append-only history, not Byzantine consensus.** Exact
  duplicates are idempotent. A reused `(hub_id, seq)` with different timestamp, kind,
  or payload is durable equivocation evidence: the candidate view and cursor stay
  unpublished and the peer is quarantined. mTLS, pins, and frame signatures authenticate
  the presenter but do not choose a winning history.
- **The observed board is not authoritative.** A valid task parent is a bounded
  causal assertion: it is accepted only when the named complete event is present,
  content-bound, and for the same task. That edge can suppress its proven ancestor;
  it cannot grant a claim. Remaining heads still use deterministic LWW only for
  display. Missing edges do not prove concurrency, and synchronized clocks,
  including NTP, do not establish a parent relation. Local board truth, claim
  authority, and the fail-closed namespace ownership resolver do not consume this
  display choice.
- It does **not** add a new always-on wire surface casually — the pull is a request/snapshot
  message pair on the existing hub server, reusing the event log, `read_since` seam, and
  mTLS peer bundles; it adds no always-on cross-hub service to the local core.
- Local operation remains conditional on uncontested configured authority;
  known partitions deliberately prevent new grants until qualified recovery.
- It does **not** introduce a global consensus cluster. There is no single global
  leader; authority is partitioned by namespace, each hub local-authoritative for
  its own.
- It makes **no multi-host claim-safety guarantee for two default/unconfigured hubs**:
  the cross-host pull is observe-only. Multi-host mutual exclusion requires an explicit,
  consistent namespace-owner map plus the standing watch; the durable transition events
  evidence that posture but do not replace it with consensus.

## Private attachment reads

An event-log peering never grants attachment access. With wire version six, a
source operator can separately grant an exact recipient hub, scope, digest and
expiry through `--attachment-recipient-policy`. The source composes that grant
with the peer serving policy on every metadata and chunk request, including
retries. It reloads the owner-only file on each request; removal or invalidation
stops subsequent reads. Content and references remain under source authority.
See [recipient-granted reads](attachments.md#recipient-granted-cross-hub-reads-wire-version-6).
Python peer consumers use `request_attachment` with a verified source TLS context
and expected source hub id. The TypeScript seat client retains its version-four
local attachment API; it has no peer federation transport.

A Git claim timeout is an **unknown outcome** (exit `3`), not proof of denial. Use `--confirm-only` with the original identity and scope to verify an exact live lease without replaying a mutation. [Claim recovery](git-claims.md#claim-outcomes-and-recovery).
