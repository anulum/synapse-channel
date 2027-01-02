<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — identity and ACL design
-->

# Identity and ACL design

Per-agent identity and ACL enforcement grew out of a design target for
deployments that need more than shared-token mode and the caller-name model.
The core of it is now implemented (see the next section): deny-by-default ACL
enforcement is opt-in, the production waiter opts into a name-ownership lease,
and installations with `cryptography` use a zero-config trust-on-first-use
machine key. Core-only installations retain the unsigned compatibility path.
What remains a design target is listed at the end of that section. A secured
hub still admits a connection with a shared token; the layers below decide what
the admitted connection may claim to *be* and to *do*.

The goal is to bind every durable actor to an identity-bound credential, then
evaluate whether that identity may perform a requested action before the hub
mutates state or exposes scoped data. This does not replace per-message
authentication, does not replace signed events, and does not sandbox agents.

## Implemented (TOFU, shadow tools, and opt-in enforcement)

Identity inventories, trust bundles, enrolment stores, and durable name-to-key
pin files refuse JSON nesting beyond 512 object or array levels.

The ACL model and its evaluation are implemented in
:mod:`synapse_channel.core.identity`, :mod:`synapse_channel.core.acl`, and
:mod:`synapse_channel.core.acl_enforcement`:

- `synapse identity audit --identities <file>` loads a declared identity
  inventory and reports the ambiguities that would block an enforcement rollout:
  duplicate audit subjects, missing credentials, and seats that run more than one
  agent id.
- `synapse acl shadow --policy <file> --requests <file>` evaluates candidate
  accesses against a deny-by-default ACL policy and records the would-allow /
  would-deny decision each would receive — with the matching rule and reason —
  without ever blocking a frame. Target patterns are structured (a kind plus a
  glob value), scoped to a project namespace, across the permission vocabulary
  below.
- `synapse hub --acl-policy <file> --require-acl` turns the same deny-by-default
  evaluation into runtime enforcement: a mutating frame (chat, claim, release,
  task update, handoff, checkpoint, board, finding, guard-denial evidence) is
  mapped to the structured accesses it needs and refused with an error before
  routing if the authenticated sender's identity is not allowed. Authentication
  stays the per-message authentication layer; this is the authorisation layer.
  Enforcement is opt-in and off by default, ungated verbs and read surfaces still
  pass, and a missing policy or shared-token local hub is unchanged.
  The mapping belongs to each handler's verb declaration. For lease mutations,
  `task_update` checks `task_id` or its `id` fallback, while `release` checks
  `task_id` or its `payload` fallback. The first non-empty accepted target wins;
  another payload cannot borrow permission for a different task. This also
  permits a payload-based release when its actual task is granted.
  `handoff` checks only its stripped `task_id`; `payload` and `id` do not
  select a task. Its declared path checks remain in force. With ACL enforcement,
  a payload-only handoff is refused for the empty task before handler dispatch,
  rather than passing an unrelated ACL target and then receiving a handler denial.
- **Hub-authoritative name-ownership lease** (`core/name_ownership.py`): a name
  has exactly one owner across reconnects, not merely per socket. A registration
  that declares `lease: true` on a free name is granted an opaque `owner_lease`
  token in a directed `lease_granted` frame (the hub stores only a SHA-256
  digest); while the lease is live — its holder connected, or offline for less
  than `--lease-offline-ttl` seconds (default 3600) — any claim on the name
  must present the token or it is refused with close code
  `4016` (`name owned`), takeover flag or not. A claim presenting the token
  passes and still crosses the takeover damping (cooldown, oscillation
  quarantine). The waiter (`synapse wait` / `synapse arm`) opts in end to end:
  it persists the token per connect name under `~/synapse/owner-lease/` and
  presents it on every re-arm, so a re-arm re-takes its own `-rx` identity and
  a stranger cannot squat it in the gap. Clients that never opt in keep classic
  first-come semantics, and a pre-lease hub ignores the fields — a mixed fleet
  keeps working. A lapsed or lost token self-heals: past the offline window the
  name returns to first-come-first-owned.
  A new lease counts only once its client has the token (`core/lease_receipt.py`):
  the hub pings the client twice after the token, and a connection that breaks off
  before both answers takes the lease with it. A process that is killed while it
  registers therefore leaves its name free for its next start. A client that shows
  the token, or closes its connection itself, keeps the lease.
- **A state change needs the name until it is made** (`core/request_standing.py`):
  state changes run one after the other, and each waits for its journal write. A
  request that waits for its turn is checked again when the turn comes. If another
  connection has taken over the name in the meantime, or an operator has revoked
  it, the request changes nothing and writes no journal row. A mailbox handover
  asks before each message that it forwards. It stops when the name is lost, and
  its journal row names only what it had forwarded until then. The connection gets
  no separate answer: the hub has already told it that the name is lost.
