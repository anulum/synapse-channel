<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# A2A deployment threat model

This review covers the `synapse a2a-serve` HTTP+JSON edge and its optional gRPC
listener. It is a deployment checklist and threat model for the bridge surface;
it is not an external A2A interoperability receipt and it is not a production
operator sign-off.

## Scope

In scope:

- Agent Card discovery, task routes, JSON-RPC, streaming, and push-notification
  configuration routes served by `synapse a2a-serve`.
- The optional JSON-over-gRPC `SendMessage` and `GetTask` methods enabled by
  `--grpc-port`.
- A reverse proxy or native process bind that exposes the A2A bridge to other
  hosts.
- Local bridge state written through `--state-file`.
- Outbound webhook delivery from the bridge to configured receiver URLs.
- Logs and receipts produced around the bridge boundary.

Out of scope:

- The core hub's WebSocket transport threat model; see
  [Deployment](deployment.md) and [Signed events and mTLS](signed-events-mtls.md).
- Third-party A2A client/server conformance.
- Public webhook receiver validation behind production TLS infrastructure.

## Assets

| Asset | Why it matters | Required handling |
| --- | --- | --- |
| A2A bearer token | Protects task, RPC, extended-card, and push-config routes. | Put it in an owner-only file and enable `--bearer-auth --a2a-token-file PATH` with native HTTPS (`--tls-certfile` / `--tls-keyfile`) or a loopback bind behind a TLS-terminating proxy. Explicit `--a2a-token` wins but is process-visible. Use `--insecure-off-loopback` only when accepting cleartext serving traffic. |
| Hub token | Lets the bridge connect to a secured Synapse hub. | Prefer an owner-only global `--token-file` or the existing `SYNAPSE_TOKEN` environment input. The `--token` compatibility form exposes the value in process arguments. |
| Task payloads and artifacts | May carry operator or agent data. | Keep bridge state local, bounded, and owner-readable only. |
| A2A state file | Persists task, push-config, and credential-free push-attempt state across restart. | Store it on a local trusted filesystem; rely on owner-only temp/state writes. |
| Webhook URLs and headers | Control bridge egress to external receivers. | Treat them as egress policy inputs; keep SSRF checks enabled. |
| Access logs and validation receipts | Record deployment observations and can reveal metadata; provenance and scope require separate validation. | Record route, status, timing, and decision; avoid payload and token logging. |

## Trust Boundaries

| Boundary | Main risk | Shipped control | Operator duty |
| --- | --- | --- | --- |
| A2A client -> reverse proxy -> bridge | Untrusted clients submit task or push-config requests. | Every route first requires an exact Host authority derived from `--endpoint-url`; every present Origin requires an explicit exact allow-list entry. Non-loopback bind refuses without bearer auth; non-loopback bind with bearer over plaintext HTTP also refuses unless native TLS or `--insecure-off-loopback` is set (same rule as the hub bind). | Preserve the advertised Host at the proxy; configure each browser Origin explicitly; prefer loopback + proxy TLS, or native `--tls-certfile`/`--tls-keyfile`; require bearer auth for protected routes. |
| Outbound A2A client -> peer | The two shipped clients buffer and parse peer-controlled HTTP responses, then may persist receipts containing task/message data. | Each response is capped at one MiB, decoded with a 64-level nesting guard and 4,096-member cumulative shape ceiling, and reduced to value-free kinds on malformed/wrong-shape failures. Receipt files are written owner-only and atomically using short, independent temporary names in the destination directory. | Use HTTPS for remote peers. These controls do not provide certificate pinning or outbound client-certificate identity. |
| A2A gRPC client -> bridge | The optional listener can submit messages and read tasks. | `--grpc-port` is absent by default. When enabled, the CLI composes its shared bearer, native TLS/mTLS files, concurrency ceiling, one-MiB message bounds, bounded JSON parser, finite deadline ceiling, and stable errors into gRPC. | Supply the bearer and a deadline from every client. Use native TLS/mTLS or an explicitly configured gRPC-capable TLS proxy for exposure; the shared bearer is not per-client identity. |
| Bridge -> Synapse hub | Bridge forwards task text/data/file parts into Synapse chat. | Bridge uses the configured hub URI and optional hub token. | Point the bridge only at the intended hub and target. |
| Bridge -> webhook receiver | A client can configure outbound webhook targets. | Delivery resolves each target once and pins the connection to that validated address (no re-resolve between check and connect), admits only globally routable destinations, and applies the same policy to redirects. Authenticated 301/302/303, cross-origin sensitive 307/308, every HTTPS downgrade, and chains beyond five redirects fail closed before the next request. Expected failures follow a fixed three-attempt 0.25/1-second retry schedule and end in a separate durable dead letter. Webhook publication runs after releasing the task-correlation lock on reply completion, cancellation, and timeout expiry so a slow or retrying receiver cannot stall concurrent task transitions. | Permit only receiver domains that match the deployment policy; use HTTPS for every authenticated initial URL; review redirects and the authenticated delivery-evidence route. |
| Bridge -> local filesystem | State persistence can leak task metadata if permissions are loose. | A2A state and temp files are owner-only and writes replace atomically. | Place `--state-file` on a trusted local disk, not a shared web root. |
| Bridge logs -> operators | Logs can leak bearer tokens or task payloads. | The stdlib handler suppresses default access logging. | If a proxy logs requests, redact `Authorization` and avoid body logging. |

