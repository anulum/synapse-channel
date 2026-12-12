<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# A2A conformance matrix

`synapse a2a-conformance` prints the local Agent2Agent bridge matrix. The matrix
is an inventory, not a certification: it maps the bridge to the A2A 1.0.0
operation model and keeps the remaining gates visible after each independent
client, conformance, webhook, and deployment receipt.

Task metadata includes a [scoped execution observation](execution-outcomes.md).
The bridge forwards `a2aOperationId` beside task/context IDs; a peer should echo
it to bind its reply to the exact continuation. Legacy replies retain protocol
handling with an unknown execution outcome. Neither protocol completion nor
local task cancellation verifies external effects or remote stop.

[Protocol conformance tests](protocol-conformance-tests.md) names the tests
behind each A2A and MCP feature and the protocol version each one exercises.

Comparison sources:

- A2A Protocol Specification `1.0.0`:
  <https://a2a-protocol.org/v1.0.0/specification>
- Normative A2A proto source used by the TCK pin:
  <https://github.com/a2aproject/A2A/blob/173695755607e884aa9acf8ce4feed90e32727a1/specification/a2a.proto>

## Usage

```bash
synapse a2a-conformance
synapse a2a-conformance --json
synapse a2a-conformance --status partial
```

Status labels:

| Status | Meaning |
| --- | --- |
| `supported` | Covered by the local bridge and focused repository tests. |
| `partial` | Implemented with a documented limitation or narrower local semantics. |
| `unsupported` | Not implemented by the local bridge. |
| `external` | Requires independent infrastructure, client, or operator validation. |

## Current bridge boundaries

The bridge currently exposes Agent Card discovery, HTTP+JSON/REST routes,
JSON-RPC dispatch, bridge-local task storage, local Server-Sent Events snapshots,
push-notification configuration storage, and authenticated task-scoped delivery
evidence. The matrix marks these as
`supported` or `partial` according to the local behaviour and its limits.

When `synapse a2a-serve` stops, the bridge drains its pending work and closes
the WebSocket to the hub before it shuts down the client event loop. If
cancellation interrupts the closing handshake, the bridge aborts the remaining
TCP connection and waits for the socket to close. This releases the local
socket even when the hub has yet to reply.

The HTTP+JSON edge derives exact Host authorities from the advertised endpoint
on every CLI start and enforces them before authentication and routing on every
route. A present browser Origin is independently denied unless explicitly
permitted with `--allow-origin`; origin-less clients still require the exact
Host. Direct HTTP handler construction fails closed without an advertised or
explicit trusted authority.