- **Zero-config trust-on-first-use identity** (`machine_identity.py` +
  `core/identity_pins.py` + the trust-on-first-use posture in
  `core/hub_identity_gate.py`): with no operator input at all, the first
  connect provisions a per-machine Ed25519 keypair under
  `$XDG_DATA_HOME/synapse/identity/`, the registration is signed with it and
  carries `identity_public_key`, and the hub pins the name to the first key
  that proves it — persisted in `--identity-pins` so the pin survives hub
  restarts. A claim that the hub refuses, because somebody else holds the name
  or has it leased, pins nothing. A client with a key takes the name from a
  holder without one by a takeover, which binds the name when the hub accepts
  it. The conventional `~/synapse/hub.db` and a hub without `--db`
  retain `~/synapse/identity-pins.json`, as does SQLite `--db :memory:`.
  Any other `--db` gets its own
  `<resolved-database-path>.identity-pins.json`, including distinct databases
  in the same directory. A pinned
  name refuses a missing signature or any other key with close code `4013`
  (`identity pin mismatch`), logs both the pinned key id and the presented key
  id (or `none` when absent; bounded and terminal-safe, with a literal backslash
  doubled so the rendering is one-to-one), and names the pinned key id and the
  governed recovery command. When the presented key id differs from the pin, the
  error also names the presented key id and asks to check whether
  `XDG_DATA_HOME` selects another machine key. Redirecting `XDG_DATA_HOME` creates a second machine key
  under that new data home; the hub then refuses the pinned seat with the same
  close code `4013`. `synapse doctor` names `XDG_DATA_HOME` as the holder.
  A signature that the hub reads outside its time window of ten seconds says
  nothing against the key: the hub refuses that attempt with `4013`,
  `registration signature expired` and verification result `expired`, admits and
  pins nothing, and the client signs in again. The same holds for a key of an
  operator bundle, unless that key has itself expired. A forged signature is
  refused as such, however late it comes.
  Unsigned names keep classic semantics unless the hub runs
  with `--require-identity-proof`, which refuses a registration that proves
  no key (close code `4013`, `identity proof required`, verification result
  `identity_proof_required`), a signature without `identity_public_key`
  and a `signature` that is not a mapping included. Current `synapse` clients prove the machine key on their own;
  a client built with `machine_identity=False`, or one that does not sign
  its registration, is refused. With the flag a hub that cannot verify
  proofs (no `cryptography`) refuses unpinned names too, and the command
  refuses to start without the `encryption` extra. A hub that loses
  `cryptography` after recording pins refuses every pinned name with close
  code `4013` (`identity pin unverifiable`) until the package is restored,
  while unpinned names keep the unsigned compatibility path;
  `--require-identity-binding` takes precedence and keeps its fail-closed
  operator-bundle behaviour. Together with the ownership lease this preserves an existing
  reconnect binding: the lease covers its retained gap with a bearer token,
  and the pin requires proof of the previously enrolled key after restart.
  First-use enrollment still requires a trusted bootstrap environment.
  Machine keys shared by same-account processes do not isolate individual
  agents or prevent another holder of that key from proving the same names.

  A new custom journal gets an atomically published empty companion before
  opening the journal or accepting clients, so a restart before the first
  registration retains its separate namespace. On POSIX the new file has mode
  `0600`; on Windows keep its parent directory restricted to the hub's account.
  An unsupported filesystem or invalid companion refuses startup rather than
  switching to an in-memory store. Existing companions are never overwritten
  during initialisation.
  For implicit pin selection, the journal path must be missing or a regular
  file. Other filesystem errors, including symlink loops, refuse startup before
  SQLite opens the journal; they are never treated as an absent database.
  The parent directory entry is also flushed on POSIX before journal creation;
  Windows has no equivalent Python directory descriptor to flush.

  **Upgrading an existing custom journal:** if the legacy home file exists
  and there is no companion, startup refuses before opening the journal and
  names both paths. Pin rows have no hub identifier, so automatic copying or
  partitioning cannot establish which names belong to that hub. Select
  `--identity-pins "PATH-TO-LEGACY-FILE"` to keep the complete old trust table
  (which may include names from other hubs). For isolation, prepare a separate
  file containing the hub's verified name/key bindings and select
  `--identity-pins "PATH-TO-PREPARED-FILE"`. Preserve the original as evidence;
  do not delete pins to bypass the refusal. Explicit paths keep their previous
  meaning; `--identity-pins ""` deliberately retains pins only for the process
  lifetime. Multiple hubs without a journal still share the historical home
  default: give each an explicit separate file when isolation is required.
  For a throwaway no-journal or `:memory:` hub, pass `--identity-pins ""`
  and use an isolated home/key profile; the historical implicit default can
  still load and rewrite the account's legacy file.
  Migration checks only the current account's home. If a service changes its
  `HOME`, account or container mount, keep an explicit path to its original
  pin table; absence under the new home cannot prove that the old hub had no
  pins. A new journal directory follows the process umask: provision its parent
  with the intended account permissions before starting the hub.
