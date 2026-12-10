# At-rest encryption

At-rest encryption optionally protects local Synapse storage when an operator's
disk, backup target, or support workflow requires a stronger confidentiality
boundary than file permissions alone.

The default product remains local-first and low-dependency. Encryption is an
opt-in profile that protects data when files are copied, backed up, or read
offline. It does not protect decrypted process memory, replace filesystem
permissions, or solve multi-tenant isolation. The separate SQLCipher profile
also protects persisted database pages while the hub is running.

## Implemented runtime profile

The key lifecycle (generation, derivation, wrapping, rewrap and file checks) is
owned by :mod:`synapse_channel.core.at_rest_keys`; the byte-format contract by
:mod:`synapse_channel.core.at_rest_format`; artefact encryption under the
profile guards by :mod:`synapse_channel.core.at_rest`. There is no change in
algorithm, parameter, format or refusal, and the format tests pin it:

- `AtRestCipher` is an AES-256-GCM envelope over a 32-byte key, with a versioned
  header bound as additional authenticated data, fresh per-message nonces, and
  atomic `encrypt_file` / `decrypt_file` helpers. Keys come from a raw key file
  or from a passphrase via the memory-hard scrypt KDF.
- `synapse encrypt-key generate <path>` writes a fresh owner-only 32-byte key;
  `synapse encrypt-key check <path>` verifies a key file's ownership, mode, and
  length before an encrypted workflow trusts it.
- `synapse encrypt-key profile --key <path> ... --require-encrypted` inspects
  the selected runtime surfaces and fails closed if any existing file is
  plaintext, unreadable, or cannot be authenticated with the key.
- `synapse encrypt-key migrate --key <path> ...` encrypts existing plaintext
  profile files in place. It covers SQLite event-store files plus `-wal` and
  `-shm` sidecars and hub store companions (`<db>.checkpoint.db` and its
  `-wal`/`-shm`, `<db>.message-auth.db` and its `-wal`/`-shm`, and
  `<db>.rowmac.key`), relay logs, A2A state files, cursor files, and archive
  outputs. Optional `--backup-dir` copies owner-only plaintext originals before
  replacement.
- `synapse encrypt-key rekey --old-key <path> --new-key <path> ...` rotates
  already encrypted profile files and refuses missed plaintext files so rotation
  cannot hide an incomplete migration.
- `synapse encrypt-key backup --key <path> --backup-dir <dir> ...` holds
  `<db>.writer.lock` for every `--sqlite-db` (refusing a live hub so the bundle
  cannot capture a torn SQLite/WAL snapshot) and writes an owner-only recovery
  bundle covering the whole store family (`<db>`, `-wal`/`-shm`, checkpoint
  store, message-auth replay store, and encrypted `<db>.rowmac.key`) plus any
  other selected surfaces. It holds an exact copy of each encrypted file and a
  manifest that binds every copy by SHA-256 and is sealed with the profile key.
  The profile encryption key material is deliberately excluded.
- `synapse encrypt-key restore --key <path> --manifest <manifest.json> ...` takes
  the same surface flags as `backup` and restores the bundle onto exactly those
  files. It writes only after the seal, every copy's digest and every envelope
  have been verified.
- The AES-GCM primitive comes from the optional `cryptography` dependency
  (`pip install synapse-channel[encryption]`); the package still imports without
  it, and an encryption attempt without it raises a clear install hint.

The implemented profile is whole-file operator encryption. It is intended for
cold migration, rekey, backup, restore, and fail-safe startup checks around the
real files Synapse already writes. Transparent live database opening is not
implemented for this whole-file profile because SQLite must keep a database file
open while it writes pages and WAL frames.

### Live hub event store (SQLCipher)

When SQLite reports a competing transaction during a plaintext open, the command
reports `event_store_busy`. Retry after the transaction finishes. Python callers
can identify this condition with `synapse_channel.core.errors.error_code(exc)`. Opening a
keyed store through plaintext SQLite still produces the `--db-key-file` hint.

The live `synapse hub --db` store can use **SQLCipher page encryption** so the
main database, WAL, and indexes stay ciphertext on disk while the hub holds the
file open:

```bash
pip install 'synapse-channel[sqlcipher]'   # or sqlcipher3==0.6.5
synapse encrypt-key generate ~/synapse/hub.key
# new store:
synapse hub --db ~/synapse/hub.db --db-key-file ~/synapse/hub.key
# migrate an existing plaintext store (hub stopped; destination must not exist):
synapse encrypt-key migrate-sqlcipher \
  --key ~/synapse/hub.key \
  --source ~/synapse/hub-plain.db \
  --destination ~/synapse/hub.db
```

Rotate an existing encrypted store (hub stopped) using SQLCipher
``PRAGMA rekey``:

```bash
synapse encrypt-key generate ~/synapse/hub.key.new
# Preferred top-level form:
synapse sqlcipher rekey \
  --db ~/synapse/hub.db \
  --old-key ~/synapse/hub.key \
  --new-key ~/synapse/hub.key.new
# Equivalent legacy form: synapse encrypt-key rekey-sqlcipher ...
mv ~/synapse/hub.key.new ~/synapse/hub.key
synapse hub --db ~/synapse/hub.db --db-key-file ~/synapse/hub.key
```

The rekey rotates the replay store beside the event store too: under
`--require-message-auth` the hub keeps `<db>.message-auth.db` under the same
`--db-key-file`, so both change key together. Each store must open with the old
key before anything changes, and when the event store fails after the replay
store has turned, the replay store is turned back. A replay store kept elsewhere
with `--message-auth-replay-db` takes its own `synapse sqlcipher rekey --db PATH`.

Read the same store without decrypting offline copies:

```bash
synapse ingest ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse event-query ~/synapse/hub.db --db-key-file ~/synapse/hub.key 'task T timeline'
synapse postmortem ~/synapse/hub.db --db-key-file ~/synapse/hub.key T
synapse merkle root ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse causality causes ~/synapse/hub.db --db-key-file ~/synapse/hub.key 1
synapse accounting report ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse memory-recall ~/synapse/hub.db --db-key-file ~/synapse/hub.key 'probe'
synapse debug ~/synapse/hub.db --db-key-file ~/synapse/hub.key --fork-at 1
synapse reproduce ~/synapse/hub.db --db-key-file ~/synapse/hub.key T
synapse approval status ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse trust-graph ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse ttl-advice ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse cross-repo ~/repos --db ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse participant costs ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse route-task T --event-store ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse multihub observe --peer-db ~/peer/hub.db --db-key-file ~/peer/hub.key
synapse reliability ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse workflow contention wf.json ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse causality contention ~/synapse/hub.db --db-key-file ~/synapse/hub.key
# MCP: synapse_route_task(..., event_store=..., event_store_key_file=...)
# MCP: synapse_memory_recall(event_store=..., event_store_key_file=..., query=...)
synapse sandbox run tool.wasm --manifest m.json --approve \
  --attest ~/synapse/hub.db --db-key-file ~/synapse/hub.key
synapse dashboard --feeds-db ~/synapse/hub.db --feeds-db-key-file ~/synapse/hub.key
```

Doctor can verify the key opens the store:

```bash
synapse doctor --db-path ~/synapse/hub.db --db-key-file ~/synapse/hub.key
```

Without `[sqlcipher]` the base install keeps its WebSocket transport dependency
on Python 3.11 or newer, and `--db-key-file`
fails closed with an install hint. Whole-file AES-GCM envelopes still apply to
relay logs, A2A state, cursors, and archives — they are complementary, not a
substitute for page encryption of a live open database. SQLCipher protects
offline copies of the event store; it does not protect a running hub's RAM and
does not replace filesystem permissions.

## Storage scope

The first design must cover every local surface that can contain coordination
content:

- **SQLite event store** files created by `synapse hub --db`.
- **WAL and SHM sidecars** that SQLite writes next to the event store.
- **Relay logs** written by `--relay-log` or relay workflows.
- **A2A state files** created by `synapse a2a-serve --state-file`.
- **Cursor files** used by relay, ingest, or other replay consumers.
- **Archive reports** written by compaction or postmortem workflows.
- **Temporary files** used during atomic writes, bridge state updates, report
  generation, and backup staging.
- **Backups** produced by SQLite online backup, filesystem copy, or operator
  archive jobs.

Generated documentation, public examples, and ordinary source checkouts are out
of scope unless they embed private event-log material.

## Key model

Key profiles have separate activation and qualification boundaries:

- **Passphrase**: a human-supplied passphrase unlocks the local store. Key
  derivation must use a memory-hard KDF when a dependency is available, with
  parameters recorded in metadata.
