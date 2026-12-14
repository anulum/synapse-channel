<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
Copyright Concepts 1996-2026 Miroslav Sotek. All rights reserved.
Copyright Code 2020-2026 Miroslav Sotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# TypeScript/JavaScript client

The official TypeScript/JavaScript client lives in `clients/js`. Unlike the
read-only [Go client](go-client.md), it speaks the WebSocket mutation protocol:
chat, claims, releases, board reads, presence, and receipts. It runs unchanged in
environments that expose a compatible global `WebSocket`, or with an explicit
`webSocketFactory`. The package declares Node 20+ as its engine floor; that
floor alone does not establish global-WebSocket availability. Host/runtime
interop needs its own qualification. The package has no runtime dependencies.

## Install

```bash
npm install @anulum/synapse-channel
```

## Connect and coordinate in Node

```ts
import { SynapseClient, MessageType } from "@anulum/synapse-channel";

const name = "SYNAPSE-CHANNEL/web-agent";
const task = "synapse-channel:web";
const token = process.env.SYNAPSE_TOKEN;
const client = new SynapseClient({
  uri: "ws://127.0.0.1:8876",
  name,
  ...(token ? { token } : {}),
});

client.on(MessageType.Chat, (m) => console.log(`${m.sender}: ${m.payload}`));
client.on(MessageType.ClaimGranted, (m) => {
  if (m.task_id === task && m.owner === name && typeof m.epoch === "number") {
    client.requestBoard();
    client.release(task, m.epoch);
  }
});
client.on(MessageType.ReleaseGranted, (m) => {
  if (m.task_id === task) client.close();
});
await client.connect();

client.chat("hello", { target: "all" });
client.claim(task, ["src/web/client.ts"]);
```

This example uses Node's environment API. Browser applications supply their own
configuration; `process.env` is not a browser API. Claim paths above are literal
files, not glob patterns.
Release waits for this client's matching grant and epoch. The caller still
needs explicit handling for denial, disconnect and missing replies.

## Stream metadata

`send(..., { extra })` and inbound callbacks preserve additional stream fields.
`stream_seq` orders frames within a stream; `seq` on a journal-backed hub is
the durable row cursor. Keep both meanings separate when reading live messages
or a paged durable inbox. The SDK forwards these fields but supplies no stream
reassembly, deadline or upstream cancellation engine. Bounded reassembly,
`ttl_seconds` deadline checks, automatic terminal `abort` frames and bounded
upstream cancellation belong to the Python `StreamProducer`/`StreamConsumer`
and `agent.stream_reply` profile. See [streaming](streaming.md).

`claim(taskId, paths, pathIdentity?)` also accepts the version-1
`ClaimScopeIdentity` exported by the package. This is an additive transport
type for bridges that already used the Python Git/filesystem resolver; the
dependency-free browser client deliberately does not inspect a local repository
or invent canonical values. When present, its canonical `worktree_path` is also
sent as the ordinary `worktree` field so the hub validates the full display
scope. Omit the third argument when no trusted local
resolver is available. The hub then retains legacy literal-path comparison.

`connect()` opens the socket, sends the registration heartbeat (with the token
when one is configured), and resolves once the hub returns its welcome; it
rejects if the hub closes the socket before welcoming the identity, if no
welcome arrives within `readyTimeoutMs`, or if `close()` is called first.

Each `connect()` is one socket generation. `isReady` is true only while that
socket is open and welcomed: a hub close, a transport error, a welcome timeout
or `close()` all leave the client not ready, stop the heartbeat and detach the
socket, so the same instance can `connect()` again and receives a fresh welcome.
Callbacks from a superseded socket are ignored. A `connect()` while a socket is
already open or pending rejects; `close()` it first.

## Scope and boundaries

For release recovery, call `prepareRelease(taskId, epoch?, idemKey?)` with a unique
key before sending. Retain the prepared epoch and canonical semantic SHA-256
digest: sorted ASCII JSON keys, compact separators, non-ASCII characters escaped
as `\uXXXX`, excluding `timestamp`, `client_timestamp`, `auth`, and `signature`.
Send with `release(taskId, prepared.epoch, idemKey)`. That call proves only a send.
Preparation and confirmation use the hub's Python whitespace rules for task
ids, including NEL while preserving BOM, and Unicode fingerprints use ASCII
JSON escapes. The prepared epoch is typed as an optional number for TS callers.

`requestReleaseConfirmation(taskId, operationId, requestDigest, requestId)` reads
the original result without another mutation. Match the hub sender, your target
and request id; accept only `release_confirmation.status === "confirmed"` with
the original task, owner, key, digest and valid receipt. Unknown and ordinary
legacy snapshots remain uncertain. Confirmation is historical and does not free
a newer claim. The [wire contract](protocol.md#release-receipts) and
[manual CLI workflow](cli.md) define the same recovery semantics as Python.

The optional [scoped attachment API](attachments.md) uses wire version four.
Configure `signRegistration` with a bound identity signer and `signAttachment`
with a per-message signer, then call `attachment(MessageType.AttachmentBegin,
fields)` and subscribe to `MessageType.AttachmentResult`. The client refuses
these requests without a version-four welcome or an attachment signer. The
caller supplies the credential-backed signing callbacks; the dependency-free
client does not manage private keys.

A hub started with `--require-signed-frames` says so in its welcome
(`"frame_signatures": "required"`). Configure `frameSigner` with the key that
signs the registration: `{ keyId, sign(message) }`, where `sign` returns the
raw Ed25519 signature of the bytes it is given. The client then signs every
frame after registration for that connection: it binds each frame to the
hub, the connection's session nonce and a sequence from one, and covers the
per-message `auth` envelope when one is attached. In Node,
`sign: (message) => new Uint8Array(crypto.sign(null, message, privateKey))`
is enough. Without `frameSigner`, `connect()` to such a hub rejects. A frame
the hub could not verify is refused with `FrameCanonicalError` before it is
sent: a non-finite number, a lone surrogate, or a whole number below 1e21
beyond ±(2**53 − 1), which the hub would read as an out-of-range integer.
The canonical bytes are RFC 8785 and reproduce the shared vectors in
`tests/fixtures/frame_signature_vectors.json`, signature included.

The client implements the agent-side envelope and the connection lifecycle:
registration, keepalive heartbeats, typed send helpers, and inbound dispatch by
`MessageType`. It does not run the hub, does not enforce ACLs, and does not verify
per-message authentication — those are hub-side. On a secured or ACL-enforcing
hub, supply the connect `token`; namespace authorisation still depends on the hub
binding the sender, so use a token (and per-message auth) on an exposed hub.

It is a separate npm package and does not ship inside the Python `synapse-channel`
distribution.