- **Uniform registration signing for client verbs**: `SynapseAgent` presents the machine
  identity by default, so any verb that connects — send, listen, arm, queries,
  the bridges — proves the same key. Before this default only `arm` and `wait`
  signed, and arming a name locked its holder out of every *other* verb under
  that name (refused `signature missing` — the 2026-07-10 incident class). An
  explicit `identity_key_path` wins over the default, `machine_identity=False`
  opts a deliberately unsigned agent out, and a core-only installation
  degrades to the unsigned path with the module's one-time warning.
- **Governed stale-pin reclaim**: `synapse identity reclaim <agent>
  --operator <identity> --expected-key-id <key> --reason <text>` asks the live
  hub to remove one exact TOFU pin. The handler always enforces an
  `identity-pin-reclaim` ACL grant on target kind `agent`, even when general
  `--require-acl` enforcement is off; the requester's own connection must have
  proven the key pinned to its name or be operator-bundle-bound, and a hub
  without `--db` refuses because it cannot write the mandatory audit event. A
  connection that only holds a name whose owner proved a key elsewhere is refused. The safe path accepts an offline name whose
  ownership lease has lapsed under `--lease-offline-ttl`. It also accepts a
  socket-up holder after it has lacked both a recent reaction and a live waiter
  for that TTL *after* the recipient-liveness window elapsed; keepalive
  heartbeats neither refresh that clock nor erase its dead-letter signal. A fresh
  reaction or waiter blocks normal recovery. An operator may add `--break-glass`
  to evict any other live or still-leased holder, but that override, the previous
  key id, the operator, and the reason are recorded in a
  write-ahead `identity_pin_reclaim` audit trail and broadcast as a system
  notice. Removal is compare-and-swap on `--expected-key-id`; it never rotates
  or installs a replacement key. The next valid proof establishes a fresh
  first-use pin. A storage failure returns `applied: false` with
  `could not persist the reclaimed pin table`, and records `not_applied`
  after `approved`. It preserves the pin and any live holder or lease;
  storage diagnostics and tracebacks stay in server logs.
- **Governed online enrolment**: on a hub started with
  `--identity-enrollments FILE`, `synapse identity enroll <name> --operator
  <identity> --key-id <id> --public-key <b64> --reason <text>` adds an identity
  key for `<name>` without editing the `--identity-trust` file or restarting the
  hub. The new key proves `<name>` at its next registration.
  - **What the hub requires, in this order:**
    1. a durable journal (`--db`) and an operator trust bundle
       (`--identity-trust`);
    2. a requester whose connection identity is cryptographically proven (a
       token alone is not enough);
    3. the `identity-enroll` ACL grant on the target `agent:<name>`, always
       enforced for this verb;
    4. the `<requester project>/identity-enroller` role grant in
       `--role-grants`;
    5. the name's project listed with `--identity-enrollment-namespace` (none by
       default, so enabling the store alone enrols nothing);
    6. at most `--identity-enrollment-rate` changes per operator per
       `--identity-enrollment-window` (default 10 per hour).
  - **Key and name checks:** the key id must be new, the key must be 32 raw
    Ed25519 bytes, and the name must be `<project>/<id>` and not covered by the
    trust file. The trust file stays authoritative for its names.
  - **Rotation:** `--expected-key-id` names the name's current enrolled key. It
    is a compare-and-swap. The old key is kept as revoked history, and the live
    connections that proved it are closed with code 4018: the seat's own and its
    release connection. An expired key is not current any more, so its successor
    is enrolled without `--expected-key-id`; a connection that the expired key had
    proved goes on until then and is closed in the same way. An operator may
    rotate only its own key, never add a second one for itself, and keeps its own
    connection.
    A request whose connection ends before the answer may have been applied or
    not. Send the same request again: it changes nothing twice. When the first one
    was applied, the second is refused because its key id is already in use.
    An operator that replaced its own key signs in with the new one as soon as
    the old one is refused.
  - **Revocation:** `synapse identity revoke <name> --operator <identity>
    --key-id <id> --reason <text>` revokes an enrolled key without a
    replacement, for example after a lost laptop. It passes the same authority
    gates. The key is kept as revoked history and its live connections are closed
    (4018). A registration that the hub has not finished ends too, and the
    request that came with it is not handed on. The seat's tasks stay its own for
    the offline window, as after any other end of its connection. Keys in the startup-loaded trust
    file require restarting the CLI hub with the updated bundle; editing the file
    alone is not live revocation or eviction of an already admitted socket.
  - **Storage:** the enrolled keys live in the hub-owned, owner-only store, in
    the trust-bundle format. A restarted hub loads it on top of the trust file.
  - **Audit:** every change writes an `identity_enrollment` audit trail
    (`approved`, then `applied` or `not_applied`) that feeds AEF receipts. An
    authorised operator's refusals are recorded as `denied`.
    These phases also appear in `/receipts.json` as `identity-enrollment`
    receipts, preserving the operator, name and original event sequence.
  - **Storage recovery:** enrolment, rotation and revocation failures return
    `applied: false` with `could not persist the enrolment store`. The audit
    detail uses the same sentence, without filesystem paths or exception text.
    Existing keys and live sockets remain valid, and failed writes do not
    consume the successful-change rate budget. After repairing storage,
    submit a fresh governed request with the observed key id. Approval alone
    is not application; only `applied` proves the change took effect.