## Current gRPC activation boundary

`--grpc-port` is absent by default and requires the optional `a2a-grpc` extra.
When enabled, the integrated `synapse a2a-serve` command starts the
`synapse.a2a.v1.A2ABridge` JSON-over-gRPC service on the same `--host` and
advertises `grpcs://` when native TLS is selected and `grpc://` otherwise.

The CLI composes `--bearer-auth` and the resolved
`--a2a-token-file`/`--a2a-token`, the native TLS certificate/key,
the optional mTLS client CA, `--max-concurrent-requests`, and
`--request-read-timeout` into a typed gRPC policy. Missing or wrong bearer
metadata is refused before either method reaches the bridge. Requests and
responses are capped at one MiB; JSON nesting uses the same bounded parser as
the hub/HTTP edge; `maximum_concurrent_rpcs` enforces admission and recovers
capacity after a call exits; every call must include a finite deadline no
longer than the configured ceiling; pending hub work is cancelled when that
deadline expires; and errors contain stable value-free details. The shipped
client applies a finite deadline and accepts bearer and channel credentials
explicitly. It rejects an empty body or `{}` even when the peer reports
`OK`. An empty reply leaves the outcome of a send unknown. Check the
task state before retrying to avoid duplicate work.

Host/Origin policy is specific to the HTTP/browser boundary and is not a gRPC
authentication mechanism. The shared bearer authorises both shipped methods;
it does not establish per-client identity or a method-level ACL. A
TLS-terminating HTTP reverse proxy protects gRPC only if it is separately
configured to proxy the gRPC listener.
This binding is a custom two-method JSON-over-gRPC subset, not the generated
official A2A protobuf contract. It remains `partial`; do not claim official
interoperability or certification from the policy repair.

### Effective gRPC profile matrix

| Operator profile | gRPC result | Effective security boundary |
| --- | --- | --- |
| No `--grpc-port` | No gRPC listener or advertised interface | Safe default; capability remains installed but inactive. |
| Loopback + `--grpc-port`, no bearer/TLS | Explicit plaintext local listener | One-MiB bounds, parser, admission, deadlines, cancellation, and stable errors apply; every local process remains inside the trust boundary. |
| Loopback + bearer | Plaintext listener requiring bearer metadata | Missing, wrong, empty, or duplicate bearer metadata is refused before bridge effects; use TLS as well if traffic crosses a transport boundary. |
| Native TLS + bearer | `grpcs://` listener requiring trusted server TLS and bearer metadata | Plaintext clients fail; bearer remains a shared credential. |
| Native mTLS + bearer | `grpcs://` listener requiring a client certificate rooted in the configured CA plus bearer metadata | Missing or untrusted client certificates fail during transport setup; the bearer still authorises both shipped methods. |
| Non-loopback without the existing HTTP exposure prerequisites | Startup refused before listener creation | Same fail-closed bind gate as the HTTP edge. |
| Explicit `--insecure-off-loopback` override | Selected downgrade is allowed and warned | gRPC still applies bounds, deadlines, cancellation, and stable errors, but plaintext/no-bearer traffic is not made secure by those resource controls. |

## Required Exposed-Bridge Posture

Use this posture before accepting traffic from any host other than the local
operator machine. This reverse-proxy example protects the HTTP+JSON listener.
Add `--grpc-port` only when the proxy is also configured for gRPC and forwards
the bearer metadata, or use native TLS/mTLS for both listeners:

```bash
synapse a2a-serve \
  --token-file /run/secrets/synapse-hub-token \
  --uri ws://127.0.0.1:8876 \
  --host 127.0.0.1 \
  --port 8877 \
  --endpoint-url https://agent.example.com/a2a/v1 \
  --bearer-auth \
  --a2a-token-file /run/secrets/synapse-a2a \
  --state-file /var/lib/synapse-channel/a2a-state.json \
  --task-timeout 300 \
  --subscribe-timeout 10
```

Put a TLS-terminating reverse proxy in front of the loopback bridge, **or** bind
with native HTTPS:

```bash
synapse a2a-serve \
  --host 0.0.0.0 \
  --port 8877 \
  --endpoint-url https://agent.example.com/a2a/v1 \
  --bearer-auth \
  --a2a-token-file /run/secrets/synapse-a2a \
  --tls-certfile /etc/synapse/a2a-fullchain.pem \
  --tls-keyfile /etc/synapse/a2a-privkey.pem
```

