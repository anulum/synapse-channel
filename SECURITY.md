<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — security policy
-->

# Security Policy

## Supported versions

The latest released `0.x` line receives security fixes. Older lines are not
maintained; upgrade to the latest version.

Python 3.11 or newer is required. Python 3.10 reached end of life on
1 October 2026 and is no longer supported. CI qualifies Python 3.11, 3.12, 3.13, 3.14
and 3.15.

## Reporting a vulnerability

Please report security issues privately — do **not** open a public issue.

- Preferred: open a [GitHub Security Advisory](https://docs.github.com/en/code-security/security-advisories)
  on the repository.
- Or email `protoscience@anulum.li` with `[SECURITY]` in the subject.

You can expect an acknowledgement within 72 hours and, for a confirmed issue, a
remediation plan with a target timeline based on severity.

## Threat model and posture

Protected execution consumes an exact admitted begin durably before any file
effect. A retained interrupted prefix is evidence of uncertainty and grants no
retry. Completion requires exact ordered journal records, bounded immutable
observation readback, declared effects and physical identity continuity. These
checks do not establish current filesystem state, writer termination or namespace
custody; settlement requires those independent checks.

The private writer sequence file binds a credential pair and persists each
counter before use. Its closed version-two record checksums the full credential
binding and counter; a torn write or damaged record refuses without older-value
fallback or automatic reset. This relies on filesystem `fsync` and independent
custody; a checksum cannot authenticate malicious rollback to a valid old record.
Reopening preserves its floor; replacement, damage and exhaustion refuse.
Damage can permanently disable the incarnation. Recovery requires separately
enrolling a new key/incarnation at a fresh counter location while retaining the
damaged state, never repairing or resetting the old credential.
Creating a counter is enrollment for a new key/incarnation,
never recovery permission to reset an existing credential. The Linux x86-64
descriptor filter irreversibly denies ancillary-message, io_uring and `pidfd_getfd` entrypoints
across synchronized threads and descendants. It does not constrain existing
outside descriptor holders or already running kernel polling rings, and is not
a complete syscall allowlist or an installed containment claim.

Recovery snapshots compare current retained paths with exact known execution
states, while immutable recovery packets bind the original admission, begin and
retained frontier. Later journal progress invalidates old packets. Packet reads
perform no live-file checks: an outside descriptor holder can change current
bytes even after the writer group is empty. The supervisor must independently
establish and retain quiescence and filesystem custody before collection and
admission. Candidate preparation and actor-current input checks do not grant
physical recovery authority. The authenticated recovery handler requires an
operator-enrolled verifier and a distinct currently enrolled writer, and preserves
blocked custody on refusal. These library APIs install no recovery listener or
service; see the [known-state recovery contract](docs/coordination-spec.md#known-state-recovery-inputs-and-evidence).

Installation artifact capture traverses exact absolute paths without symlinks,
requires root-owned ancestry and regular files without non-root write access,
and compares complete captured bytes with independently enrolled digests.
Private scope also refuses group/other access. A declared complete path set
is checked against the supplied pins; this does not establish that the operator
has enrolled every interpreter, import, loader, configuration or trust dependency.

Sealed installation contexts repeat actual capture and retain bytes in Linux
memory files. Kernel seals prevent writes, resizing and later seal changes,
including through duplicates. Descriptors close on context exit and carry
close-on-exec; explicit handover still grants byte access. Seals do not provide
confidentiality, prevent descriptor copying, constrain an executed process or
prove quiescence. Privileged installation custody and complete dependency,
principal, namespace and syscall enrollment remain separate requirements.
No installation, account, ownership or credential changes are made by these APIs.

Native cgroup observations retain inode identity, recursive population and
migration-control ancestry. Mount and process observations compare an enrolled
principal, namespace, root descriptors and an exact data-only writable mount set.
These are sampled facts: a valid record does not independently prove source,
descriptor custody, admission exclusion or an installed authority.

`stop_protected_writer_subtree` writes only an independently retained exact
cgroup's kill control and waits boundedly for recursive emptiness. The supervisor
must close admission and retain custody throughout; a timeout or failed read is
uncertainty, never a recovery permit. Private mount restrictions require an
already separate, single-threaded root-stage child with dedicated enrolled data
owners. They change only that child's per-mount attributes and abort on failure.
Host namespace custody, correct privilege drop, syscall policy and outside-writer
exclusion remain separate operator requirements.

Protected filesystem observations can explicitly require Linux `openat2` with
`RESOLVE_BENEATH`, `RESOLVE_NO_SYMLINKS` and `RESOLVE_NO_XDEV`. This compares
kernel-resolved parent and leaf identities against retained descriptors and
requires an actually absent leaf when no object descriptor is supplied. A
missing kernel/ABI or refused path never falls back to portable traversal for
an explicitly restricted request. Default POSIX inspection remains diagnostic.

`execute_kernel_checked_protected_write` composes the retained execution driver
with fresh native kernel capture, an enrolled signed authority-status client
and the bounded immutable evidence store. It copies the root-descriptor mapping,
checks its exact prepared scope and identities, and rechecks the enrolled kernel
policy at each existing driver isolation boundary. A caller-supplied positive
isolation callback cannot replace those captures. The authority read remains a
point-in-time observation, not revocation fencing. The trusted launcher must
independently establish installation integrity, separate principals, closed
descriptors, syscall confinement and exclusion of outside writable holders.
This library API grants no settlement, retry, recovery or deployment authority.

With a `MessageAuthKey`, the trusted writer's `ProtectedWriteCurrentStatus` holds
the authority's symmetric HMAC verification key. That key is inside the trust
boundary: status authentication does not establish non-forgery against that
writer. Fresh request binding and replay checks do not make this an independent
authority attestation.

Passing an `EventSignatureKey` instead explicitly selects the existing Ed25519
event-signature verifier. This profile retains only the authority's public
verification key in the status client; the authority's private key is not an
input to the writer. Public-key responses require the current domain-separated
signature version; the legacy domain-less event profile is refused.
Both profiles retain exact request/status binding,
freshness and response replay checks, with no algorithm fallback. The Ed25519
profile requires the `encryption` extra. Trusted key enrolment, isolated signer
custody and an independently qualified launch remain deployment obligations;
selecting a public key does not establish an installed protected runtime.

The optional protected frontend control channel independently checks the
enrolled native authority/frontend process pair and verifies original client
intent inside the same authority. It does not trust forwarded identities or
authentication flags, and carries neither ordinary unsigned hub frames nor
operator enrolment commands. Native PID checks require the supervisor's
retained process lifetime and root-owned endpoint ancestry/ACLs to exclude
identity reuse. Same-UID component tests qualify channel mechanics only.

The frontend can observe, drop, delay or misdeliver the plaintext it carries;
availability and confidentiality therefore remain inside its trust boundary.
Authority-minted connection/correlation fields prevent the private adapter
from accepting a result for another session. End clients still require signed
request-bound results because metadata cannot constrain a compromised
frontend's external writes. Failure or cancellation after actor admission may
leave a durable mutation; no automatic retry or replacement actor is launched.
The server rejects control policies that cannot carry its authority's full
request/result bounds after worst-case escaping. Once a handler is invoked,
handler/result validation or delivery failure is an unknown outcome on both
direct and relayed transports unless an authority-owned typed refusal proves
the requested mutation never committed. Recovery marks only synchronous
pre-commit checks and rollback-protected response builders; its marker cannot
span async work or storage completion and cannot be asserted by a frontend.
The native client treats malformed or misdirected replies after send as
unknown. A refusal requires the exact bound `refused` message, rather than
merely a result-validation error.
See the [control contract](docs/coordination-spec.md#protected-frontend-control-channel)
for fixed policy ceilings, direct operator credentials and supervisor obligations.

The source-checkout qualification tools exercise a finite, reviewed disposable
guest and preserve exact source, dependency, role and output bindings.
Instrumented attempts additionally change the recorded resource and shutdown
profile. Neither a successful attempt nor ordinary analysis of its sealed
recordings authorises deployment, recovery or a retry. Portable CI observations
carry their actual platform and source hashes and confer no native isolation
qualification. See the [qualification evidence contract](docs/coordination-spec.md#finite-runtime-qualification-evidence).

`ProtectedPathDescriptors.read_bytes()` captures only the expected regular
file's bounded bytes using positional reads, then revalidates the retained
topology and content. Substituting the external root pathname cannot redirect
the captured data. Changed attachments, ownership, mode, link count, content or
metadata during a read refuse publication. These checks do not establish read
authorization, an atomic multi-file snapshot or physical exclusion of bypass
writers. Account isolation, authority ordering and service-specific checks
remain required. See the [retained filesystem contract](docs/coordination-spec.md#retained-filesystem-observations).

Durable dashboard feeds return a fixed HTTP 503 for unexpected storage,
builder or JSON-encoding failures. Internal paths, database messages and parser
tracebacks remain in dashboard server logs, including when the events,
receipts and operator-actions feeds are carried in live NDJSON frames.
Only explicitly typed authored causality refusals expose their 400/404 detail;
matching exception text cannot select those statuses. Protect log access and
repair the selected store before retrying; a failure does not become a cached
empty result or fabricated evidence.

Shared-plan journal failures return a private, authored rollback message to the
requesting connection. SQLite, filesystem and serialization exception details
stay in server logs; the failed task/progress candidate is neither published
nor committed. Protect operator log access because those logs retain diagnostic
tracebacks. See [the wire contract](docs/protocol.md) for retry semantics.

Cancelling a serialized state mutation does not roll back an in-flight journal
write. The actor retains its ordering lock while draining the actual worker
outcome, including repeated caller cancellation and normal event-loop shutdown.
A successful append publishes its candidate before cancellation propagates;
an append failure publishes nothing. Synchronous rollback uses the captured
claim fields and checkpoint, so an expired lease cannot pass an uncommitted
resume token to its successor. Abrupt process death still requires journal
replay; these rules do not fence external process effects.

Protected-session issue and revoke use that same actor and journal, with
`durable=True`. Retained events contain scope, expiry, key identity and a
domain-separated SHA-256 key fingerprint; they contain no key bytes. Protect
the journal because it exposes principal and transaction metadata. Projection
requires the matching operator-held key and refuses revoked or expired records,
changed key bytes, a wrong principal or an invalid clock. Historical session
IDs, key IDs and fingerprints remain unavailable for reuse after revocation.
One writer principal cannot acquire a second incarnation before explicit
revocation, including when its earlier session has expired.

`ProtectedEnrollmentControl` is an internal authority API. Its caller must
already authenticate the operator and isolate credential custody. It neither
installs a control listener nor proves separate operating-system accounts or
key isolation. Request handlers must recheck the current enrollment under the
same mutation ordering. Signed `begin` and `settle` bodies must match its
server-side writer incarnation. Replay without protected-write configuration,
filtered replay and unsupported protected history remain refused. See the
[durable enrollment contract](docs/coordination-spec.md#durable-protected-session-enrollment).

`assemble_protected_write_authority` shares that control's current enrolment
registry with every protected request handler. `serve_protected_write_authority`
accepts two distinct root-bound Unix sockets under root-owned, non-writable
ancestry. The trusted supervisor binds them without calling `listen`; the
separate authority process becomes the actual listen caller. Linux
`SO_PEERCRED` must identify that authority. A listener already started by a
foreign principal is refused. The default role policy excludes root and UID
1000 and requires separate authority, operator and enrolled request roles.
The peer-authenticated operator and request endpoints are Linux-only. Their
constructors and serving contexts require the actual Linux `SO_PEERCRED`
backend before publishing an accept callback or creating a request task. A
direct operator handler on an unsupported host closes its supplied connection
and raises `OSError` before reading a command; it emits no receipt or mutation.
Portable signed-frame, journal and TCP protocol checks do not confer native
peer-credential support on macOS or Windows.
The context closes and drains its owned commands, including interrupted
startup and request shutdown. These APIs create no account, socket path or
writer; installation identity, credential custody, descriptor and namespace
isolation, and supervised writer recovery remain deployment prerequisites.

`read_at_protected_write_boundary` returns detached immutable bytes only after
two actor-ordered idle checks and a complete bounded journal interval with no
protected mutation. Outstanding custody, incomplete recovery lineage, a
replaced authority or a missed deadline refuses the read. The trusted collector
must still authorise its caller, read through retained descriptors and verify
the complete domain, content and settlement. This coherence check grants no
read or write authority and establishes no operating-system exclusion of
bypass writers.

Causal-parent validation echoes only `TaskCausalParentInputError` messages
chosen at deliberate refusal sites. Other parser exceptions return a fixed
private error and stay in server logs. Both task write verbs refuse before
board, journal or idempotency mutation. The CLI similarly distinguishes
authored refusals from unexpected faults, without logging tracebacks to the
same stderr used for caller output. These changes preserve the task/wire
shape, causal-parent bounds and existing authority checks.

Scoped attachments are disabled unless `--attachment-root` is set with bound
identity, durable per-message authentication, ACL and role grants. The private
root stores plaintext bytes; the operator must provide disk encryption when
needed. Every digest lookup follows authorisation, content is verified before
read. The Hub's HTTP surfaces and federated event log never serve attachment
bytes. The separate wire-v6 peer read API requires a verified requesting hub, a
namespace grant and an exact source-owner recipient/scope/digest/expiry grant,
reloaded before each metadata or chunk read. Its uniform refusals precede storage
lookup; revocation affects the next request, including on an existing socket. See [the attachment security contract](docs/attachments.md).

SYNAPSE CHANNEL is a **local-first** coordination bus. Its default and intended
deployment is a single operator on one machine, with the hub bound to loopback
and no authentication — appropriate for that single-owner setting.

### Open loopback default

A hub started with no connect token and no identity binding on a loopback
address is open by design. Any process running on the same machine, under any
local user, can connect and register under any seat name that is not currently
held, and can then read and write coordination state as that seat. This fits one
owner working on one machine, where every local process is already trusted. It
does not fit a shared host, several operators, or an untrusted local process. The
hub prints a one-line notice when it starts in this posture. When more than one
person or trust domain can reach the machine, use a guarded profile from the
table below: a connect token, `--team-secure` identity binding, or `--secure`.
A locally generated credential is planned to become the default at the 1.0
boundary, with an explicit opt-out.

### Provisioned identity off loopback and for multi-seat hubs

A connect token says a client may join, not which seat it is. So a hub that binds
off loopback, or that declares a multi-seat profile on loopback
(`--expect-multi-seat`, `--bridge-exposed`, `--private-directed-messages`,
`--require-role-claim`, `--role-grants` or `--identity-trust`), refuses to start
unless registrations are bound to enrolled keys: `--identity-trust FILE` with
`--require-identity-binding` (`--team-secure` and `--secure` turn both on). Enrol
each seat with `synapse identity machine-key --sender NAME --trust FILE` or
`synapse identity keygen --trust FILE`, using the exact key and sender names its
client uses. The Python client's identity setup can use the machine key when
its cryptography dependency is present; other clients require their documented
signer configuration. `--insecure-unbound-identity` downgrades the refusal to a warning;
`--paranoid` and `--secure` refuse that flag. The refusal happens before any
durable store is opened. A peer hub granted by `--multihub-serving-policy` proves
its own id with the pinned mutual-TLS client certificate that grant is bound to,
so federation keeps working on an identity-bound hub. Any other socket using that
id still needs an enrolled signature.

Governed identity-pin reclaim, enrolment, rotation and revocation expose fixed
storage-refusal text to callers and audit readers. Filesystem paths, system
error details and tracebacks remain in server logs. A persistence failure keeps
the existing authority and live holder intact; the durable `approved` and
`not_applied` records do not imply an applied key change. Dashboard event and
receipt feeds preserve this distinction without publishing storage diagnostics.

### Forged event rows

A `--db` hub authenticates every event row it writes with an HMAC key kept outside
the database (`DB.rowmac.key`, owner-only, or `--row-mac-key-file`). At start it
checks every row written since the key was created. A row appended or edited by
anyone without the key is quarantined: replay skips it, and the hub refuses
mutations until an operator resolves it. This complements the anti-rollback
checkpoint, which detects cut or rewritten history but not appended rows. The key
file is the trust boundary; keep it on the same owner-only footing as the
checkpoint store, or on separate custody.

### Chat is never authority

A chat body is data, and so is any field a chat frame adds. Approvals, verdicts,
evidence and corrections come only from `ledger_progress` notes of their declared
kind, attributed to the sender the hub bound to the connection and admitted
through their gates. A chat whose text is a canonical approval or verdict body,
or whose frame claims a note `kind`, `text` or `author`, records none of them and
yields no receipt; the [wire protocol](docs/protocol.md) states the rule. The
hub journals a chat frame's other fields as they arrived, so a report that names
a chat's author, such as the task postmortem, reads its bound `sender` and never
a `from`, `author` or `owner` the frame supplied. This
covers what SYNAPSE records. It does not cover what a person or an agent does
after reading a message: content from outside the group stays untrusted input for
whoever acts on it.

### Programs that answer for a prefix

`synapse hub` forwards `service.call` to a program only for a prefix that the
operator grants in the owner-only file of `--service-grants`; Python code that
builds its own hub can grant one as well. The grant binds the prefix
to one name and one public key, so a seat that takes the name without the key
cannot answer, and a second program cannot take a prefix that is in use. A grant
can be withdrawn while the hub runs, from the next service frame on, and a file
that cannot be read or is not valid withdraws all of them. The hub does not judge
the requests: who may ask for
what is the decision of the program, which gets the caller's proven name and key
with each request.

### Authors do not approve their own work

The approval gate passes a SHA-256 subject only when at least one accepted, fresh
verdict comes from a seat that no counted verdict on this object names as its
author, and only when the approving seat is none of these authors. An author can still
refuse the object. Up to and including 0.99.81 the gate did not look who gave the
verdict, so one seat could record a verdict on its own object and approve it. 0.99.82
asked for a second seat for the verdict and still took the approval from the author.
`synapse verdict status` lists the approvals of both kinds under `granted_then_stale`.

The gate compares the names the hub bound to the connections and the author that a
verdict names. It is as strong as that binding: pair it with `--token` and
`--require-message-auth` on an exposed hub. It does not detect one person behind
two seats, nor a reviewer who names a wrong author; the journal keeps who said so.
`--verdict-gate off` switches it off, and each approval is then journalled as a
bypass.

### No physical-effect operations

An operation record declares one of five software effects: `file`,
`git_publication`, `deployment`, `migration` or `component_state`. Each has a
verifier that reads its own system of record. A declaration naming any other
effect is refused, so an operation that acts on physical equipment cannot be
declared, verified or sealed through SYNAPSE today. That stays so until an
equipment effect is designed with a verifier that reads the equipment's own
record.

The remaining trust is the application. SYNAPSE cannot tell from the record that
work declared as one of the five software effects moves physical equipment, so an
application that drives equipment must refuse such a declaration with its own
clamps.

### Approval load: a rate limit on approval requests, and audit flags

An operator may declare an approval-load policy with `--approval-load-policy`, an
owner-only file read fail-closed, which requires `--db`. With no policy declared
the posture is unchanged.

**What the policy changes:**

- **Who can be asked how often.** An approval request that names its addressee
  (`approver=` or `approver_role=`) is counted against the per-approver and
  per-role rates the policy declares. A request addressed to a person also counts
  against every role the role grants let that person claim. A request over a
  rate, an unaddressed request from a project that has a rule, and a request
  with a malformed token are refused before the note is appended, and each
  refusal is journalled as `verdict_record_refused`.
- **What is never refused.** Decisions (`approved` and `rejected`), and requests
  already admitted.
- **The durable log.** It gains two kinds: `approval_load_policy`, once per hub
  lifetime, and `approval_load_admitted`. Each `approval_load_admitted` row is
  written in the same transaction as its request note, on the keyed and the
  unkeyed paths. So a restart, which recounts the rate window from those rows,
  never finds a request without its row, nor a row without its request.

**What the policy is not:**

- **Not an authentication control.** It counts the identity the hub bound to the
  connection, and is only as strong as that binding: pair it with `--token` and
  `--require-message-auth` on an exposed hub.
- **Not a presence check.** A person approval still proves a key and a role, not
  a present human.
- **The flags decide nothing.** `approval_fast_decision` and
  `approval_batch_oversized` are read-side attention items that select approvals
  for an auditor; they never refuse and never change a verdict or a level.
- **The hub never receives evidence summary text.** A request carries only its
  digest (`summary=`), and the application keeps the bytes.

**What stays a residual:**

- **A large backward clock step.** The recount after a restart finds the window by
  a binary search over sequence numbers that assumes the clock moved forward,
  with a 300 s slack. A backward step larger than the slack can leave admissions
  before it uncounted, which can only admit more requests than declared, never
  refuse one wrongly.
- **A duplicate in flight.** A duplicate of a keyed request that is still in
  flight, arriving while the window is full, is refused. Its retry gets the
  cached reply.

### The forward event feed

The [forward event feed](docs/protocol.md#the-forward-event-feed) adds one
permission, `feed-read`, and lets the consumers' acknowledgements hold the
durable log's compaction:

- **What it exposes.** Findings, and undirected, untagged chat that begins with
  one of the hub's markers. It never serves directed or channel chat. Under
  `--require-acl` a consumer needs `feed-read` on every kind it reads, for its
  own connection or one of its roles.
- **On the open loopback default**, with no ACL policy, `feed-read` is not
  checked, so any local process that connects under a seat name can read the
  feed as that seat, as it can read other coordination state. Use a guarded
  profile when that is not acceptable.
- **An ack is the consumer's own bookkeeping**, journalled as a `feed_ack` row
  and never a delivery receipt. A hub that recovered around corrupt rows, and
  refuses other mutations, still keeps acks, so a consumer can move past a
  corrupt prefix.
- **Acks hold compaction.** `synapse compact` does not remove rows above the
  lowest ack of a registered consumer of the current journal instance, so a
  stopped consumer holds the journal's growth until the operator releases it
  by name with `--release-feed-consumer`, which holds until that consumer acks
  again, or passes every ack with `--past-feed-acks`. A run that removes rows
  or passes a consumer is journalled as a `compaction_floor` event.

### Deployment profiles

Security here is proportionate to exposure, not one-size-fits-all. Pick the
profile that matches where the hub is reachable from, and apply its controls; a
control is *required* where the table says so, and the hub refuses to start when
a required exposure guard is missing (override only with `--insecure-off-loopback`).
Transport encryption is one of those guards off loopback: a token presented off
loopback over plaintext `ws://` is **refused**, not merely warned about (the token
and every frame would be readable on the network path). Terminate TLS natively
(`--tls-certfile`/`--tls-keyfile`) or front the hub with a `wss://` proxy to
satisfy it; `--insecure-off-loopback` downgrades the refusal to a warning for a
trusted private network, and `--paranoid` makes native WSS mandatory with no
override.

| Control | local-dev | single-user workstation | team LAN | internet-exposed (behind reverse proxy) |
|---|---|---|---|---|
| Bind | loopback | loopback | private interface | loopback behind the proxy |
| Connect token (`--token-file`) | optional | recommended | **required** | **required** |
| Transport encryption (TLS / WSS) | — | — | **required** off-loopback (proxy or `--tls-certfile`; override `--insecure-off-loopback`) | **required** (proxy or `--tls-certfile`) |
| ACL policy (`--require-acl`) | — | optional | recommended | **required** |
| Per-message auth (`--require-message-auth`) | — | optional | recommended | **required** |
| Metrics token (`--metrics-token` or `--metrics-token-set`) | — | required if `--metrics` | **required** if `--metrics` | **required** if `--metrics` |
| Metrics query token | loopback debug only | loopback debug only | disabled | disabled |
| Durable log (`--db`) | optional | recommended | recommended | recommended |
| At-rest store encryption (`--db-key-file`) | — | — | **required** with `--db` off-loopback (override `--insecure-plaintext-at-rest`) | **required** with `--db` |
| Provisioned identity (`--identity-trust` + `--require-identity-binding`) | — | **required** when declared multi-seat | **required** off-loopback (override `--insecure-unbound-identity`) | **required** |
| Identity binding + role claims + private directed | — | **`--team-secure`** | **`--team-secure`** | **`--team-secure`** + `--paranoid` |
| One-flag preset | — | `--team-secure` | `--paranoid` | `--secure` (composes both) |

[`synapse hub --secure`](docs/secure-mode.md) is the strict multi-seat
production umbrella: it composes `--team-secure` and `--paranoid`, adds bounded
per-agent, per-host, and per-host-connection flood limits, fails closed listing
all missing material at once, and prints one consolidated report.
[`synapse hub --team-secure`](docs/team-secure.md) is the multi-seat trust
preset (token, identity trust bundle, role grants, private directed messages).
`synapse hub --paranoid` composes the team-LAN / internet-exposed column into a
single switch (token, durable log, per-message auth, ACL, native WSS; query
tokens and the off-loopback override disabled) and fails closed when any of them
is absent. Combine both when a multi-seat hub is also network-exposed.

The base runtime requires Python 3.11 or newer and `websockets`.
Several security-relevant features need an optional extra installed:

| Capability | Extra |
|---|---|
| At-rest encryption, signed release receipts, Ed25519 per-message auth, TLS certificate pinning | `encryption` |
| WASM capability sandbox | `wasm` |
| OpenTelemetry span export | `otel` |
| MCP bridge and registration | `mcp` |
| All of the above | `all` |

Native WSS itself uses the standard-library `ssl` module and needs no extra; the
`encryption` extra adds the cryptographic identity and pinning helpers on top.

### Group-writable paths of your private group

Ubuntu and Debian give each user a private group named after the user, whose
only member is that user, and the default umask 0002: a directory such a user
creates is 0775 and a file 0664. The checks of your own existing directories
and non-secret files accept that case and no other
(`synapse_channel.core.owner_private_group`): adapter parents and OpenCode
adapter files, the setup command's managed directories, an MCP server's cwd,
the pi extension file, and the operator grants file read without
`owner_only`. A group-writable path passes only when all of these hold:

- it is not writable by others;
- it belongs to the user the check runs for (the effective user for an MCP
  cwd, the setup directories and the grants file);
- a regular file carries no set-id bit;
- its group is the owner's primary group, named as the owner, with no member
  other than the owner, and no other account has that group as its primary
  group;
- no POSIX or NFSv4 ACL is attached. An ACL mask reuses the group bits, so a
  0775 directory with an ACL could grant another user write.

Anything the user database or the ACL check cannot prove is refused, and the
refusal names the reason. The account check enumerates the user database
(`pwd.getpwall`): a directory service that does not enumerate cannot be proven,
and its shared groups normally fail the name check. A platform without
extended attributes (`os.getxattr`) refuses group write. On such hosts, use
umask 0022 or `chmod g-w`.

Paths Synapse creates for itself stay owner-only: new directories are created
0700 and private files 0600, the adapter custody directory and its journal,
lock and replacement files, hub token files, owner-only grants files, and every
protected-write object and root.

On Windows these modes restrict nobody. A new file for a key or a token is made
there with a protected access list of its own, which admits only the account that
runs the command and the system account. On every platform the file is closed
before its first byte is written, and a file system that cannot restrict it to
one account, such as FAT, gets no secret: the ceremony for a root key tries every
medium of a share before it makes the key. The files of `synapse export` and its plain
SQLite copy get the same access list on Windows, and so do the hub's store with its
`-wal` and `-shm` files, its checkpoints, its backups, the relay log, the saved state
of the A2A bridge, seat registrations, work-state packets, the replay store of signed
messages, the progress record beside a journal, archive reports, fleet scorecards, and
the receipts of releases and of A2A requests, the usage counter of envelope keys and
the ledger of a delivery bridge. From the store on, these files are closed where the
file system can do it: on FAT they stay open, and the log names the folder. Where the
file system keeps permissions and a new file still does not close, for example because
another account gave it a second name, the command ends and writes nothing.
On every platform a new one is closed before its first byte, so nobody can open it
early and go on reading. That holds for the `-wal` and `-shm` files on Windows as well,
where Synapse makes them for SQLite, also when a store is refused for its key or its
format. Two moments remain there, in which a file has the access list of its folder: if
another process removes a side file while a store is being opened, SQLite makes a new
one, which Synapse closes right after; and the `-journal` file beside the checkpoints
and the ledger of a delivery bridge is always the work of SQLite. It holds hashes, keys
of operations and results, no message. Keep the store in a folder that only your account
may read.

### Runtime evidence map

The following controls are shipped, but most are opt-in and none turns the
default local hub into a managed multi-tenant service. The source and focused
tests named here are the repository evidence for that boundary.

| Capability | Shipped activation or runtime | Focused evidence | Remaining boundary |
|---|---|---|---|
| Multi-seat trust | `hub --team-secure --identity-trust FILE --role-grants FILE` forces identity binding, role-claim grants, and private directed routing. | `tests/test_team_secure_mode_runtime.py`, `tests/test_hub_identity_binding.py`, `tests/test_hub_role_claim.py` | It does not require TLS, ACL, HMAC, or a durable log; compose `--paranoid` for an exposed hub. |
| Strict exposed-hub profile | `hub --paranoid` requires a token, `--db`, HMAC per-message authentication, ACL enforcement, native WSS, and metrics bearer auth when metrics are enabled. | `tests/test_paranoid_policy.py`, `tests/test_paranoid_mode_runtime.py` | It does not automatically enable identity binding, at-rest encryption, private/E2E channels, or mutual-TLS client verification. |
| Secure production umbrella | `hub --secure` composes `--team-secure` and `--paranoid`, forces both profiles' gates, and bounds per-agent (100/s), per-host (500/s), and per-host-connection (10) flood limits. Missing material fails closed in one aggregate error; a stricter positive limit is kept and a limit above a ceiling is refused. | `tests/test_secure_preset.py`, `tests/test_secure_preset_runtime.py` | It generates no credentials, rotates no keys, verifies no client certificates, and composes only the controls the subordinate profiles already own. |
| Flood auto-enable | Without `--secure`, hub startup fills disabled flood limits when exposure posture is true: off-loopback bind, connect token configured, multi-seat intent, or bridge exposed. `--bridge-exposed` (default off) declares an A2A/MCP bridge is knowingly reachable alongside the hub; `--expect-multi-seat` (default off) declares multi-seat intent (also inferred from team-secure/secure, role/identity requires, private-directed messages, identity-trust, and role-grants). Operator-positive limits are preserved; loopback single-seat without those signals stays unbounded. | `tests/test_rate_policy.py`, `tests/test_hub_auto_rate_policy_wire.py`, `tests/test_cli_processes_security_args.py` | Does not detect runtime seat count or auto-discover a2a-serve/mcp processes; operators must set `--bridge-exposed` / multi-seat intent when those postures apply. Does not replace `--secure`. |
| Identity and ACL | With the `encryption` extra, default clients sign registration with a machine key and the hub persists trust-on-first-use name pins. Operator bundles use `--identity-trust --require-identity-binding`; ACLs use `--acl-policy --require-acl`. | `tests/test_hub_identity_tofu.py`, `tests/test_hub_identity_binding.py`, `tests/test_hub_acl_enforcement.py` | Core-only clients without `cryptography` remain unsigned; read-surface ACLs and full multi-tenant IAM remain out of scope. |
| Per-message and signed-event authentication | `--message-auth-key --require-message-auth` enforces HMAC on selected mutating frames; `--message-auth-key-set` reads the keys from an owner-only set of secret files that rotates without a restart, refuses a key past its `not_after` and never re-admits a replay across a reload. Embedded hubs may supply an `EventSignatureTrustBundle` as the Ed25519 alternative. | `tests/test_hub_per_message_auth.py`, `tests/test_message_auth.py`, `tests/test_message_auth_key_set.py`, `tests/test_message_auth_key_set_cli.py`, `tests/test_agent_identity_signing.py` | The packaged hub CLI does not load an Ed25519 event-trust bundle; neither profile encrypts payloads. |
| TLS and trusted peers | `--tls-certfile --tls-keyfile` enables native WSS. The library ships mutual-TLS server contexts and certificate-pin peer bundles used by guarded multi-hub paths. | `tests/test_hub_tls.py`, `tests/test_multihub_federation.py`, `tests/test_multihub_serving.py` | The packaged hub CLI does not expose a client-CA option, so native WSS alone is server TLS, not mutual TLS. |
| Federation | `--federation-store`, `--federation-observe-only`, and `--federation-offer` compose with `federation import/list/revoke/rotate/offer/fetch` and deny-by-default frame/peer gates. | `tests/test_hub_federation_frame_path.py`, `tests/test_federation_lifecycle.py`, `tests/test_federation_rotation.py` | Trust remains an explicit out-of-band operator decision; there is no automatic trust distribution or external federation certification. |
| Data protection | `--db-key-file` enables SQLCipher for the live event store (**required off loopback**: a plaintext `--db` bound off loopback is refused unless `--insecure-plaintext-at-rest` is set); the encryption profile covers whole-file envelopes (the key lifecycle — generation, derivation, wrapping, rewrap and file checks — is owned by `core/at_rest_keys.py`, the byte-format contract by `core/at_rest_format.py`, and artefact encryption under the profile guards by `core/at_rest.py`, with no change in algorithm, parameter, format or refusal, pinned by the format tests); `send/listen --encrypt-key-file` protects selected chat bodies; private channels restrict audience. | `tests/test_hub_sqlcipher_e2e.py`, `tests/test_at_rest.py`, `tests/test_at_rest_format_and_keys.py`, `tests/test_at_rest_guard.py`, `tests/test_e2ee_channels_runtime.py`, `tests/test_private_channel_runtime.py` | Body/profile encryption and loopback stores remain opt-in. They do not protect hub RAM, compromised endpoints, or routing metadata. |
| Offline root key | `synapse identity role-key` and `synapse identity root` make role keys, a root key that exists only as three shares, the certificates of the roles and a signed list of revoked keys ([root key ceremony](docs/root-key-ceremony.md)). A live ceremony refuses a machine with a network route or swap. `role-sign` signs one document with a role key that only its account can read. | `tests/test_root_ceremony.py`, `tests/test_role_documents.py` | `role-verify` checks the signature and not the certificate of the signer. The hub does not read these certificates, and nothing delivers the list of revoked keys. A role key is a file that every program of the same account can read. Two holders of a share can restore the root key together. |
| Trust evidence | `synapse trust-graph` projects the durable event log into provenance-linked evidence edges. | `tests/test_cli_trust_graph.py`, `tests/test_trust_graph.py` | It does not rank agents, authorise execution, or implement the planned owner-annotation workflow. |

When that boundary is crossed, the proportionate controls are:

- **Connect authentication.** `synapse hub --token SECRET` requires a shared
  secret on the first message of each connection, compared in constant time. The
  hub refuses a non-loopback bind unless a token is configured, or unless the
  operator explicitly passes `--insecure-off-loopback` to accept an exposed
  unauthenticated hub. Prefer `--token-file PATH` or the `SYNAPSE_TOKEN`
  environment variable over `--token`, which is visible in the process list.
  Owner-file readers open every path component with `O_NOFOLLOW`; configure the
  real path rather than a symlinked ancestor directory.
- **Per-connection identity signatures.** `--require-signed-frames` makes
  every frame after registration carry an Ed25519 signature by
  the identity key that proved the connection, bound to this hub, to the
  connection's session nonce and to a growing sequence. A frame copied to
  another connection or hub, or sent again, is refused. A connection whose key
  is revoked, rotated away, expires or loses its pin is closed: at once after
  an online enrolment change, within about five seconds of expiry, and at its
  next frame in any case. A connection that registers without a verified
  identity signature is refused.
  The signatures protect the integrity and origin of mutations; they do not
  hide or protect reads, so TLS stays required off-host. The Python client
  (every `synapse` command, the MCP server and the waiter) signs whenever the
  hub's welcome asks, and the JavaScript client signs when given a
  `frameSigner`; the Go client, the VS Code extension and the cockpit do not
  sign yet and are refused by such a hub (see
  `docs/per-message-authentication.md`).
- **Identity proof at registration.** Without operator identity binding, the
  hub pins each name to the first key that proves it, and a name that never
  proves a key stays first-come. `--require-identity-proof` refuses such a
  registration (close code 4013, `identity_proof_required`), so every
  connection is bound to a key; with `--require-signed-frames` an unproven
  registration is refused in any case. First use still trusts whoever proves
  a name first, so `--require-identity-binding` with an operator trust bundle
  remains the posture for a hub whose names must be assigned in advance.
- **Rotating connect tokens.** `synapse hub --token-set PATH` reads an
  owner-only JSON file of identified tokens instead of one secret. Each entry
  holds an `id`, the SHA-256 digest of its secret (never the secret), optional
  `agents` it admits, and an optional `not_before`/`not_after` window in UTC
  (`YYYY-MM-DDTHH:MM:SSZ`). Several entries can be valid together, so a token is
  rotated by adding the new entry, moving clients to it, then removing the old
  one. The hub re-reads the file when it changes, without a restart; replace
  the file atomically (write a new file, then rename it over the old one). A
  file that fails validation, turns into a symbolic link, becomes readable by
  others or disappears is not applied: the hub keeps the last set it accepted,
  and the old tokens keep working until a valid file appears. On Windows the
  check sees a permission change only together with a new file or new
  content, so replace the file to apply or refuse one there. Expiry and
  retirement refuse new connections. **By default, retiring a token does not
  end the sessions it already admitted:** they stay connected until the
  client leaves, and a journal only records that they outlived the token.
  After a suspected compromise, retiring is therefore not enough on its own;
  run the hub with `--token-expiry-closes-sessions`, or restart it after the
  retire. With that flag the hub closes a session with code `4401` when its
  token reaches `not_after` (reason "connect token expired") and when a set
  is applied that no longer admits it, because the token was removed, its
  secret changed, its agent list no longer names the session or its
  `not_before` moved into the future (reason "connect token retired"). Every
  token-set hub checks the file every second, off its serving loop: the file
  is read and the audit rows and state file are written in worker threads,
  and a connection is judged against the set in force without reading the
  file. A change therefore takes effect within about one second, without
  waiting for a new connection, and no connection waits for the check. `synapse
  token-set status PATH` shows, for each running hub that follows the set,
  whether the file on disk is in force, whether the hub kept its last
  accepted set (with a reason code: `missing`, `unsafe` or `invalid`), or
  whether it has not yet seen the latest change (`pending`). Each hub
  publishes that state in an owner-only file beside the set, holds a lock on
  it while it serves and removes it at a clean stop; a hub whose lock is free
  or missing is gone and is reported `unknown`, never as applied. A killed
  hub leaves its files behind; `synapse token-set status PATH --prune` first
  removes those of every hub whose lock is free, and never a running hub's.
  `--require-token-expiry` makes the hub admit no connection with a token
  that has no `not_after`, and `--max-token-days DAYS` admits none with a
  token that stays valid for more than `DAYS` days from the moment of the
  connection (so a far-future `not_after` is refused too). Because that bound
  is on the validity left, such a refusal is not permanent: a longer token
  becomes admissible once it is within `DAYS` days of its end, so a token
  that must never be used should be retired, not left to the policy. Both
  act on the token, not on the file: a set that holds a refused token is
  still applied, so a retire in the same file always takes effect, and the
  refused token answers with the reason code `policy`. The hub names such
  tokens at startup, and `synapse token-set status` shows how many each hub
  refuses. Each hub publishes its policy; `synapse token-set new` then
  defaults to the smallest `--max-token-days` of a running hub (otherwise 90
  days) and warns when a running hub will refuse the token it adds. Both
  flags are the operator's choice on any bind and are off by default.
  Off loopback the hub also
  refuses to start without provisioned identity binding
  (`--identity-trust` with `--require-identity-binding`) unless
  `--insecure-unbound-identity` is given; see the deployment matrix above.
  `--token-set` cannot be combined with `--token`, `--token-file` or
  `SYNAPSE_TOKEN`. The digest is computed over the prefix
  `synapse-channel:connect-token:v1` and a NUL byte followed by the secret;
  generate secrets with at least 256 bits of randomness, because the digest of
  a short or guessable secret can be found offline from a copied file.
  `synapse token-set new PATH --id ID --secret-out FILE` generates such a
  secret, stores its digest and writes the secret to a new owner-only file.
  It prints the secret on stdout only with `--print-secret` in place of
  `--secret-out`, because terminal logs, shell recordings and CI output keep
  what a command prints; with neither it refuses and writes nothing. It
  ends the token's validity after 90 days unless `--days`, `--not-after` or
  `--no-expiry` says otherwise, and refuses a `--secret-file` secret
  estimated below 128 bits. `synapse token-set retire
  PATH --id ID` removes a token and `synapse token-set list PATH` shows
  identifiers, agents and validity without secrets or digests. Each change
  holds a lock, builds the whole new set, validates it with the hub's own
  parser and renames it into place only then; a change whose result would
  not validate writes nothing. This matters for a retire: a hand-edited file
  that fails validation leaves the retired token in force. On Windows a
  change to the file's access list alone changes none of the file status the
  hub compares, so it takes effect with the next change to the content.
  A token-set hub with a journal records which token identifier admitted each
  connection (admitted means the token was accepted; a later gate, such as
  identity binding, can still refuse the connection), each set it applied
  and each file it rejected with the reason. It also records refusals,
  aggregated per reason and token identifier: the first refusal of a minute
  is written at once and the rest of that minute as one row with a count.
  These rows hold no secret and no digest, and they cut a client-supplied
  agent name to 128 characters. An admission the journal cannot record is
  refused; a refusal it cannot record is logged and still refused.
- **Bounded resources.** A `--max-clients` connection cap, a `--max-msg-kb` frame
  size cap, per-agent rate limiting, bounded chat history, a bounded progress
  ledger, a bounded relay log, and bounded JSON decode depth limit their named
  admission, history and parsing surfaces when configured. They do not guarantee
  immunity to resource exhaustion.
- **Lease and epoch guards.** Claims expire. Hub-mediated lease mutations check
  a supplied epoch; `--require-fencing-epoch` also refuses a missing one. These
  checks do not fence direct external process effects. Selected journal-backed
  operation families retain keyed outcomes for unchanged retries; other paths
  use a finite in-memory idempotency cache. Neither is a universal identity or
  replay-protection system. See the exact [coordination contract](docs/coordination-spec.md).
- **Advisory file scopes.** Claims carry declared scope metadata and do not
  grant filesystem access. Legacy paths use literal file/directory-prefix
  overlap, without wildcard expansion. Absolute or traversal-like declarations
  are conservatively widened to the worktree scope for conflict checks;
  a claim on `../../etc/passwd` does not open that file. Canonical and semantic
  scopes have separate identity/comparison contracts; their client-side path
  resolution is distinct from hub admission. See [Git claims](docs/git-claims.md).
- **Metrics endpoint.** The optional `synapse hub --metrics` endpoint is off by
  default. Without `--metrics-token`, enabled metrics and health probes carry
  operational metadata unauthenticated, so keep them on a loopback bind. When
  metrics are enabled on a non-loopback host, the hub refuses to start without a
  metrics token unless `--insecure-off-loopback` is set. The recommended token
  presentation is `Authorization: Bearer <token>`. The `?token=<token>` query
  form is accepted only when the operator opts in with the deprecated
  `--metrics-query-token-ok` compatibility flag. It warns at parse time and is
  scheduled for removal in 0.101.0; migrate probes to the bearer header now.
  `--metrics-token-set PATH` guards the endpoint with a token set in the
  `--token-set` format instead of one fixed token, so the metrics bearer
  rotates without a restart: add the new entry, move the scraper to it, then
  remove the old one. The hub checks the file every second, off its serving
  loop as it does a connect-token set, and judges each metrics request against
  the set in force, so an idle hub also picks up a change within about one
  second; a file that fails validation is not applied and the last
  accepted set keeps working. Entries honour their `not_before`/`not_after`
  window, and an entry that names `agents` admits no metrics request. It
  cannot be combined with `--metrics-token` or `--metrics-token-file`, and
  `--require-token-expiry` and `--max-token-days` act on connect tokens only.
  Both sets use the same digest, so keep the metrics secrets out of the
  connect-token file: an entry present in both files admits both. With a
  journal, each applied or rejected metrics set is written as an audit row
  (`metrics_token_set_applied`, `metrics_token_set_rejected`) holding the
  token identifiers or the reason, never a secret or a digest. Two more rows
  follow the set's life: `metrics_token_expired`, once per entry that passes
  its `not_after`, and `metrics_token_retiring_admission`, once per entry and
  hour while a request is still admitted by an older entry that a newer valid
  one is meant to replace, so a scraper left on the old token shows before the
  old entry is removed. A newer entry that the hub's token policy refuses does
  not count as a replacement. Both rows are remembered by the running hub
  process only: after a restart, an entry that is still expired, or an hour
  already recorded for an entry, is recorded again. The rows of both token sets
  are queued where they arise and written by the next check, as the key set's
  are: a refused write stays queued, and rows past 4096 are counted in
  `connect_token_audit_overflow` or `metrics_token_audit_overflow`.
- **A2A HTTP bridge.** `synapse a2a-serve` is a separate stdlib HTTP edge that
  defaults to `127.0.0.1`. Its public Agent Card is intentionally readable; the
  task, RPC, extended-card, and push-configuration routes can require HTTP
  Bearer auth with `--bearer-auth --a2a-token-file PATH` (or the
  process-visible compatibility form `--a2a-token`), with bearer values
  compared in constant time. The file form uses the same bounded,
  same-descriptor owner-only loader as other CLI secrets; explicit argv wins,
  and file errors never contain the value. A non-loopback bind without bearer
  auth is refused; a
  non-loopback bind *with* bearer auth over plaintext HTTP is also refused so the
  token never rides the LAN in the clear by default (same rule as the hub bind). Prefer
  native HTTPS (`--tls-certfile` / `--tls-keyfile`, TLSv1.2+) or a loopback bind
  behind a TLS-terminating reverse proxy; `--insecure-off-loopback` downgrades
  either refuse to a warning on a trusted private network. Request bodies are
  capped by byte size and JSON nesting depth before A2A dispatch. Persisted A2A
  state files and write temp files are restricted to owner-only permissions.
  The outbound `a2a-client` and `a2a-interop-trace` use the same bearer-file
  contract and refuse a bearer over plaintext HTTP outside a literal loopback
  IP unless `--a2a-allow-insecure-http` explicitly accepts cleartext credential
  exposure.
  Webhook delivery resolves each target once and pins the connection to that
  validated address, so a DNS name cannot rebind to a local address between the
  check and the connect. It admits only globally routable destinations —
  rejecting loopback, private, link-local, carrier-grade NAT, multicast,
  reserved, and unspecified addresses, including IPv4-mapped IPv6 — applies the
  same policy to redirect targets, preserves the hostname for TLS, ignores
  environment proxies, and reads the discarded response under a fixed byte
  bound. Redirect credentials are origin-bound: authenticated 301/302/303 are
  refused, and sensitive headers may follow 307/308 only to the exact normalized
  scheme, lowercase ASCII/punycode hostname, and effective port. Unicode
  authority spellings fail closed instead of using ambiguous IDNA mappings.
  HTTPS-to-HTTP redirects are always refused and chains stop after five
  redirects. Initial authenticated webhook URLs are not yet required to use
  HTTPS, so operators must configure HTTPS explicitly; this residual is
  distinct from redirect custody. Stored
  tasks, task history, artifacts, push configs, in-process replay history, and
  terminal-task retention are bounded. Treat any non-loopback A2A bind as an
  exposed edge: use bearer auth and TLS (native or proxy), keep state files
  private, and do not claim external A2A conformance until interoperability and
  webhook validation have run.
- **Dashboard Host boundary.** The read-only `synapse dashboard` serves live JSON
  and audit feeds unauthenticated on loopback so the browser cockpit — which
  cannot attach an `Authorization` header on navigation — can load. That open read
  path is a DNS-rebinding target, so an always-on `Host`-header boundary runs
  before authentication on every read and write: a request is admitted only when
  its `Host` names the loopback authority, the bind host at the served port, or a
  host the operator explicitly approved with `--dashboard-allow-host`. A request
  whose `Host` is absent, malformed, or the attacker-chosen rebinding authority is
  refused with 403, so a page the operator visits cannot rebind its name to
  loopback and read coordination state cross-origin. A wildcard `0.0.0.0`/`::`
  bind names no fixed authority and already mandates a read token — which a
  rebinding page cannot present — so the boundary defers to that token there
  unless the operator lists exact hosts with `--dashboard-allow-host`. The
  boundary is transport hardening, not a substitute for a token: keep the bind on
  loopback and set a `--dashboard-token` before any deliberate exposure. Every
  write, operator and setup alike, also needs exactly one `Origin` that is the
  dashboard's own (`http://<Host>` or `https://<Host>`); a missing, repeated or
  foreign `Origin` is refused with 403 before anything is relayed.

The core hub and its state stay on the operator's machine, but two boundaries are
worth stating plainly:

- **Model workers are a deliberate egress.** An on-channel model worker
  (`synapse worker`) sends recent channel context — and an `Authorization` bearer
  token — to the OpenAI-compatible endpoint the operator configures with
  `--base-url`. The hub is local-first, but a worker is an intentional bridge to
  whatever backend it is pointed at, so `--base-url` must be trusted. A rule-based
  worker (`--provider rule`) never leaves the machine.
- **A model-driven identity's output carries exactly the grants that identity
  holds.** Core never turns memory recall, documents or tool output into authority:
  approvals, verdicts, compute-credit decisions and operation evidence each rest on
  the bound identity of their author plus a grant, a signature or a digest. A model
  worker acts under its own identity, though. If an operator names that identity as
  a verdict approver or a compute-credit reviewer, or grants it
  `operation-evidence`, whatever the model writes becomes approval or evidence
  through a legitimate grant, including text an attacker placed in its context. Keep
  approval, verdict and evidence grants for identities a person controls; give
  model-driven identities the claim and message permissions their work needs.
- **Outbound MCP config is process-launch authority.** `synapse mcp-tools` and
  `synapse mcp-call` start the configured server before its MCP tool allowlist can
  apply. Their config therefore defaults to an owner-only, single-link file
  outside the active repository, with every path component opened by descriptor
  under `O_NOFOLLOW`; repository agents cannot plant or hardlink launch policy
  for a later operator command. Server commands are raw absolute paths without
  symlink components. Their validated bytes are copied into a sealed Linux
  `memfd` and that exact descriptor snapshot is launched, with an optional
  SHA-256 pin checked against the executing bytes. Configured working directories
  are required, outside-repository by default, and retained through exact
  descriptors; cwd paths writable by others or by a shared group are rejected
  (a directory of your own private group passes, see below), and low-level specs
  that omit cwd are bound to `/`. The proof covers
  the command bytes, not auxiliary files named in
  arguments. Shebang scripts are rejected as commands because their interpreter
  is opened outside the sealed snapshot; configure a native interpreter as the
  command and treat doctor's value-free warning on every argument as residual
  executable-chain risk. Child processes
  receive no inherited parent values: SDK baseline
  names are blanked unless approved, and only literal config values plus
  individually approved `inherit_env` names are populated. A positive finite
  per-operation timeout no greater than 3600 seconds is the server startup and
  discovery/call deadline; non-representable values fail parsing. On
  cancellation, the pinned SDK applies a separate audited two-second graceful
  exit window before force-terminating the process tree. The
  exact audited MCP SDK release, inherited-name list, and cleanup window are checked
  at runtime, so dependency drift fails closed. A separate
  owner-only trust bundle can require a domain-separated Ed25519 manifest
  signature that binds its algorithm and key ID; whitespace aliases and
  duplicate public-key identities are rejected. A present-but-unverified
  signature fails closed. The
  `--allow-repo-mcp-config` escape hatch is an explicit trust-boundary downgrade,
  not a safe default; doctor reports config and trust-bundle locality separately,
  and the escape hatch never relaxes owner-only file or cwd-mode checks. Startup
  and transport errors are reduced to stable, value-free CLI diagnostics instead
  of reflecting exception-group text. Configured server stderr remains attached
  to the operator's stderr and must be treated as trusted server output. These
  controls authenticate local launch policy; they do not sandbox a trusted MCP
  server after it starts.
- **Local MCP storage responses.** Inbox feed and cursor failures and advisory
  event-store failures return fixed diagnostics instead of system exception
  text. Cursor-write failure retains the original cursor and repeatable messages.
  Only explicitly typed, deliberately authored missing-store refusals retain
  their original text. The inbox's configured `source` path remains intentional
  local provenance; generated temporary paths and database/key-file diagnostics
  remain in operator server logs. SDK argument validation is retained. See the
  [MCP guide](docs/mcp.md) for the exact recovery and response contract.
- **Outbound MCP platform floor.** Descriptor-bound MCP launch currently requires
  Linux `memfd_create`, sealing, and procfs. It fails closed on macOS, Windows,
  or Linux environments without `/proc/self/fd`; no weaker pathname fallback is
  used.
- **Update check.** `synapse --version` is network-silent by default. Set
  `SYNAPSE_UPDATE_CHECK=1` to opt in to a synchronous PyPI version check with
  a 24-hour successful cache, possible stale-cache fallback and retry on failure;
  `SYNAPSE_NO_UPDATE_CHECK=1` suppresses it even when the opt-in is present.
- **Verified release receipts.** `synapse verify-release` executes commands
  supplied by the local caller and records digest-only stdout/stderr evidence,
  artifact hashes, and Git state for `synapse release --receipt`. It does not
  sandbox untrusted commands, review whether commands are sufficient, or turn a
  `supported` receipt into independent proof of correctness.
- **Published distribution provenance.** Beginning with the first release after
  0.99.3, each GitHub Release carries `SHA256SUMS` and a portable Sigstore bundle
  for the exact wheel, source archive, and SBOM published from the tag workflow;
  from the first release after 0.99.79 the bundle also covers the VEX and
  lifecycle documents ([Release SBOM, VEX and lifecycle
  documents](#release-sbom-vex-and-lifecycle-documents)).
  With a current GitHub CLI, verify the downloaded bytes and their GitHub-hosted
  SLSA provenance before installing them:

  ```bash
  gh release download vX.Y.Z -R anulum/synapse-channel --dir synapse-release
  cd synapse-release
  sha256sum --check SHA256SUMS
  bundle="synapse-channel-vX.Y.Z-provenance.sigstore.json"
  while read -r _ artifact; do
    gh attestation verify "$artifact" \
      --repo anulum/synapse-channel \
      --bundle "$bundle" \
      --signer-workflow anulum/synapse-channel/.github/workflows/build-release.yml \
      --source-ref refs/tags/vX.Y.Z \
      --deny-self-hosted-runners
  done < SHA256SUMS
  ```

  The signer workflow depends on the release. From the first release after
  0.99.74, the provenance is signed by the reusable
  `.github/workflows/build-release.yml`. The tag workflow calls it, and the
  build, the independent rebuild, the digest comparison and the signature all
  run inside it, so the signer is separate from the workflow that the tag
  starts (SLSA Build L3). Releases up to and including 0.99.74 were signed by
  the tag workflow itself; verify those with
  `--signer-workflow anulum/synapse-channel/.github/workflows/publish.yml`
  in the command above. The release workflow accepts only the new signer, so a
  re-run of an older release's publication is refused rather than verified
  against the old one.

  Release 0.99.3 predates this signing workflow and has checksums but no
  provenance bundle. A valid attestation binds bytes to the named repository,
  workflow, and source ref; it is not a semantic safety review. It also does not
  enable GitHub's separate owner-controlled immutable-release setting.
- **Reproducible wheel and source archive.** From 0.99.52 the tag workflow
  builds the wheel and the source archive with one
  recipe, `tools/build_release_payload.py`, and a second runner builds the same
  tag again with that recipe; the payload is signed and published only when the
  two builds match file for file. The recipe exports the tagged commit under
  umask 0022, refuses build tools other than the tag's hash-pinned `build`,
  `setuptools` and `wheel`, builds without isolation with `SOURCE_DATE_EPOCH`
  set to the commit time, and repacks the source archive. To rebuild a release
  and compare it with what was published, from a current checkout:

  ```bash
  git show vX.Y.Z:.github/requirements/requirements-tools.txt > release-tools.txt
  python3 -m venv .rebuild
  .rebuild/bin/python -m pip install --require-hashes -r release-tools.txt
  .rebuild/bin/python tools/build_release_payload.py --ref vX.Y.Z --out rebuilt
  gh release download vX.Y.Z -R anulum/synapse-channel --pattern SHA256SUMS --dir published
  diff <(grep -E '\.(whl|tar\.gz)$' published/SHA256SUMS | sort -k2) <(sort -k2 rebuilt/SHA256SUMS)
  ```

  What was measured: the wheel and the source archive of 0.99.51, rebuilt from
  the tag on an independent Linux host, equal the published files byte for
  byte; the host's path, time zone and locale and Python 3.12 or 3.13 did not
  change them, while another build-backend version or another umask did. A
  later build of version 0.99.82 gave the same bytes on Python 3.12, 3.13 and
  3.15. Not claimed: the container image byte for byte, the SBOM's bytes, the editor
  extension (its own check packages it twice on one runner), the cockpit bundle,
  and builds on other operating systems.
- **Published container provenance.** Release-image construction uses the
  digest-pinned Python base plus hash-locked build frontend, backend, and base
  runtime inputs. PEP 517 build isolation is disabled after those inputs are
  installed, and the resulting wheel is installed with `--no-deps --no-index`,
  so neither build-backend nor runtime dependency resolution floats inside the
  Docker build. The release workflow signs GitHub build provenance for the
  published GHCR digest, generates an SPDX 2.3 SBOM from that exact digest, and
  signs the SBOM-to-image binding. The GitHub Release carries both portable
  bundles, the SBOM, a versioned manifest binding their digests to the source
  tag/commit and image digest, and a separate checksum file. See the
  [container deployment guide](docs/deployment.md#container) for the exact
  verification commands. The `latest` tag remains a convenience pointer; use
  the manifest's `ghcr.io/anulum/synapse-channel@sha256:...` reference wherever
  immutable deployment identity matters.

### External transport effective-policy contract

Every shipped external edge is enumerated by one read-only evidence projection:

```bash
python tools/audit_external_transport_policy.py --check
python tools/audit_external_transport_policy.py --json
```

The versioned JSON contract covers `websocket`, `hub-http`, `a2a-http`,
`a2a-grpc`, `dashboard`, `metrics`, `webhook`, `mcp`, `mcp-http`, and `federation`. Every
row explicitly states activation, identity, auth/ACL, encryption, exposure,
request size, response size, timeout/concurrency, and sanitized-error posture,
then cites the exact production symbols that enforce that statement. CI resolves
every evidence reference and fails when an edge or control dimension becomes
implicit. Behavioural tests separately bind the declared limits and composition
paths to the immutable `HubConfig`, real listener constructors, and transport
constants—including the shared A2A HTTP/gRPC bearer, TLS/mTLS, size,
concurrency, and deadline selection.

This contract is deliberately not configuration or authority. It cannot start
a listener, hold a token, grant a role, or weaken a runtime guard, and it does
not claim that unlike transports have identical controls. An explicit
transport-specific boundary—such as local MCP stdio framing, dashboard HTTP
behind a TLS proxy, or the absence of a second WebSocket response cap—remains
visible in its row instead of being mislabeled as inherited security.

[`synapse hub --team-secure`](docs/team-secure.md) is the multi-seat trust
preset: it requires a connect token, an identity trust bundle with binding
enforced, a role-grant store with role-claim enforcement, and private directed
messages. It recommends (but does not require) message-auth, ACL, TLS, and a
durable event log. [`synapse hub --paranoid`](docs/paranoid-mode.md) is the
production secure preset for the hub runtime. It refuses to start unless the hub
is fully hardened — a connect token, durable event-log replay, per-message
authentication on selected mutating frames, ACL enforcement with a policy,
native WSS (TLS), and metrics bearer-token auth when metrics are enabled — and
it disables the metrics query token and the insecure off-loopback override. It
still reports hooks it does not automatically enable: mutual-TLS
client-certificate verification, cryptographic per-agent identity (use
`--team-secure` or `--require-identity-binding`), and exposed deployment threat
modelling. At-rest encryption and private channels ship as separate opt-in
profiles (below) that paranoid mode does not automatically enable.

The [at-rest encryption](docs/at-rest-encryption.md) runtime encrypts local
storage surfaces at rest with AES-256-GCM envelope encryption (relay logs, A2A
state, cursor files, archive reports, temporary files, backups, and cold copies
of SQLite files). The key lifecycle (generation, derivation, wrapping, rewrap
and file checks) is owned by `core/at_rest_keys.py`; the byte-format contract
by `core/at_rest_format.py`; artefact encryption under the profile guards by
`core/at_rest.py`. There is no change in algorithm, parameter, format or
refusal, and the format tests pin it. A random data key does the bulk encryption and is wrapped by a
pluggable key-encryption key — a scrypt passphrase, or a hardware backend
(PKCS#11 token, TPM 2.0) — so rotating that key rewraps the data key without
re-encrypting any data; the cipher counts sealed messages and refuses to encrypt
past the AES-GCM per-key safety bound. It writes owner-only files, ships a
migration/rekey flow, and starts fail-safe. For the **live** hub event store
opened with `synapse hub --db`, page-level SQLCipher encryption is available via
`pip install synapse-channel[sqlcipher]` and `--db-key-file` (see
[at-rest encryption](docs/at-rest-encryption.md)). SQLCipher encrypts pages on
disk for offline confidentiality; neither profile protects a running hub's RAM
or replaces host filesystem permissions.

Hardware backend names identify an interface, not a qualified physical device.
The PKCS#11 backend requires AES secret-key objects and AES key-wrap operations;
YubiKey PIV is not supported by that interface. SoftHSM results demonstrate
software behaviour only. Hardware custody requires evidence for the selected
token, firmware, module and key attributes. The separate `attest-*` gate verifies
operator HMAC statements over declared values; its historical `tpm2-quote` label
does not verify a TPM quote, measured boot or challenge freshness. See the
[software statement boundary](docs/at-rest-encryption.md#software-statement-verification).

The [end-to-end encrypted channels](docs/end-to-end-encrypted-channels.md)
runtime encrypts selected chat payloads on the sending endpoint and decrypts
them on the listening endpoint with a local key file. The hub still sees routing
metadata, key ids, recipient names, nonce, and ciphertext. It does not replace
at-rest encryption, does not manage key discovery or rotation, and does not
protect compromised endpoints or plaintext after a participant decrypts content.

The [private channels](docs/private-channels.md) runtime scopes chat delivery to
explicit channel members and exposes bounded member-only history plus filtered
relay/event-query projections. It does not encrypt payloads and does not create
cryptographic identity or ACL enforcement by itself.

The planned [differential-privacy blackboard](docs/differential-privacy-blackboard.md)
profile scopes redacted and noisy shared blackboard projections for
multi-organisation views. It is not implemented yet, keeps raw local board data
exact for the operator, and does not encrypt payloads, replace private channels,
replace end-to-end encrypted channels, anonymize raw logs, or authorize board
writes.

The [agent trust graph](docs/agent-trust-graph.md) read side is implemented:
`synapse trust-graph` projects reliability signals, release receipts, handoff
outcomes, and conflict history into provenance-linked evidence edges. Routing
integration and owner annotations remain design targets. The graph does not rank
agents, assign trust grades, authorise execution, replace code review, or replace
identity and ACL.

The [federated trust model](docs/federated-trust-model.md) has shipped as an
opt-in, deny-by-default policy/store/lifecycle and bundle-exchange layer. A hub
can compose operator-confirmed domains into signed-frame authorisation with
`--federation-store`; operators can offer, fetch, fingerprint, import, list,
rotate, and revoke bundle material. The trust decision stays out-of-band by
design. This is not a certificate authority, automatic trust distribution,
authorisation for untrusted organisations, or external federation certification.

The [signed events and mTLS](docs/signed-events-mtls.md) runtime primitives are
implemented for embedded hubs and guarded multi-hub paths: Ed25519 event
verification, replay and scope checks, mutual-TLS server contexts, and peer
certificate pins. The packaged `hub` CLI has no signed-event trust-bundle loader.
Its `--multihub-serving-policy` loads a client CA and requests optional client
certificates; the peer policy separately authorises the declared identity.
Ordinary clients can connect without a certificate, so native WSS is not
required-client-certificate mTLS. These controls do not encrypt payloads,
replace per-agent identity, or certify external federation.

Signed-frame admission does not automatically preserve a sender signature in
the resulting journal projection. Ordinary claim snapshots omit the original
signed envelope. Later verification needs that complete frame and explicit
trust, time and replay context; row MACs and native AEF receipts have separate
verification contracts. See [stored and relayed records](docs/signed-events-mtls.md#stored-and-relayed-records).

The [per-message authentication](docs/per-message-authentication.md) runtime
enforces opt-in HMAC-SHA256 authentication for selected mutating WebSocket
frames after connect authentication. It uses canonical frames, key ids, sender
binding, nonces, signed sequence metadata, timestamp windows, and a bounded
in-memory replay cache. It does not encrypt payloads, does not replace TLS,
does not add public-key signatures or signed durable events, and does not
replace per-agent identity or ACL enforcement.

The [identity and ACL](docs/identity-and-acl.md) runtime provides trust-on-first-use
machine-key pins when the `encryption` extra is installed, operator-managed
identity binding through `--identity-trust --require-identity-binding`, and
deny-by-default mutating-frame authorisation through `--acl-policy
--require-acl`. `--team-secure` composes identity binding with role grants and
private directed routing. Read-surface ACLs, automated credential lifecycle,
owner recovery, and full multi-tenant IAM remain outside this runtime. Identity
and ACL do not replace per-message authentication, signed events, TLS, or host
process isolation.

CLI hubs with separate custom journals use separate default identity-pin
companions, atomically initialised without overwriting existing trust. An
upgrade with an existing journal, a legacy home pin file and no companion
refuses to infer which names belong to the hub. The operator must explicitly
select the legacy table or prepare verified isolated bindings; no pins are
automatically copied or reset. The conventional/no-journal home default and
explicit overrides remain compatible. This isolates persistence namespaces;
it does not authenticate first use or sandbox clients. See
[identity-pin migration](docs/identity-and-acl.md).

The global agent names `SynapseHub`, `Synapse`, and `system` are reserved
case-insensitively for hub and protocol provenance. The hub refuses their
registration before authentication, trust-on-first-use pinning, takeover, or
ownership-lease state can be created. The reservation applies only to the exact
global names, so project-scoped identities such as `PROJECT/system` remain
valid. An existing client that uses a reserved global name must migrate to a
non-reserved name or a project-scoped identity. This naming boundary prevents a
client from impersonating protocol provenance; it does not replace connect
authentication, identity binding, ACL enforcement, or message authentication.

The [signed capability cards](docs/signed-capability-cards.md) runtime verifies
domain-separated Ed25519 advertisements for manifests, directories, dashboards,
MCP resources, and A2A Agent Card projections. Card keys live in a separate,
explicitly scoped trust bundle; verification reports unknown/revoked keys, bad
signatures, expiry, replay, downgrade, binding, digest, and bounded-history failures.
Unsigned local cards remain visible as advisory discovery. Replay/downgrade history
uses a bounded in-memory default. The opt-in owner-only SQLite store enabled with
`--capability-card-history-db` persists replay and downgrade floors across hub
restarts; runtime persistence failure reports `history_unavailable` rather than a
verified card. Verification remains advisory and no enforcement flag exists: a
verified card does not authorize tools, replace per-message authentication, replace
signed events, or sandbox agents.

### Container image bind posture

The published container image starts the hub with `--host 0.0.0.0` because a
container port can only be published if the process binds a non-loopback
address inside the container's network namespace; an in-container `127.0.0.1`
bind would leave every `docker run -p` and compose publish dead. Binding all
interfaces inside the container does not by itself expose the hub — but
reachability has two distinct audiences, and the publish flags govern only one
of them. **Host ingress** is decided by the publish flags (`-p`, `ports:`): a
loopback-only publish keeps the hub unreachable from other machines.
**Container-network peers** are the other audience: any container attached to
the same Docker network reaches the hub on `hub:8876` directly, container port
to container port, regardless of what the host publishes. A loopback-only
publish therefore bounds host ingress and nothing else; the containers sharing
the hub's network must themselves be trusted, or the hub must require a token.

The bind is guarded, not trusted. On any non-loopback bind the hub runs the
exposure guard before opening sockets or durable stores: with no authenticator
configured it raises `InsecureBindError` and refuses to start, so a bare
`docker run -p 8876:8876` without a token stops at startup instead of serving
an open hub. A refused start terminates before the durable event store is
constructed, so it leaves no database file behind. The operator opt-out is
explicit — `--insecure-off-loopback` acknowledges the accepted risk on the
command line itself. The canonical `docker-compose.yml` does not take that
opt-out: it requires an owner-only token file, a SQLCipher database key, and a
TLS certificate/key, publishes the port loopback-only
(`127.0.0.1:8876:8876`), and uses a dedicated compose network that carries no
other service. Token and TLS remain mandatory even if a future edit weakens
those topology bounds by attaching any container they do not fully trust.

The former bounded downgrade remains only in
`docker-compose.local-development.yml`. Its name and header say `INSECURE LOCAL
DEVELOPMENT ONLY`, and executable tests require its host publish to stay on
loopback and its network to remain isolated. It is never the implicit Compose
default.

To expose a containerised hub beyond the host, provide a shared secret
(`--token`, delivered from a file or environment secret) and terminate TLS
(`--tls-certfile`/`--tls-keyfile`, or a wss:// proxy); `--paranoid` makes both
mandatory. This posture is intentional. Reviews of 0.98.27, 0.99.2, 0.99.3, and
0.99.4, made by AI models, each raised the in-container `0.0.0.0` default, and
each closed with the same disposition — the fail-closed startup refusal is the
control, and a container image binding loopback would only break port publishing
without adding security. No outside firm has audited this project yet.

### Release beside a live seat

A live seat holds its name, and the hub does not take that socket over. A
second connection named `<seat>-release` may release only that seat's claims
and read only those claims. It is not a seat. It does not make the seat look
online. It never creates or moves an identity pin: a pinned seat's sidecar
must prove that seat's key, and an unpinned seat's sidecar pins nothing. An
existing identity ending in `-release` is a release-only sidecar of the name
with that suffix removed. A pin stored under that name is ignored, and none
is migrated. `release_owner` refuses a remainder that ends in `-release`,
`-rx` or `-pane-rx`, and the hub refuses a primary name that is only the suffix.
When the sidecar registration fails, the client tries the seat name once.
A rotation or revocation of the seat's key and a reclaim of its pin close the
sidecar together with the seat's own connection. The first pin of the seat's key
closes a sidecar that is open at that moment with 4013: nothing was pinned when
it registered, so its proof, if it gave one, was compared with nothing.

On a shared-token hub, or a hub with no token, anyone who can connect can
open `<seat>-release`. That sidecar may release only a claim whose
`auto_release_on` equals the commit or merge trigger it presents. A manual
claim, and a claim of the other trigger, is refused by name. That confines
the new power to the claims the hook would release. A per-agent token is
judged for the seat, and that sidecar keeps the seat's full release. The
durable `RELEASE` row of a sidecar release names the owner and sets `via` to
the sidecar. A release from the seat's own socket writes the previous row,
`{"task_id": ...}` only, and is not narrowed.

A connection registers once, on every hub. When its name goes to another
connection, or is reclaimed, the hub drops every later frame of the old
connection until it has closed it. What the first token, key and quota had
settled therefore never serves another name.

An older open hub does not advertise `release_sidecar`, so the client does
not bind the sidecar name. An older secured hub withholds the welcome until
authentication. A per-agent token is then refused. A shared token can admit
`<seat>-release` as an ordinary name and leave a presence row. A current hub
ignores a pin on that name.

## Out of scope / known limitations

The optional `mcp-http` [HTTP MCP profile](docs/mcp-http.md) adds an authenticated resource
server in front of the existing coordination actions. It binds only to a
loopback IP with direct TLS, explicit Host/Origin allowlists, current Ed25519
issuer/audience/expiry/revocation checks and preprovisioned native identities.
Operator tool grants and bearer mutation scope must both permit a write.
Project-filtered reads, scoped task references and exact recipients bound the
HTTP surface; no filesystem, shell or owner-ledger tools are admitted. Request,
session, body, content and operation bounds limit queued work. HTTP bearers are
not native hub credentials, and native identity/ACL/TLS policy remains an
independent operator requirement. This profile does not provide an issuer,
public deployment, OS containment or denial-of-service immunity. An in-flight
native mutation may commit before a timeout or disconnect; use stable operation
identifiers and actual receipts to resolve ambiguous outcomes.

- The connect token is a proportionate shared secret, **not** a cryptographic
  identity system. Machine-key trust-on-first-use, operator identity bundles,
  ACL enforcement, Ed25519 signed events, and mutual-TLS/pinning primitives are
  separate opt-ins; none is implied by `--token`. Per-message HMAC protects only
  selected mutating frames. Do not expose the hub on an untrusted network and
  rely on the token alone.
- The bus does not sandbox the agents that connect to it. An agent is trusted to
  the extent the operator trusts the process it runs in. Never run untrusted agent
  code against a hub.
- The event log and SQLite database are plaintext by default. SQLCipher page
  encryption for the live store and AES-256-GCM whole-file envelopes are shipped
  opt-ins; they require explicit key management and do not protect a running
  hub's RAM or create multi-tenant isolation.
- **Windows CI profile.** The advisory `cross-os` workflow defines a focused NT
  security-floor pack (secure path, secret files, at-rest/payload keys, claim
  coverage). Its definition is not a successful run or full Windows qualification:
  cite the exact head, runner and retained result when relying on that profile.
  Required coverage remains the Linux `ci` matrix. Keep the floor assertions;
  an interrupted full-suite run is not Windows acceptance evidence.
- The A2A bridge is a local HTTP+JSON bridge over SYNAPSE capabilities, not
  externally validated for full A2A conformance. Remote conformance, real webhook
  receiver behaviour, and operator-visible production deployment receipts remain
  external validation work. The A2A-specific exposed-edge threat model is
  documented in `docs/a2a-deployment-threat-model.md`. Exact advertised Host
  authority is **always enforced** on every HTTP route. Browser Origin
  permission is opt-in (`synapse a2a-serve --allow-origin`): every present
  Origin, including opaque `null`, is rejected unless an exact concrete Origin
  is configured. Origin-less clients remain compatible only through the Host
  boundary. Print the effective policy with
  `synapse doctor --a2a-policy` (and optional `--a2a-allow-origin` mirrors).
- The optional `synapse a2a-serve --grpc-port` listener is **default-off** and
  `partial`. When enabled, the integrated CLI binds it on the same `--host` and
  composes the selected A2A shared bearer, native TLS certificate/key and mTLS
  client CA, `--max-concurrent-requests`, and
  `--request-read-timeout` into the gRPC policy. Every request is capped at one
  MiB and bounded JSON depth, every client must supply a finite deadline no
  longer than the configured ceiling, pending hub work is cancelled when that
  deadline expires, and rejected or failed calls return stable value-free
  details. HTTP Host/Origin checks are browser/HTTP controls and do not apply
  to gRPC. The gRPC bearer is still a shared credential, not per-client
  identity or a method-level ACL; the custom two-method binding remains
  `partial` until official protobuf interoperability is independently
  demonstrated. See the
  [A2A deployment threat model](docs/a2a-deployment-threat-model.md#current-grpc-activation-boundary).
- Provider mutation claim hooks are **not** a full OS sandbox. Supported shell
  hooks require an exclusive whole-worktree claim instead of guessing paths from
  command text. Several hosts still fail open on crash/timeout, Codex documents
  incomplete `unified_exec` interception, and MCP/custom write paths may stay
  outside the matchers. See the provider × fail-closed
  matrix in [`docs/claim-guard-hooks.md`](docs/claim-guard-hooks.md). Commit-time
  `synapse git-claim-check --staged` remains the independent second gate.
  Semantic claims do not make one shared physical file safe for two owners:
  precise native edits accept a symbol claim only when its worktree/branch has
  no competing semantic owner, whole-file/patch tools require a file claim, and
  sibling-symbol concurrency belongs in isolated worktrees. The staged gate
  resolves `HEAD` versus the index and denies on ambiguous or unavailable
  semantic evidence; non-blocking auto-release retains an unproven symbol claim
  for manual release.
- `tools/fuzz_protocol_decode.py` provides local decoder hardening evidence for
  malformed bytes, malformed JSON, quoted bracket runs, valid nested JSON, and
  depth-limit rejection. A weekly and manually dispatchable read-only workflow
  adds 1,000-example Hypothesis properties over the production wire decoder and
  SQLite event-store reopen, cursor, and deletion paths. Falsifying examples are
  committed as explicit regressions rather than relying on CI's ephemeral
  Hypothesis database. ClusterFuzzLite (`.clusterfuzzlite/`,
  `clusterfuzzlite.yml`) also fuzzes the same harness with Atheris and
  libFuzzer under AddressSanitizer: five minutes on each pull request, thirty
  minutes weekly, with no corpus kept between runs. This automated fuzzing is
  not an external protocol-conformance certification.

## Dependency advisory exceptions

Every committed npm lock is audited in CI without installing packages, and
every advisory fails that audit. The only exception is an entry in
[`.github/npm-audit-exceptions.json`](.github/npm-audit-exceptions.json),
checked by `tools/npm_audit_gate.py`. An entry names one advisory and one
package, covers it only where the lock installs that package as a development
dependency, gives its reason, and lasts at most seven days from its grant. On
its expiry date the audit fails again, whether or not the advisory is still
reported, until the entry is removed or granted anew. An advisory reaching a
production dependency, or any advisory without an entry, fails as before.
An active exception that none of the audited locks uses is printed as a
warning. GitHub withdrew GHSA-fc5q-39xc-vjpf on 2026-11-18. npm audit no
longer reports it for the cockpit, JavaScript client, or VS Code extension
locks, and the picomatch exception has been removed.

Every committed Python lock and requirement input is audited the same way.
CI reads each one through `tools/pip_audit_gate.py`, which runs pip-audit over
the lock's pins (without pip when the lock pins hashes) and fails on every
advisory except one named in
[`.github/pip-audit-exceptions.json`](.github/pip-audit-exceptions.json). An
entry names one advisory, the one lock, package and pinned version it covers,
and its reason, and lasts at most thirty days from its grant; it matches the
advisory by its id or any alias. On its expiry date every Python lock audit
fails until the entry is removed or granted anew, and a test of the committed
entries fails with it. OSV-Scanner reads the same locks in CI and knows no
exceptions.

Some advisories reach no audit tool, because the GitHub Advisory Database does
not carry them. One of them concerned a package that the optional extras `mcp`,
`all` and `dev` install:
[GHSA-g36m-r6gw-cj73](https://github.com/agronholm/anyio/security/advisories/GHSA-g36m-r6gw-cj73)
for AnyIO 4.5.0 to 4.16.0. AnyIO started a command that is given as one path
object through the shell. AnyIO 4.17.0 of 29 December 2026 repairs it, and every
lock of this repository that holds AnyIO carries that release. SYNAPSE CHANNEL
starts no process through AnyIO, and the MCP package starts its processes with a
list, which the advisory does not concern. The extras therefore keep their lower
bounds. An environment that has an older AnyIO moves with
`python -m pip install --upgrade anyio`.

The register is empty. Until 2026-12-22 it held six entries for Semgrep's own
lock, because Semgrep pins `mcp==1.29.0` and requires `wcmatch~=8.3` (also in
1.190.0), both with published advisories. The lock now carries mcp 1.30.0 and wcmatch
13.0.2 through `.github/requirements/semgrep-overrides.in`. CI installs it with
`--no-deps` into Semgrep's own environment and runs every rule case there
before the scan. CI never starts Semgrep's MCP server, the only part that uses
mcp, so that part is not tested with the raised version.

## Security advisories

A confirmed vulnerability in SYNAPSE CHANNEL itself is published as a GitHub
repository security advisory when its fix is released. Each advisory carries:

- **Severity in CVSS v4.0:** the full vector and the base score (CVSS-B), and
  the threat-adjusted score (CVSS-BT) when exploitation is known.
- **An SSVC decision** on CISA's tree, with the four decision points it rests
  on: exploitation, automatable, technical impact, and mission and well-being,
  and the outcome Track, Track\*, Attend or Act.
- **The affected and fixed versions** as package URL version ranges for
  `pkg:pypi/synapse-channel`, the same component the release SBOM, VEX and
  lifecycle documents name.

The fixing release also carries the advisory as a CSAF document beside its VEX
document, covered by `SHA256SUMS` and the release's provenance. The document is
made from a reviewed entry in
[`.github/security-advisories.json`](.github/security-advisories.json), which
states the CVSS vectors and the four SSVC points; the release build works out the
CVSS v3.1 score and the SSVC decision itself, and refuses an entry or a document
that the published schemas do not accept. The document is named
`synapse-channel-ghsa-xxxx-xxxx-xxxx.json` after its advisory.

CSAF 2.0 is the ratified OASIS Standard and has no CVSS v4.0 or SSVC fields, so
until CSAF 2.1 is approved the document carries the CVSS v4.0 vector and the
SSVC decision in its notes, beside the CVSS v3.1 score CSAF 2.0 can hold; it
moves to CSAF 2.1's own fields once that version is an OASIS Standard. The VEX
document covers the shipped dependencies, so a vulnerability in SYNAPSE CHANNEL
itself is stated by its advisory and CSAF document. No advisory has been
published so far, so the register is empty and no release carries such a
document yet.

## Release SBOM, VEX and lifecycle documents

Every GitHub release carries four machine-readable documents beside the wheel
and the sdist, each listed in `SHA256SUMS` and covered by the release's SLSA
provenance:

- **`synapse-channel-vX.Y.Z-sbom.cdx.json`**, a CycloneDX 1.6 SBOM of the
  environment the wheel installs into with the hash-locked base runtime
  dependencies. The root component is `pkg:pypi/synapse-channel@X.Y.Z`, every
  component carries its own `pkg:pypi` package URL, and the serial number is
  derived from the root's package URL, the same for every build of one release.
- **`synapse-channel-vX.Y.Z-vex.cdx.json`**, a CycloneDX 1.6 VEX document that
  states, for every known vulnerability of a shipped component, whether the
  release is affected. The release build audits the base runtime lock with
  pip-audit; a reported vulnerability ships only with a reviewed analysis in
  [`.github/vex-analyses.json`](.github/vex-analyses.json) (`not_affected` with
  its CycloneDX justification, `false_positive` or `resolved`), and the
  document names each one's aliases and refers to its component in the SBOM by
  BOM-Link. An empty `vulnerabilities` list means that no vulnerability was
  known for any shipped component when the release was built.
- **`synapse-channel-vX.Y.Z-cle.json`**, an ECMA-428 Common Lifecycle
  Enumeration document for `pkg:pypi/synapse-channel`: the release's `released`
  event and, under the policy in [Supported versions](#supported-versions), the
  end of support of every earlier version, effective when the release is made.
- **`synapse-channel-vX.Y.Z-ro-crate-metadata.json`**, an RO-Crate 1.3 description
  of the release: every file above, and an advisory if there is one, with its
  download address, media type, size and SHA-256 digest. The container image has a
  release manifest of its own.

The release build validates the SBOM and the VEX document against the
CycloneDX 1.6 schema, and the lifecycle document against the CLE 1.0.0 schema,
whose SHA-256 is pinned in the workflow.

## Licensing

SYNAPSE CHANNEL is AGPL-3.0-or-later with a commercial licence available; see
[`NOTICE.md`](NOTICE.md).

## Advisory ranking boundary

The explicit [agent ranking](docs/reputation.md) reads complete validated local
journal snapshots and requires existing trusted keys for authenticated journals.
It grants no execution authority and makes no claim that recorded authorship or
work was independently verified. Legacy evidence remains unverified; tampered
rows and exhausted budgets refuse the complete result. Default trust graph,
routing and permission enforcement are unchanged.