- **Succession moves mail, not authority.** A mailbox handover
  (`synapse mailbox handover NAME --to SUCCESSOR`) re-addresses the pending
  directed mail of one name to another and moves nothing else. The successor
  does not answer to the predecessor's roles: under `--require-role-claim` a
  role binds only for a name that the role-grant store or a `role-claim` ACL
  rule authorises, and a role grant names identities, not mailboxes. The
  predecessor's claims stay its own until it releases or hands them off, or
  until it has been offline for the hub's whole lease window and the next
  claim attempt releases them; a release from the successor is refused. ACL
  rules are scoped to a project namespace, so a successor in the same project
  holds what that project is granted, by the rule and not by the handover.
  If a reply times out, check the journal before repeating the handover.
  The hub may already have forwarded the mail.
  `tests/test_hub_succession.py` shows the role and the claim on a real hub.
- **Stateless principal composition envelope (`synapse.principal.v1`, `core/principal.py`)**:
  a canonical JSON (`core/aef_canonical.py`) reference object that composes Core's
  identity trust bundle (`core/identity_binding.py`), typed sender-constraint pins
  (`cnf`: `x5t#S256` or `tls-exporter`), tenant namespace (`""` is strictly the
  isolated single-tenant default, never a cross-tenant wildcard), and signed
  `delegation_chain` hops (`core/signature_suite.py`, domain
  `synapse.principal.delegation.v1`) without introducing any new database table or
  second identity store. An envelope is strictly a **claim**, never a bearer
  credential: `verify_principal_claim` requires proof of possession via an enclosing
  container signer or Core-bound transport subject, refuses immortal `expires_at_ms=0`
  envelopes in production mode, enforces monotonic hop/expiry/intent attenuation across
  delegation hops, and never trusts self-asserted `actor_kind: "human_operator"` for
  human-gated checks without membership in a separate operator-attested human trust
  bundle. Frozen canonical golden vectors live in `tests/fixtures/principal_v1_vectors.json`.

The identity namespace is taken from the resolved sender (`project/agent`). The
first credential format is now the zero-config machine key above (operator
bundles remain the multi-tenant graduation). General credential rotation and
revocation tooling, owner recovery beyond the governed stale-pin path, and
read-surface ACLs (metrics, dashboard, event-query) remain design targets.

That remaining read-ACL design is the unified hub identity vocabulary.
The dashboard already has its own browser bearer/capability enforcement and
separate host/Fleet disclosure grants; private-channel and required global
recall checks have their own shipped boundaries. None of those controls
automatically authorises offline journal readers or completes tenant IAM.

### Recovering a changed machine key — worked example

When a machine's Ed25519 key is regenerated (a fresh install, a wiped identity
directory), every name this hub pinned to the old key is refused on reconnect
with the identity-pin mismatch — the correct trust-on-first-use posture, but it
needs a governed way back in that does not wipe the whole pin store. The governed
reclaim above is that path; here is the end-to-end recipe. Which operator holds
the grant and how widely it is scoped are the owner's ratification, not a default.

1. **Provision the reclaim grant (owner)** in an ACL policy file the owner
   controls, scoped to a dedicated recovery-operator project namespace so only
   that operator — never a live seat self-granting — may reclaim:

   ```json
   {
     "rules": [
       {
         "permission": "identity-pin-reclaim",
         "target_kind": "agent",
         "target_pattern": "*",
         "namespace": "recovery-ops",
         "reason": "designated recovery operator may reclaim stale machine-key pins"
       }
     ]
   }
   ```

2. **Start the hub reading that grant**: `synapse hub --db <path> --acl-policy
   <file>`. The `--db` is required — the reclaim writes a mandatory durable audit
   event. The `identity-pin-reclaim` verb is always enforced against this grant,
   even when general `--require-acl` enforcement is off.

3. **Connect the recovery operator under a FRESH identity** in the granted
   namespace (`recovery-ops/<agent>`). Because that name is unpinned it
   trust-on-first-use-pins to the current machine key and binds, sidestepping the
   bootstrap paradox that an operator whose own name is stale cannot bind to run
   the reclaim.

4. **Reclaim each stale name**, giving the exact key id observed in the pin file
   (the compare-and-swap guard) and a reason for the audit trail:

   ```bash
   synapse identity reclaim <stale-name> \
     --operator recovery-ops/<agent> \
     --expected-key-id <old-key-id> \
     --reason "machine key rotated after reinstall"
   ```

   The safe path accepts an offline name whose ownership lease has lapsed under
   `--lease-offline-ttl`, or a socket-up holder that has gone unreactive for that
   TTL. A live, reacting holder requires an explicit `--break-glass`, recorded in
   the audit event alongside the operator, the previous key id, and the reason.