Binding off loopback with `--bearer-auth` but **without** native TLS still presents
the bearer over plaintext HTTP, so the process refuses that posture unless you
pass `--insecure-off-loopback`. Do not use that override for a shared or public
deployment; it exists only as an explicit local risk acceptance (same flag
semantics as the hub's plaintext-token refuse).

Every HTTP request must address the exact Host authority advertised by
`--endpoint-url`. The CLI derives that authority unconditionally; a direct
HTTP handler refuses construction when its bridge has no advertised or
explicit trusted authority. Missing, malformed, credential-bearing,
delimiter-ambiguous, and untrusted Host values fail `403` before
authentication or routing on every route, including the public agent card.
Forwarded proxy headers do not replace the direct Host decision. A reverse
proxy must preserve the advertised Host.

When a browser-based operator UI calls the bridge, add `--allow-origin` for
each exact concrete web origin that UI serves from
(`scheme://host[:port]`). Every present Origin is denied by default and must
match this independent allow-list; opaque `null` is never permitted.
Origin-less clients remain compatible only through the always-on Host
boundary. These independent checks guard against DNS rebinding and drive-by
requests without relying on browser CORS behaviour.

## Webhook Redirect Credential Custody

Webhook redirect admission is independent of the SSRF destination check. Every
destination still resolves once, admits only globally routable addresses by
default, pins the validated address, preserves TLS hostname verification,
ignores environment proxies, and bounds the response read.

`Authorization`, `Proxy-Authorization`, `Cookie`, and `Cookie2` are treated
case-insensitively as sensitive. A request carrying any of them may follow only
307/308 to the exact same normalized scheme, lowercase ASCII/punycode hostname,
and effective port; Unicode authority spellings fail closed rather than relying
on ambiguous IDNA mappings. 301/302/303 are refused rather than converted into
an authenticated GET. HTTPS-to-HTTP is refused even without a sensitive
header, and the redirect chain is capped at five. Relative and scheme-relative
locations receive the same normalized-origin decision. Errors contain no
credential value.

Updating a stored push configuration replaces the configuration. Changing its
URL without supplying authentication therefore removes the prior credential;
supplying authentication with the replacement is explicit reauthorization.
Initial authenticated `http://` webhook URLs are not yet refused by the bridge,
which is a separate residual transport policy. Configure authenticated receiver
URLs with HTTPS.

## Delivery Outcome Custody

The bridge stores a valid task transition before attempting webhook delivery.
Expected timeout, URL, and operating-system failures therefore cannot roll the
task back or convert its A2A status. Delivery uses at most three attempts:
immediately, after 0.25 seconds, and after one additional second. Each attempt
retains the transport's separate five-second timeout.

With `--state-file`, each attempt is atomically persisted using only a
per-update delivery id, task/config ids, attempt number, value-free failure
class, retry delay/time and the
1.25-second retry-delay window, followed by `succeeded` or `dead-lettered`.
Webhook URL, headers, payload, authentication material, and exception text are
excluded. Protected readers can inspect the local evidence at
`GET /tasks/{id}/pushNotificationDeliveries` or JSON-RPC
`tasks/pushNotificationDelivery/list`. This proves bridge-local attempt truth;
it is not an externally signed receiver acknowledgement, cross-replica outbox,
or exactly-once guarantee.

## Route Policy

| Route class | Public without bearer auth | Protected posture |
| --- | --- | --- |
| Agent Card discovery | Acceptable when the card contains only intended public metadata. | Keep endpoint URLs and documentation links accurate. |
| Task, RPC, extended-card, push-config, and push-delivery evidence routes | No. | Require `--bearer-auth --a2a-token-file PATH`; compare bearer values through the bridge path. The argv form is process-visible compatibility only. |
| Streaming and subscription routes | No. | Keep `--subscribe-timeout` bounded so one client cannot hold a worker indefinitely. |
| Push delivery | No inbound route by itself, but push config creates egress. | Keep webhook SSRF and redirect validation enabled; review receiver domains. |

## Abuse Cases And Controls

| Abuse case | Expected result |
| --- | --- |
| Client sends a TCK-shaped `messageId` (`tck-artifact-*`, `tck-message-response-*`) or `a2aScenario` / `synapseScenario` / `scenario` metadata or configuration to obtain a "completed" result without work. | A production bridge ignores them and forwards the send into SYNAPSE as a working Task. Canned answers exist only when the operator started the bridge with `--conformance-backend`, which prints a warning. |
| Client or hub makes one hand-off to SYNAPSE slow, to stall unrelated task acceptance. | The bridge records the working Task under a short lock and forwards it afterwards, so tasks for other targets and continuations of other tasks are accepted without waiting. Hand-offs to the same target wait for each other to keep reply correlation in send order. |
| Client sends an over-large JSON body. | Bridge returns `413 Request body too large` before dispatch. |
| Client sends deeply nested JSON. | Bridge rejects the body through bounded JSON parsing before dispatch. |
| Client opens more concurrent HTTP requests than the configured ceiling. | Bridge admits at most `--max-concurrent-requests` in-flight handlers and answers extras with deterministic `503` (`A2A_HTTP_CAPACITY_EXHAUSTED`) without starting additional worker threads. Capacity is released on normal completion, parse error, timeout, disconnect, and handler exception. |
| Client is answered before its request was read to the end (a refusal before the body, a capacity refusal) and keeps sending or never closes. | The bridge sends the end of the answer and keeps the socket only to discard the remaining bytes, on one thread per server and outside the admission bound: at most two seconds and two mebibytes per connection and 64 such connections at once. A connection over a bound, and every one beyond the 64, is closed at once. The bounded drain gives the client an opportunity to read the response; it does not guarantee delivery. The recorded Windows refusal profile motivated this handling. |
| Client sends a request target whose host or port cannot be read, such as `http://[x/`. | Bridge answers `400` (`A2A_HTTP_INVALID_TARGET`) before authentication and dispatch. |
| Client stalls or incompletely delivers a declared request body. | Bridge applies `--request-read-timeout` as a wall-clock body-read deadline and returns deterministic `408` (`A2A_HTTP_READ_TIMEOUT`) before dispatch. |
| Client configures `localhost`, loopback, private, link-local, CGNAT, or other non-routable webhook URLs, or a name that rebinds to one after validation. | Delivery pins the once-resolved address and rejects any non-globally-routable target before the socket is opened. |
| Client configures a public-looking host that resolves to a local address. | Delivery rejects the target before sending. |
| Webhook receiver redirects to a local address. | Redirect handler validates and rejects the new target before following it. |
| Authenticated webhook receives 301/302/303. | Redirect is refused before an authenticated GET can be opened. |
| Sensitive webhook header would cross hostname, scheme, or effective port on 307/308. | Redirect is refused before the second request; header values are not logged. |
| Webhook redirects from HTTPS to HTTP. | Redirect is always refused, with or without credentials. |
| Receiver loops redirects or exceeds five hops. | The bounded redirect handler refuses the chain. |
| Reverse proxy strips the `Authorization` header. | Protected routes fail authentication at the bridge. |
| A hostile web page in the operator's browser calls the loopback bridge (DNS rebinding / drive-by). | With `--allow-origin` configured, an unlisted or opaque `Origin` is refused `403 Forbidden`; a missing `Origin` still requires the exact advertised Host, so a rebound hostile authority is also refused. |
| Bridge restarts with open tasks. | Persisted non-terminal tasks recover as failed according to the local state policy. |
| Webhook stays unavailable through all attempts. | The already-valid task state remains unchanged; the bridge records bounded retry evidence followed by a terminal delivery dead letter with no credential or exception text. |

## Logging And Receipts

A deployment receipt should record:

- bridge command line with secrets redacted;
- proxy origin, TLS termination point, and forwarded host/path policy;
- whether `--bearer-auth` and an owner-only `--a2a-token-file` were enabled;
- state-file path class and filesystem ownership policy;
- webhook receiver allowlist or domain policy;
- negative tests for missing bearer auth, local webhook targets, DNS rebinding,
  redirect-to-local, oversize JSON, and bounded subscription;
- log-redaction evidence showing no bearer token or task payload in proxy or
  bridge logs.

Do not record task bodies, bearer tokens, hub tokens, or webhook credentials in
public receipts.

## Residual Risk

- The bridge uses bearer-token authorization, not per-client identity binding.
- The optional gRPC listener is default-off and composes the CLI's shared
  bearer, native TLS/mTLS, message, concurrency, deadline, parser, and error
  policy when enabled. The shared bearer authorises both methods and does not
  provide per-client identity or method-level ACLs. The custom protocol remains
  partial and requires independent exact-object clearance before a security
  release claim.
- Reverse-proxy TLS proves transport protection to the proxy boundary; it is not
  hub mTLS and does not authenticate Synapse agents.
- Live subscribers belong to one process. A configured state file restores
  bounded event history for the Python bridge on restart. HTTP `:subscribe`
  refuses terminal tasks, including tasks that failed during recovery.
  The state file provides no shared stream across replicas.
- Public webhook receiver behaviour still needs a real deployment receipt behind
  production TLS and proxy infrastructure.
- Push evidence is bridge-local at-least-once attempt history. It is not a
  transactional cross-replica outbox or receiver-signed acknowledgement.
- Independent A2A clients/servers still need interoperability traces before any
  broader conformance claim.
