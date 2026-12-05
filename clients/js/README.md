<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
Copyright Concepts 1996-2026 Miroslav Sotek. All rights reserved.
Copyright Code 2020-2026 Miroslav Sotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# SYNAPSE CHANNEL TypeScript/JavaScript client

Official typed WebSocket client for the coordination hub. Unlike the read-only Go
client, this client speaks the WebSocket mutation protocol: chat, claims,
releases, board reads, presence, and receipts. It needs a compatible global
`WebSocket` or an explicit `webSocketFactory`. The declared Node 20+ engine
floor does not itself establish global-WebSocket availability. The package
has no runtime dependencies; interoperability is qualified per runtime.

## Install

```bash
npm install @anulum/synapse-channel
```

## Use in Node with a compatible WebSocket

```ts
import { SynapseClient, MessageType } from "@anulum/synapse-channel";

const name = "SYNAPSE-CHANNEL/web-agent";
const task = "synapse-channel:web";
const token = process.env.SYNAPSE_TOKEN;
const client = new SynapseClient({
  uri: "ws://127.0.0.1:8876",
  name,
  ...(token ? { token } : {}), // omit for an open loopback hub
});

client.on(MessageType.Chat, (message) => {
  console.log(`${message.sender}: ${message.payload}`);
});
client.on(MessageType.ClaimDenied, (message) => {
  console.warn("claim denied:", message.payload);
});
client.on(MessageType.ClaimGranted, (message) => {
  if (message.task_id === task && message.owner === name && typeof message.epoch === "number") {
    client.requestBoard();
    client.release(task, message.epoch);
  }
});
client.on(MessageType.ReleaseGranted, (message) => {
  if (message.task_id === task) client.close();
});

await client.connect(); // resolves when the hub welcomes the registration

client.chat("hello from Node", { target: "all" });
client.claim(task, ["src/web/client.ts"]); // literal file, not a glob pattern
```

Browser applications supply their own configuration; `process.env` is a Node
API. Release waits for this client's matching grant and its epoch. The caller
must handle denial, disconnect and missing replies as separate outcomes.

## Stream metadata

`send(..., { extra })` and incoming callbacks preserve additional fields.
For streams, `stream_seq` is the frame counter; journal-backed `seq` is the
durable row cursor. Do not use that cursor to infer a missing stream counter.
The SDK forwards metadata but has no stream reassembly, deadline or upstream
cancellation engine. See [streaming](../../docs/streaming.md).

## API

- `new SynapseClient({ uri, name, token?, takeover?, heartbeatIntervalMs?, readyTimeoutMs? })`
- `connect(): Promise<void>` — opens the socket, registers the identity, resolves on the hub welcome.
  One call is one socket generation: after a hub close, error, welcome timeout or `close()` the
  client is not ready and the same instance may `connect()` again; a call while a socket is open
  or pending rejects.
- `on(type, handler)` / `onMessage(handler)` — subscribe by `MessageType` or to every frame; each returns an unsubscribe function.
- `chat(payload, { target?, channel?, priority? })`,
  `claim(taskId, paths?, pathIdentity?, { taskOnly? })`, `release(taskId, epoch?, idemKey?)` (names the lease epoch from its own grant, as `--require-fencing-epoch` requires). The
  optional `ClaimScopeIdentity` is for bridges carrying output from the trusted
  Python Git/filesystem resolver; its worktree path is sent automatically. Omit
  it rather than inventing canonical values. A claim without paths covers the
  whole worktree named by `pathIdentity`. `{ taskOnly: true }` locks the task id
  alone with no file scope, like `synapse lock`. A claim with neither throws.
- `requestBoard()`, `requestWho()`, `requestState()`.
- `prepareRelease(taskId, epoch?, idemKey?)` returns the exact envelope without
  sending. Retain its unique key and canonical semantic SHA-256 digest before
  sending with the retained epoch. Returning from `release()` proves only a send.
- `requestReleaseConfirmation(taskId, operationId, requestDigest, requestId)`
  sends a private read-only query. Match the hub, target, request id, key, digest,
  owner/task and receipt; only `release_confirmation.status === "confirmed"`
  proves that historical operation. An ordinary legacy snapshot or unknown
  projection never confirms it. No mutation is repeated. See the
  [wire contract](../../docs/protocol.md#release-receipts).
- `attachment(type, fields)` sends a version-four scoped attachment request.
  Configure `signRegistration` with an enrolled identity signer and
  `signAttachment` with the Hub's per-message HMAC signer. The callbacks sign
  complete envelopes; the client refuses attachment requests to older hubs or
  without `signAttachment`. Results arrive through `on(MessageType.AttachmentResult, ...)`.
  See the [wire contract](../../docs/attachments.md).
- `frameSigner: { keyId, sign(message) }` signs every frame after registration
  when the hub requires signed frames (`--require-signed-frames`); `sign`
  returns the raw Ed25519 signature, for example
  `(message) => new Uint8Array(crypto.sign(null, message, privateKey))` in Node.
  Use the key that signs the registration. Without it, `connect()` to such a
  hub rejects. See [the JS client guide](../../docs/js-client.md).
- `send(type, { target?, payload?, extra? })` for any other protocol frame.
- `close()` — closes the socket, stops heartbeats, leaves `isReady` false and rejects a
  `connect()` still awaiting its welcome.

## Develop

```bash
cd clients/js
npm install
npm run typecheck   # strict tsc
npm test            # vitest
npm run build       # emit dist/
```

This client is a separate npm package; it does not ship inside the Python
`synapse-channel` distribution.

For real-protocol integration, use Node 22+ and a Python interpreter with the
repository's Python dependencies installed:

```bash
SYNAPSE_TEST_PYTHON=../../.venv/bin/python npm run test:integration
```

This builds the SDK and starts a temporary authenticated Python hub on an
OS-assigned loopback port. It checks rejected authentication, directed chat,
conflicting claims, release, snapshots, and reconnecting the same client.
The fixture uses checkout source, a temporary SQLite journal, and no running
Synapse service or user data. It also exercises exact durable release proof,
foreign-owner and changed-digest refusals. Its child process and temporary
journal are removed after the test.
The journal-backed stream journey also checks independent frame/row counters
on live delivery and durable inbox replay after a mid-stream cursor.

The `clients-js` CI workflow runs this check with Node 26.14.0 and Python 3.12,
alongside type checking and unit tests. Changes to the Python source, package
configuration, or its hash-locked test dependencies also trigger the workflow.

### Reconnect after close

`close()` clears readiness immediately. A subsequent `connect()` waits for the
previous WebSocket close event before registering the same name again. If that
close is not observed within five seconds, reconnect rejects; the client does
not request a takeover or weaken hub ownership checks. A later actual close
event makes the instance reusable. A second `close()` cancels a queued reconnect.