5. **Reconnect the recovered name** with its new key. Removal is compare-and-swap
   only and never installs a replacement, so the next valid signed registration
   trust-on-first-use-pins the name to the new machine key and normal operation
   resumes.

A genuinely different public key stays operator-gated at every step: nothing here
performs a silent key rotation or lets a name self-reclaim. This recovers a
lost or rotated key, not a compromised one — a real credential leak is out of
scope and must be handled by revocation, not reclaim.

### Letting a program answer for a prefix

Another program can take requests through the hub: it registers a prefix with
`service.register`, and a seat reaches it with `service.call`. No prefix is
granted until the operator names the program in an owner-only file and starts
the hub with `--service-grants FILE`:

```json
{
  "version": 1,
  "services": [
    {
      "name": "PLANNER/service",
      "key_id": "planner-service",
      "public_key": "<base64 of the 32 raw Ed25519 bytes>",
      "prefixes": ["work"],
      "expires_at": 1830000000
    }
  ]
}
```

- **Name, key and prefix stand together.** The hub routes a prefix only to a
  connection with exactly this name that signs its frames with exactly this key.
  `synapse identity keygen` makes a key for the program alone and prints its
  `key_id` and `public_key`. Each name, `key_id` and prefix may appear once;
  `expires_at` (POSIX seconds) may be left out.
- **A change needs no restart.** The hub looks at the file with every service
  frame that it admits, so a change counts from the next such frame on. A service
  whose grant is unchanged keeps its route. One that the file no longer grants
  loses it, and its open requests end with `SERVICE_UNAVAILABLE`. Put the new
  file in place in one step (write it beside
  the old one, then rename it).
- **A file that cannot be used grants nothing.** The hub does not start with it.
  When a running hub finds the file gone, readable by others, a link or not
  valid, every service loses its routes until the file is repaired, and the log
  names the reason once for each state of the file that the hub sees. A service
  registers again afterwards. At the level `INFO` the log also names the grants
  in force after each change. Each admitted service frame gets a line with its
  sender, type, prefix, request id and the size of its body as JSON, never the
  content; a `-` stands for a prefix or a request id that the frame lacks.
- **A grant does not say who may call.** Every seat with signed frames, and with
  `--require-acl` every seat that may `message` the endpoint `service.call`,
  reaches the service. Which callers and methods it serves is the program's own
  decision; each forwarded request names the caller and the key it proved.

## Hybrid key rehearsal