The optional gRPC row remains `partial` because `--grpc-port` starts only the
custom JSON-over-gRPC `SendMessage` / `GetTask` subset, not the generated
official protobuf surface. The listener is default-off. When enabled, the
integrated CLI composes the selected shared bearer, native TLS/mTLS files,
request-concurrency ceiling, one-MiB receive/send bounds, bounded JSON parser,
finite call-deadline ceiling, and stable value-free errors into gRPC. The
shared bearer is not per-client identity or a method-level ACL. See the
[current gRPC activation boundary](a2a-deployment-threat-model.md#current-grpc-activation-boundary).

For both methods, `A2AGrpcClient` raises `TypeError` if the peer returns
gRPC status `OK` with an empty body or `{}`. For `GetTask`, omit
`history_length` to read the full history, set it to zero for an empty
history or request the latest entries with a positive limit. These limits
apply only to the response.

The real-webhook row is `partial`: focused tests deliver to real local HTTPS
receivers with a test CA, follow a real 307 proxy redirect, and block a
delivery-time DNS rebinding attempt before send. Authenticated redirect tests
refuse 301/302/303, cross-origin 307/308, and every HTTPS downgrade; exact
same-origin 307/308 preserve the POST body and sensitive header under a bounded
five-redirect policy. Remote public receivers, initial authenticated-URL HTTPS
enforcement, and operator-visible deployment receipts remain external.

A persistent task store reads a UTF-8 JSON object. The
[document depth limit](protocol.md#decoder-hardening) of 512 includes
the state object, the tasks table and each task. If an update would
exceed that limit, the store keeps its previous tasks in memory and
leaves the last checkpoint on disk for the next restart.

The store takes a snapshot when you call `A2ATaskStore.append_event`.
You can edit the original event or the results of `event_history` and
`all_event_history` without changing nested task data in a later checkpoint.
When you restore a snapshot with `A2ATaskEvents.seed_history`, it replaces
the previous replay history. Each task keeps its newest events up to
`max_history_events`. An empty list clears that task's replay, so a new
subscriber receives the current task state.

With a durable store, `A2ATaskEvents.publish` appends the event before it
updates local replay or notifies subscribers. If the append fails, the
publisher receives the error and the failed event stays out of both paths.
Subscription takes the replay snapshot and registers a live reader under
one lock so an update cannot fall between those steps. If a checkpoint
fails during expiry or quota eviction, the store restores the task together
with its event history, push configurations and delivery records.

Expected push network failures follow a fixed, bounded three-attempt policy:
immediate, 0.25 seconds, then one additional second. The bridge commits the A2A
task transition before notification delivery, so exhaustion cannot rewrite task
truth. A configured state file separately commits a per-update delivery id,
per-attempt task/config ids, attempt number, value-free failure class,
retry schedule/window, and final
`succeeded` or `dead-lettered` state. URL, headers, payload, credentials, and
exception text are excluded. Authenticated operators can read this SYNAPSE
extension at `GET /tasks/{id}/pushNotificationDeliveries` or JSON-RPC
`tasks/pushNotificationDelivery/list`; this evidence is local bridge state, not
an external receiver acknowledgement or cross-replica outbox guarantee.

The deployment-threat-model row is also `partial`: the local review records the
required exposed-bridge posture for bearer auth, TLS/proxy placement, state-file
permissions, webhook egress, retention, logging, and receipts. Concrete
production deployment sign-off remains external.

The [official-client interop lane](interop.md) runs the official `a2a-sdk` against
a real bridge in CI and judges each run by the hub's journal. The rating below
changes only by a reviewed decision on that lane's evidence.

Independent interoperability is **`partial`**. On 2026-07-10 the official
`a2a-sdk==1.1.0` selected its HTTP+JSON `RestTransport` from the live Agent
Card and completed send, get, list, and cancel. The official TCK at
`5996b79` (A2A specification commit `1736957`) finished its HTTP+JSON MUST
run with 55 passed, 5 failed, and 175 skipped pytest cases; all Agent Card,
wire timestamp, version-negotiation, media-type, AIP-193 error, and unknown-task
checks exercised by the run passed. The five residual failures were
response-content scenarios (four structured artifacts + one direct Message).
These are the historical reported profile's counts. Its source identities and
missing original package/run artifacts are recorded in
[validation receipts](a2a-validation-receipts.md); they do not qualify a current
build or constitute a fresh TCK pass.

A production bridge forwards every `message:send` and `message:stream` into
SYNAPSE and returns an asynchronous working Task; request content cannot change
that. The canned answers for the residual scenarios exist only in a separate
conformance profile, enabled once at start with `synapse a2a-serve
--conformance-backend`. With it, requests that match official TCK `messageId`
prefixes (`tck-artifact-text-*`, `tck-artifact-file-*`,
`tck-artifact-file-url-*`, `tck-artifact-data-*`, `tck-message-response-*`)
or an explicit `a2aScenario` / `synapseScenario` / `scenario` metadata or
configuration value receive a direct Message or a completed Task with the
required Artifact, without forwarding. Use that profile only for a conformance
run, never on a bridge that serves real work. A fresh official TCK re-run is
optional evidence — these claims rest on in-repo residual tests of the shipped
dispatch with the profile enabled.

Outbound `synapse a2a-client` and the in-tree `synapse a2a-interop-trace` provide deterministic second
client stack for discovery, `message:send`, and `GET /tasks/{id}` over
**HTTP and HTTPS** (native TLS via `a2a-serve --tls-certfile` /
`--tls-keyfile`, with `--ca-file` or `--tls-insecure` on the client). These
clients and `a2a-serve` accept owner-only, same-descriptor
`--a2a-token-file` credentials with explicit argv-over-file precedence.
Outbound bearer-over-HTTP is refused outside a literal loopback IP unless the
operator explicitly supplies `--a2a-allow-insecure-http`. Both clients also
cap responses at one MiB, enforce 64-level nesting and 4,096 cumulative JSON
members, sanitize peer-controlled failures, and atomically write owner-only
receipts. Each client stages the file in the destination directory without
extending the requested filename. These controls do not add certificate pinning or outbound
client-certificate identity. These receipts are not certification or full
conformance. An outbound
external-server pass, public webhook, reverse-proxy production sign-off,
durable-history, and operator receipts remain open — record them with
[A2A bridge validation receipts](a2a-validation-receipts.md).

### Check a local HTTPS trace

For a bridge listening on the loopback address with a certificate valid for
that address, run the trace with its issuing CA.

```sh
synapse a2a-interop-trace --host 127.0.0.1 --port 8877 --scheme https \
  --ca-file issuer.pem --message "check delivery" --output receipt.json
```

Compare `task_lifecycle.task_id` in the receipt with `metadata.a2aTaskId` on
the worker's chat. The command sends a real task before writing the receipt.
If the write fails, check the worker's inbox before retrying. A second run
can deliver another task.