- **Platform keyring**: desktop/server key storage delegates secret wrapping to
  the OS keyring or an operator-approved secret manager.
- **File key**: automation reads a key file protected by owner-only file
  permissions, suitable for systemd user services where interactive prompts are
  impossible.
- **Wrapped key (envelope encryption)**: a random data key does the bulk AES-GCM,
  and a key-encryption key (KEK) wraps it with RFC 3394 AES-KW. The wrapped data key
  is stored on disk and unwrapped at startup. Because only the KEK changes when it
  rotates (or moves into hardware), **no encrypted data is re-written** — the data key
  underneath is unchanged. The wrapped-key file records which `backend` produced it,
  and backends are pluggable:
  - `synapse encrypt-key generate-wrapped` derives the KEK from a passphrase in
    software; `synapse encrypt-key rewrap` rotates that passphrase.
  - `synapse encrypt-key generate-wrapped-pkcs11` holds the KEK on a **PKCS#11 token**
    with AES secret-key objects and `CKM_AES_KEY_WRAP` support. The backend requests
    sensitive, non-extractable AES-256 KEKs when generating them; existing KEK
    attributes remain the operator's provisioning responsibility. SoftHSM exercises
    a software interface and does not prove hardware custody. YubiKey PIV's
    [YKCS11 interface](https://developers.yubico.com/yubico-piv-tool/YKCS11/Functions_and_values.html)
    does not provide these operations and is not supported by this backend.
    Exact token, firmware and module qualification is separate. Requires the
    optional `python-pkcs11` dependency
    (`synapse-channel[pkcs11]`) and a module path via `--pkcs11-module` / `PKCS11_MODULE`.
  - `synapse encrypt-key generate-wrapped-tpm2` roots the KEK in a **TPM 2.0** device: a
    decrypt-only RSA-2048 key is derived from the TPM storage seed and wraps the data key
    with RSA-OAEP, so the RSA private key never leaves the chip. The optional `tpm2-pytss`
    dependency (`synapse-channel[tpm2]`) and a TPM interface via `--tcti` / `TPM2_TCTI`
    (default the in-kernel resource manager `device:/dev/tpmrm0`).
  - `synapse encrypt-key generate-wrapped-cloud-hsm` wraps under a **cloud HSM / cloud KMS**
    key-encryption key. Providers:
    - `local-aes-kw` — AES-KW under an owner-only 32-byte master key file (offline tests,
      air-gapped drills, CI).
    - `aws-kms` — optional `boto3` (`synapse-channel[cloud-hsm]`) calling KMS Encrypt/Decrypt
      so the customer master key never leaves AWS (`--kms-key-id`, optional `--region`,
      repeatable `--encryption-context KEY=VALUE` merged with the default
      `synapse_channel:purpose=at-rest-dek` AAD binding, and repeatable `--replica REGION=KEY_ID`
      to wrap the same data key for multi-region failover). Callers may pass
      `expected_encryption_context` to `cipher_from_wrapped_key_file_cloud_hsm` to enforce
      required context pairs before any KMS call and refuse downgrade from legacy context-less
      wrapped key files.
    Network HSMs that expose PKCS#11 continue to use `generate-wrapped-pkcs11`.

### Key escrow and recovery

Lost-key recovery is impossible unless the operator planned for it. Threshold (Shamir)
escrow over GF(2^8) splits a raw 32-byte at-rest key (or `<db>.rowmac.key` with
`--key-kind row_mac_key`) into `n` version-2 shares with threshold `k`, plus a
non-secret operator manifest (`escrow-manifest.json`):

```bash
synapse encrypt-key escrow-split \
  --key ~/.config/synapse/at-rest.key \
  --threshold 3 --shares 5 \
  --out-dir ~/synapse/escrow-shares/
# Store share-01.json … share-05.json in separate custody; keep escrow-manifest.json
# apart from share custody (and record key_fingerprint_sha256 out-of-band).
synapse encrypt-key escrow-recover \
  --share ~/custody-a/share-01.json \
  --share ~/custody-b/share-03.json \
  --share ~/custody-c/share-05.json \
  --manifest ~/operator-anchor/escrow-manifest.json \
  --out ~/.config/synapse/at-rest-recovered.key
```

Every version-2 share (`synapse-at-rest-escrow-share.v2`) binds a domain-separated,
group-, kind-, and metadata-bound `key_fingerprint_sha256` (covering canonical `key_meta`,
including `kid` and `since_seq` for `row_mac_key`) and a per-share `share_digest_sha256`.
Store `escrow-manifest.json` apart from share custody so a party holding shares cannot
rewrite both the shares and the manifest together. Recovery checks each share's self-digest
before interpolation (naming any corrupted share index), verifies against `--manifest` when
provided, checks cross-share agreement, and verifies `key_fingerprint_sha256` over the
reconstructed key and metadata before writing any output file. When verifying v2 recovery
out-of-band with `--expected-key-fingerprint`, pass the domain-separated
`key_fingerprint_sha256` printed by `escrow-split` (not the raw key SHA-256). Legacy
version-1 shares lack integrity digests and are refused by default unless
`--allow-unverified-v1-escrow` and out-of-band `--expected-key-fingerprint <64-hex>`
(the raw SHA-256 of the key, v1 only) are both supplied. Any `k` distinct verified shares
reconstruct the key; fewer than `k` reveal nothing. Recovery writes a **new** key file —
it never bypasses encryption. The live hub never reads share files automatically.

<a id="hardware-attestation"></a>

### Software statement verification

The `attest-*` commands verify an operator HMAC statement containing a nonce
and declared PCR values. They collect no platform measurements and verify no
hardware TPM quote, AK signature, EK trust chain or measured boot state. The
software statement is separate from whichever KEK backend an operator selects:

```bash
synapse encrypt-key attest-policy-create \
  --policy-id seat-a \
  --pcr 0=<sha256-hex> --pcr 7=<sha256-hex> \
  ~/.config/synapse/attest-policy.json
synapse encrypt-key attest-create \
  --policy ~/.config/synapse/attest-policy.json \
  ~/.config/synapse/attest-evidence.json
synapse encrypt-key attest-verify \
  --policy ~/.config/synapse/attest-policy.json \
  --evidence ~/.config/synapse/attest-evidence.json
```

The implemented path uses HMAC-SHA256 with a 32-byte operator policy key.
Without `attest-create --pcr`, the statement copies the policy's expected
values; it is a self-check, not evidence that the host measured those values.
The historical `tpm2-quote` tag also uses HMAC with a 32-byte key. Other
trust-anchor forms are refused; installing TPM libraries does not enable a
quote verifier in this gate.

A nonce is included in the signed statement, but verification does not match
a verifier-issued challenge, consume it, or check evidence age. The same
statement can verify repeatedly. Success therefore establishes the operator
HMAC and policy-value match only. The CLI reports this software boundary.
Genuine hardware quote verification and verifier-owned freshness/replay
custody remain unimplemented and must not be inferred from the algorithm tag
or from using a TPM KEK backend.

Key storage must be explicit. Synapse should never silently write an encryption
key next to the encrypted database with broad permissions. A doctor check should
verify key-file ownership and mode before an encrypted hub starts.

## Rotation and metadata

Key rotation should create a new encrypted copy, verify it, then swap atomically:

1. Verify the old key file with `synapse encrypt-key check`.
2. Generate and verify the new key with `synapse encrypt-key generate` and
   `synapse encrypt-key check`.
3. Stop writers for whole-file surfaces before migration or rotation. For
   SQLite stores, include the main database plus any `-wal` and `-shm` sidecars.
4. Run `synapse encrypt-key profile --key OLD --require-encrypted ...` to prove
   the selected existing files are encrypted before rotation.
5. Run `synapse encrypt-key rekey --old-key OLD --new-key NEW --backup-dir
   ./rekey-backup ...`. The command authenticates old envelopes, writes new
   envelopes atomically, and keeps owner-only old-envelope copies when
   `--backup-dir` is provided.
6. Run `synapse encrypt-key profile --key NEW --require-encrypted ...` before
   restarting the runtime.

The backup manifest, schema `synapse-at-rest-backup.v2`, records for each file
its storage role, its original source path, the bare name of its copy inside the
bundle, and the SHA-256 of that copy. It stores no raw key material.

- **The seal.** It is an at-rest envelope under the profile key over the SHA-256
  of the compact, key-sorted JSON of the schema and the file list, so editing any
  entry breaks it.
- **What this catches.** A copy replaced by another valid envelope under the
  same key, such as an older backup of the same file or another surface's file,
  decrypts. Its digest still differs, so restore refuses it, and a manifest
  edited to match the new copy fails its seal.
- **Older manifests.** A `synapse-at-rest-backup.v1` manifest bound no copy
  digest, so restore refuses it; take a new backup. Its copies are ordinary
  envelope files and stay readable with the key.

Future platform-keyring profiles can add key ids and KDF metadata without
changing the envelope bytes.

### AES-GCM message limit

AES-GCM with random 96-bit nonces carries a per-key safety bound: after roughly
`2**32` messages the probability of a nonce repeating climbs past the `2**-32`
threshold, which would weaken confidentiality. `AtRestCipher` counts the messages
it seals (exposed as `encrypted_count`), logs a one-time warning once it passes
fifteen-sixteenths of that limit, and raises `AtRestKeyExhausted` rather than
encrypt beyond it. The correct response is a key rotation (rekey, above).

By default the count lives in memory (`InMemoryMessageCounter`) and resets when
the process restarts or the key is reloaded, so it guards a single long-running
hub rather than a key's cumulative lifetime. For a key whose count must survive
restarts, pass a `PersistentMessageCounter`: it persists the count to a sidecar
file and is crash-safe by reserving a batch ahead of use, so a crash resumes at
or above the true count and never under-counts into a nonce collision. That
counter is **single-writer** — it holds no inter-process lock, so exactly one
live hub process may own a given key and its sidecar; a genuine multi-writer
deployment would need inter-process file locking, which is out of scope here.

## Backup recovery

JSON readers for backup manifests, wrapped-key metadata, escrow documents,
and software attestation policy and evidence files refuse nesting beyond 512
array or object levels.

Backup recovery must be boring and documented:

- A backup bundle includes encrypted store files and `manifest.json`.
- The key material is backed up separately from the encrypted data; the manifest
  never contains the raw key.
- `synapse encrypt-key restore --key KEY --manifest manifest.json ...` takes the
  surface flags of the profile to restore.
  - It verifies the manifest seal.
  - It reads each copy only as a regular file inside the bundle directory, not
    through a link, and checks the copy's SHA-256.
  - It authenticates every envelope before it writes anything.
  - A manifest naming a file outside the given profile is refused before any
    write.
- Restoring an older bundle as a whole remains the operator's choice. Mixing
  copies between bundles or between files is refused.
- Restored files are written owner-only.
- For SQLite event stores, recovery replay should be checked after restore by
  opening the event store with the normal `synapse hub --db` or read-side CLI
  after the operator has restored/decrypted the cold envelope into the expected
  runtime file.
- Lost-key recovery is impossible by design unless the operator has an escrowed
  passphrase, key-file backup, platform-keyring recovery path, or threshold
  escrow shares (`synapse encrypt-key escrow-split` / `escrow-recover`).

The command-line UX should state that lost-key recovery cannot decrypt the data.
It can help identify which key id is needed, but it must not imply a bypass.

## Runtime examples

Generate and verify a file key:

```bash
synapse encrypt-key generate ~/.config/synapse/at-rest.key
synapse encrypt-key check ~/.config/synapse/at-rest.key
```

Encrypt the full local profile after stopping writers:

```bash
synapse encrypt-key migrate \
  --key ~/.config/synapse/at-rest.key \
  --sqlite-db ~/synapse/hub.db \
  --relay-log ~/synapse/feed.ndjson \
  --a2a-state-file ~/synapse/a2a-state.json \
  --cursor ~/synapse/feed.cursor \
  --archive-report ~/synapse/compact-report.html \
  --backup-dir ~/synapse/at-rest-migration-backup
```

Fail closed before startup:

```bash
synapse encrypt-key profile \
  --key ~/.config/synapse/at-rest.key \
  --sqlite-db ~/synapse/hub.db \
  --relay-log ~/synapse/feed.ndjson \
  --a2a-state-file ~/synapse/a2a-state.json \
  --cursor ~/synapse/feed.cursor \
  --archive-report ~/synapse/compact-report.html \
  --require-encrypted
```

Create and restore a recovery bundle:

```bash
synapse encrypt-key backup \
  --key ~/.config/synapse/at-rest.key \
  --backup-dir ~/synapse/at-rest-backup \
  --sqlite-db ~/synapse/hub.db \
  --relay-log ~/synapse/feed.ndjson

synapse encrypt-key restore \
  --key ~/.config/synapse/at-rest.key \
  --manifest ~/synapse/at-rest-backup/manifest.json \
  --sqlite-db ~/synapse/hub.db \
  --relay-log ~/synapse/feed.ndjson
```

## Context-bound AEAD envelopes (`anulum.aead-envelope.v2`)

For field-level and secret-record encryption across services, `synapse_channel.core.aead_envelope`
implements the `anulum.aead-envelope.v2` contract (`v2:<kid>:<b64>`):

- **Wire and storage format:** strict ASCII `v2:<kid>:<b64>` using unpadded RFC 4648 §5 URL-safe
  Base64 over `nonce (12 B) || ciphertext || tag (16 B)` (AES-256-GCM; minimum 28 bytes decoded).
  Binary-column stores may store the canonical ASCII bytes directly.
- **Canonical 6-field binary AAD:** length-prefixed (`u32be`) `service`, `purpose`, `tenant_id`,
  `entity_id`, `kid`, and version byte `0x02` under domain `ANULUM:AEAD-ENVELOPE:v2\x00`. Empty,
  blank, or NUL-bearing fields (including `tenant_id`) are refused fail-closed.
- **Hub cell `service` carrier (normative):** when an envelope is bound to a hub cell, its
  `service` field **MUST** be derived forward via `hub_cell_service(cell_id)` as
  `synapse-hub:<cell_id>`, where `cell_id` matches `^[A-Za-z0-9._-]{1,64}$` and is read solely from
  authoritative local store metadata (`store_format`). Callers **MUST NEVER** parse `cell_id` back
  out of `service`; instead compute `synapse-hub:<cell_id>` from `store_format` and compare in
  constant time with `verify_hub_cell_service(service, expected_cell_id=cell_id)` (covered by the
  frozen `hub-cell-service-carrier` golden vector in `tests/fixtures/aead_envelope_v2_vectors.json`).
  Format floor 2 is where that record is authoritative. No cell means the store is
  `unassigned`: its service stays `synapse-channel`, and it peers only with
  `unassigned`.
- **Key ring and purpose separation:** an owner-only `0600` ring file (`synapse-aead-keyring.v2`)
  holds exactly one `current` key, zero or more unseal-only `previous` keys (returning
  `needs_rewrap=True`), and zero or more `retired` keys (scrubbed of key bytes and refused naming
  `kid`). Purpose keys derived from a shared root use RFC 5869 HKDF-SHA256
  (`derive_purpose_key`).
- **Nonce safety and durable per-`kid` counter:** `seal()` accepts no `nonce=` parameter and draws
  fresh 96-bit nonces from `os.urandom`. `SqliteAeadUsageCounter` enforces a soft rotation alert
  at `2**28` seals and a fail-closed hard cap (`AeadKeyExhaustedError`) at `2**30` seals across
  restarts and concurrent workers.
- **CLI workflow:** `synapse encrypt-key envelope-init`, `envelope-rotate`, `envelope-retire`,
  `envelope-seal`, and `envelope-unseal` manage ring files and envelopes directly.

## Local-first tradeoff

At-rest encryption adds operational weight: key prompts, service unlock order,
rotation procedures, backup discipline, and failure modes. The local-first
tradeoff is that single-owner default installs should stay simple, while
operators with stronger storage requirements can opt in and accept the extra
runbook.

The first implementation should prefer a small, auditable encryption boundary
over broad dependency sprawl. If strong authenticated encryption cannot be
provided without a mature dependency, the feature should remain design-only
rather than ship a custom cipher or home-grown key schedule.

## Boundaries

This profile can encrypt current event-store files as cold whole-file envelopes,
including WAL and SHM sidecars when they exist. It does not provide transparent
SQLCipher-style live encryption for the standard `sqlite3` event store. It does
not protect data while the hub is running and has decrypted state in memory. It
does not replace filesystem permissions, process isolation, or host-disk
encryption. It does not solve multi-tenant isolation, per-agent secrecy, signed
events, or network transport security.

At-rest encryption should integrate with paranoid mode as one reported hook:
paranoid mode can require encrypted storage only after the encryption feature
exists, has migration tests, and has recovery documentation. It remains separate
from [end-to-end encrypted channels](end-to-end-encrypted-channels.md), which
hide selected payload bodies from the hub while preserving visible routing
metadata.