The [Linux rehearsal](cli.md#rehearse-a-hybrid-identity-on-linux) exercises
key creation without enrolling an identity. Keep the throwaway keys out of
trust stores. The root role pairs Ed25519 with ML-DSA-87. Other supported
roles pair Ed25519 with ML-DSA-65. The `uwg_witness` role exists here only so
that a witness bundle can be rehearsed: nothing in Synapse Channel enrols,
delegates or verifies a witness key, and the rehearsal still grants no trust.

`identity keygen --hybrid --dry-run` creates a private directory (0700)
and unencrypted private files (0600). The custody note in `DRY-RUN.json`
means every process running under your account can read them. Use a private
tmpfs where available to reduce disk persistence. Avoid backups and shared
scratch directories. `identity bundle-digest` reads only the public bundle.
A matching digest does not grant trust.

`identity destroy-dry-run` records its plan in a sibling
`.unlinked.json.pending` file before unlinking keys. After an interruption,
check for the final receipt first. If only the pending plan exists, leave
the files in place and repeat the command with the original directory path,
even if the directory is gone. The command can recover a temporary hard link
to that plan. Separate `.rehearsal-*` files from interrupted writes can
remain. Inspect those individually in the private parent. Never sweep by
prefix. If a final receipt exists, preserve it and investigate any remaining
plan separately. The command refuses to overwrite the receipt.

The receipt distinguishes confirmed unlinks from files already absent on
recovery. It cannot prove erasure from disk, swap or snapshots.

To make a real root key, follow the [root key ceremony](root-key-ceremony.md).

## Git commit signing keys

A seat signs its git commits with an SSH key (`gpg.format=ssh`), and a repository
checks those signatures against git's `allowed_signers` file. Synapse issues these
keys so they are governed like the other seat credentials rather than made by hand.
A git signing key is a separate key from the seat's hub identity key: proving who a
connection is and signing commits are different credentials.

```bash
synapse identity git-key issue --registry ./git-keys.json --seat proj/alice \
  --key-id alice-git-1 --private-out ~/.ssh/alice-git --valid-days 365
synapse identity git-key allowed-signers --registry ./git-keys.json --out .github/allowed_signers
git config user.signingkey ~/.ssh/alice-git && git config gpg.format ssh && git config commit.gpgsign true
git config gpg.ssh.allowedSignersFile .github/allowed_signers
```

- `issue` writes a fresh Ed25519 private key in OpenSSH format, owner-only and never
  over an existing file, records its public half in the registry, and prints the public
  line. Register that line on GitHub as a **signing** key so GitHub marks the commits
  verified; Synapse does not call GitHub. A seat holds one active key at a time; the
  signer name (principal) is the seat unless `--principal` names another, and
  `--valid-days` gives the key an end (without it the key has none).
- `allowed-signers` renders the registry as git's file: one line per key that is not
  revoked, `namespaces="git"`, `valid-after` at the issue time and `valid-before` when
  the key has an end, all in UTC. Commit the file in each repository that verifies its
  history, and regenerate it after every issue, retirement or revocation.
- `retire` is for rotation: the key's line gains `valid-before` at the retirement, so
  git still verifies the commits it signed before and refuses later ones. Issue the
  seat's next key after retiring the old one.
- `revoke` is for a compromise: the key leaves `allowed_signers`, so nothing it signed
  verifies any more. A signer chooses its commit dates, so a stolen key could sign a
  commit dated inside the old window; after a compromise none of its signatures is
  trusted. A retired key can still be revoked; an end is never undone.
- `list` prints the registry, which holds only public keys and their history.

## Identity model and remaining unified design

An identity record should separate the stable actor from the terminal, process,
or provider session currently using it:

- **Agent id:** the stable per-agent identity used as the audit subject on
  claims, releases, messages, progress notes, capability cards, and receipt
  evidence.
- **Seat id:** the local workstation, tmux session, service unit, or operator
  seat that launched the agent. A seat can run one or more agent ids, but it
  should not silently borrow another agent's credential.
- **Project namespace:** the project or organisation prefix, such as
  `SYNAPSE-CHANNEL`, that scopes identity names, claim paths, private channels,
  metrics views, and future federation policy.
- **Credential id:** the key, certificate, or token handle that proves the
  caller is allowed to act as the agent id.
- **Audit subject:** the canonical identity string recorded by the hub after
  verification, not a self-reported display name.

The shipped credential formats are the local machine Ed25519 key and the
operator-managed Ed25519 trust bundle. A future managed credential lifecycle may
add other key or certificate handles, but any addition must support key-id
lookup, rotation, revocation, owner recovery, and diagnostics that explain which
credential failed without leaking secret material.

## ACL model and permission vocabulary

ACLs should deny by default. An admitted identity may only perform the allowed
verb on a matching target pattern inside its project namespace. The initial
permission vocabulary should stay small and auditable:

| Permission | Scope |
| --- | --- |
| `message` | Send chat and direct messages to allowed targets. Target kind `agent`. Every comma part of a target needs its own grant, and one denied part refuses the whole frame. A glob part (one holding `*`, `?` or `[`) is granted only when the rule contains everything it can reach: a pattern exactly equal to the part, or a pattern `L*` whose literal `L` begins the part's text before its first glob character. So `PROJ/*` grants `PROJ/a*` but not `*` or `S*/*`, and `*` needs a rule `*`. A seat on a peer hub, `<seat>@<hub>`, is target kind `hub_agent`, which no `agent` rule grants; forwarding to it needs its own rule, such as `message hub_agent PROJ/x@PEER`. |
| `claim` | Create, update, hand off, or checkpoint claims for allowed task targets. Verbs declaring path accesses also check those paths. |
| `release` | Release claims and publish release receipts; this is the release permission. |
| `board` | Create and update blackboard tasks or findings. |
| `metrics` | Read live or historical operational metrics; this is the metrics permission. |
| `dashboard` | Read dashboard snapshots; this is the dashboard permission. |
| `a2a` | Serve or consume Agent-to-Agent bridge data; this is the A2A permission. |
| `namespace` | Administer project namespace membership and trust material; this is the namespace permission. |
| `observe` | Receive directed messages the identity is not a party to (when private directed routing is on). Target kind `agent`. |
| `mailbox` | Replay another identity's directed backlog via a mailbox heartbeat (`mailbox_for`). Target kind `agent`. Self and `-rx` sidecars do not need a grant. |
| `owned-work` | Read complete current task and claim records assigned to the connected identity through `owned_work_query`. Target kind `agent`; the handler refuses foreign owners. Separate from mailbox metadata access. |
| `feed-read` | Read the forward event feed (`feed_query`) and acknowledge it (`feed_ack`). Target kind `feed`, pattern `finding`, `chat_marker` or `ack`; a query needs the grant for every kind it names, a binding (`feed_bind`) the grant for its proof's kind, and `feed:*` grants all three. The handler also refuses a consumer that is neither the connection nor one of its roles. Hold it on a role such as `PROJ/role/memory-consumer`. See [The forward event feed](protocol.md#the-forward-event-feed). |
| `role-claim` | Bind a role on the heartbeat when `--require-role-claim` is on. Target kind `role` (`<project>/<role>`). Complements the role-grant store. |
| `identity-pin-reclaim` | Remove one exact stale TOFU pin after the liveness, expected-key, requester-binding, and durable-audit gates pass. Target kind `agent`. Always enforced for this verb. |
| `mailbox-handover` | Hand another name's pending directed mail to a successor, or close it with a reason (`synapse mailbox handover` / `close`). Target kind `agent`. The name itself and its custodian from `--mailbox-custodians` need no grant; this grant is the operator path. |
| `operation-evidence` | Add an outcome report or a verification record to an operation declared on a task (`operation_record`). Target kind `claim`, pattern matched against the task id. Enforced by the handler even without `--require-acl`; a declaration needs no grant, only the live claim. An executor that opens attempts needs it on its own tasks to end an attempt with its outcome; its own verifications count for nothing toward reconciling or closing its operation. |
| `operation-seal` | Seal an open attempt of an operation declared on a task: keep a `seal` record (`operation_record`) after `synapse operation seal` has written the attempt's `sealed` marker, which ends the attempt without reconciling it, and a `stop_readback` record of what a stop read back for one of its listed attempts, or, without a stop, of the `applied` marker that shows that the effect of an attempt without an end landed. Target kind `claim`, pattern matched against the task id. Enforced by the handler even without `--require-acl`, and no identity holds it unless a rule grants it. Grant it to a recovery or custody role that is neither the operation's executor nor its approver, on the tasks that role looks after; the executor may also hold it to abandon its own attempt. Its holder can also read, as a holder of `operation-read` can. |
| `operation-admit` | Record the judgement of an attempt's evidence (`synapse operation admit`, `operation_admission`): `admitted`, `refused`, or the one correction. Target kind `claim`, pattern matched against the task id. Enforced by the handler even without `--require-acl`, and no identity holds it unless a rule grants it. Its holder also needs a credential that proves its name, a token that names the seat or an enrolled key; under a shared token it is refused. An actor of the operation is refused whatever it holds. Grant it to the party that judges, not to the one that keeps the result. It does not let its holder read the settlement; add `operation-read` for that. |
| `operation-custody` | Record that the result of an admitted attempt is kept, or take that back (`synapse operation retain` and `withdraw`, `operation_custody` and `operation_custody_withdrawal`). Target kind `claim`, pattern matched against the task id. Enforced as `operation-admit` is, with the same two conditions. |
| `operation-read` | Read an operation declared on a task: its attempts, its intent and the latest approval note about it (`synapse operation state` and `intent`, `operation_state`), and the settlement of an attempt (`synapse operation settlement`, `operation_settlement`). It writes nothing. Target kind `claim`, pattern matched against the task id. Enforced by the handler even without `--require-acl`, and no identity holds it unless a rule grants it. Grant it to an approver, a judge or a custodian; `operation-evidence` and `operation-seal` include the reading. Without any of the three the hub answers `not_authorised` and shows nothing. |
| `operation-stop` | Stop a scope of operations (`synapse operation stop`, `operation_stop`): while the scope is stopped the hub opens no attempt of an operation it contains and admits no approval of one. Target kind `stop-scope`, pattern matched against the scope as written (`installation`, `project:<namespace>`, `effect:<kind>` or `operation:<id>`). Checked by the access gate under `--require-acl`; on an open hub any authenticated identity may stop, because stopping is a step down. Under `--require-acl` it also lets an identity ask for its own step down (`operation_level_lower`); the handler refuses anyone who is not an actor of the scope. |
| `operation-resume` | Lift the stop of a scope (`synapse operation resume`, `operation_resume`). Target kind `stop-scope`, as for `operation-stop`. Enforced by the handler even without `--require-acl`, so a hub without an access file cannot lift a stop until it is restarted with one. The handler also refuses an actor of the scope: the declarer of an operation the stop listed or of one open in the scope. Grant it to the namespace of person principals: until the hub records the kind of each approver, the grant is what makes a resume a person's act, and the resume's `case` (`another_person` or `only_person`) is recorded as the resumer states it. |
| `operation-level` | Set a scope's autonomy level by hand (`synapse operation level`, `operation_level`): never above the ratified cap `A2`, and under `--ladder on` only a step down, since a raise there goes through judgement. Target kind `level-scope`, pattern matched against the scope as written. Enforced by the handler even without `--require-acl`, so a hub without an access file sets no level. A change of level makes every automated approval older than it stale; a person's approval stands. Who is a person is the role grant `<project>/person` (`synapse role grant`), read when an approval is admitted. It also lets an identity declare the criteria of a raise (`operation_level_criteria`) and raise a level on a judgement (`operation_level_raise`), which also needs a person. |
| `operation-judge` | Judge a raise's criteria (`operation_level_judgement`). Target kind `level-scope`. Checked by the access gate under `--require-acl`; on an open hub any identity may judge, and no raise can follow there. The handler always refuses an actor of the count: the criteria's author, and the declarer or executor of anything it reads. |
| `entitlement-advertise` | Record a redacted pool advertisement (`synapse entitlements advertise`) in the hub journal. Target kind `pool-alias`. Always enforced for this verb. |
| `identity-enroll` | Enrol, rotate or revoke an identity key for a name on a hub with `--identity-enrollments`, together with the `identity-enroller` role grant and the namespace allow-list. Target kind `agent`. Always enforced for these verbs. |
| `evidence` | Append authenticated, content-minimized enforcement evidence. The shipped `guard_denial` target is `evidence:guard-denial`; the handler additionally requires connect-token provenance and a durable journal. |
| `operator-relay` | Have this hub forward an operator relay, such as a force release, to the peer hub that owns a namespace. Target kind `namespace`, pattern matched against the relay's namespace. Always enforced for this verb, with or without `--require-acl`, because the forward uses this hub's own federation identity; a hub without an access file forwards no relay. The relay's `operator` must be the sender itself. An owning hub that enforces an ACL also requires it for the relaying peer hub. It is deliberately separate from `release`. |
| `recall` | Pull the hub's global chat history and cursor-based resume backlog (`history_request` / `resume_request`). Target kind `history`; the shipped target is `history:global`. Consulted only under `--require-acl` — without enforcement the recall reads stay open, matching the proportionate-to-exposure posture. |

The table includes vocabulary for the remaining unified design. Naming
`metrics`, `dashboard`, `a2a` or `namespace` does not establish that each
surface is wired to this hub ACL evaluator. Use the exact shipped handler
mappings and the separate dashboard/A2A authentication controls.

Each rule should include an allowed verb, a target pattern, an optional channel
or project namespace constraint, and a decision reason suitable for receipts and
postmortems. Target patterns must be structured data, not ad hoc substring
checks, so a future policy engine can compare path claims, channel ids, agent
ids, and A2A endpoints consistently.

## Unified enforcement path — design target

The hub should evaluate identity and ACLs at the point where a frame would change
state or reveal scoped state:

1. Resolve the connection credential to an audit subject.
2. Canonicalise the requested verb and target pattern.
3. Evaluate the identity's ACL rules with deny by default semantics.
4. Record the verification result, rule id, and reason in the event log.
5. Reject unauthorized frames before state mutation or scoped data disclosure.

Read paths need the same treatment as write paths. Metrics permission, dashboard
permission, private-channel history, global-history recall (the `recall`
permission, covering `history_request` and `resume_request`), A2A permission, and
event-query access all
need explicit rules because they can expose sensitive coordination metadata even
when no payload is changed.

## Migration from shared-token mode

Migration should be gradual because local solo use must stay simple:

1. Inventory current sender names, `syn` identities, worker-session identities,
   service units, and shell-hook waiters.
2. Issue identity-bound credentials for known agent ids and seat ids.
3. Run a shadow mode that records which ACL rule would have matched while still
   accepting shared-token mode traffic.
4. Warn on ambiguous names, missing credentials, unscoped target patterns, and
   overbroad namespace permissions.
5. Enable enforcement per project namespace only after the operator has recovery
   credentials and rollback instructions.

Rollback should restore shared-token mode without deleting audit history. The
event log must keep both the asserted sender and the resolved audit subject so a
postmortem can explain what changed during migration.

## Relationship to other designs

These are intended integration boundaries. A crosslink does not establish
automatic composition of identity, signed-card admission, private-channel
history and differential-privacy policy; each shipped surface keeps its own
documented configuration and checks.

- [Per-message authentication](per-message-authentication.md) authenticates
  selected frames after WebSocket connect authentication. Identity and ACLs
  decide whether the authenticated caller may perform the requested verb.
- [Signed events and mTLS](signed-events-mtls.md) make selected durable records
  tamper-evident and authenticate configured peers. Identity and ACLs decide who
  is authorized before those records are created or relayed.
- [Signed capability cards](signed-capability-cards.md) make route-relevant
  advertisements tamper-evident. Identity and ACLs decide who may advertise,
  update, project, or revoke those cards.
- [Private channels](private-channels.md) scope the intended audience. Identity
  and ACLs decide who may join, leave, read history, or publish to that channel.
- [Differential-privacy blackboard](differential-privacy-blackboard.md)
  projections can redact or perturb shared board reports. Identity and ACLs
  decide who may create board data or request those projections.
- [Agent trust graph](agent-trust-graph.md) evidence can explain routing and
  policy inputs. Identity and ACLs still decide who may act on that evidence.
- [Policy engine](policy-engine.md) can later consume identity decisions,
  release receipts, and event-log evidence, but it should not be the first layer
  that authenticates a caller.

## Boundaries

The identity-binding, trust-on-first-use, role-claim, mailbox, private-directed,
and mutating-frame ACL controls described above are implemented. They do not
encrypt payloads, replace per-message authentication, replace signed events,
replace TLS, sandbox agents, or make arbitrary provider code safe to run.

The local-first tradeoff is administrative complexity. A single-owner loopback
hub should still work with shared-token mode. Exposed deployments need explicit
credentials, broader credential rotation and revocation, deny by default ACLs,
diagnostics, and operator procedures before this opt-in runtime can be treated
as a complete multi-tenant IAM system. The reclaim verb is a recovery primitive,
not a complete credential lifecycle.
