<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — authenticated Streamable HTTP MCP
-->

# Authenticated HTTP MCP

`synapse mcp --transport streamable-http` exposes the existing coordination
actions through a private HTTPS listener. The default `synapse mcp` remains
stdio. The HTTP adapter uses MCP SDK **2.4.1**. It serves the handshake
revisions through **2025-11-25** and the stateless revision **2026-07-28**.
Any other `MCP-Protocol-Version` header is refused before dispatch. A
stateless request has no session: every request checks the host, the origin,
the bearer against the current grants, and the global request cap again.
Tool lists are ordered by tool name. A **2025-11-25** client still connects
with `initialize`. Install the optional runtime with
`python -m pip install 'synapse-channel[mcp]'`.

The client profiles below describe specific qualification targets and maintained
tests. A source checkout, editable installation and released wheel are distinct
artifacts: bind a result to the exact server/client versions, package or binary
digests and executed profile. A version label or test definition alone does not
establish acceptance for another deployment.

## Provisioning and transport

An operator provisions each issuer subject with one fixed native hub seat per
project. An HTTP client cannot choose that seat, a signing key, a project or a
local worktree. The native hub must independently enforce its identity trust
bundle, identity binding and applicable mutation permissions; follow
[identity and ACL](identity-and-acl.md). The bridge checks native admission
before opening HTTP service. A valid HTTP bearer does not authenticate another
native hub connection and is never forwarded to the hub.

The private profile binds only to a loopback IP, uses TLS directly, and ignores
forwarded scheme/identity headers. Use a separately configured private tunnel
to reach that listener. Certificate trust, tunnel access and issuer delivery
are operator responsibilities; this command does not deploy or expose a service.

```bash
synapse mcp --transport streamable-http \
  --project MY-PROJECT --uri ws://127.0.0.1:8876 \
  --http-auth-file /private/mcp/grants.json \
  --tls-cert-file /private/mcp/certificate.pem \
  --tls-key-file /private/mcp/key.pem \
  --http-host 127.0.0.1 --http-port 8888 \
  --http-allowed-host 'mcp.example.org:8888'
```

Use the actual certificate name and externally visible Host authority for your
tunnel. The TLS key and grant document must be regular owner-only, single-link
files. For a separately secured hub, add its owner-only `--token-file`; raw
`--token` is refused by the HTTP profile. Stdio identity, role and inbox flags
are also refused, because HTTP identities come exclusively from the grants.
Conversely, provisioning flags require the explicit HTTP transport and are
refused by stdio before ambient identity resolution.
Keep credentials out of command arguments, URLs, repository files and logs.

Repeat `--http-allowed-host` for each exact required Host value. The profile
refuses a universal wildcard. A supplied browser Origin must be explicitly
allowed with repeated `--http-allowed-origin`; wildcards are refused and no
browser Origin is allowed by default. Native clients may omit Origin. There
is no plaintext or WebSocket MCP endpoint.

## Issuer and grant contract

`--http-auth-file` is a JSON document with the following fields. The reader
refuses unknown fields, duplicate JSON keys, nesting beyond 512 object or
array levels, invalid keys and shared seat assignments.

| Field | Contract |
| --- | --- |
| `issuer` | Exact uncredentialed HTTPS issuer URL, without query or fragment. |
| `resource` | Exact uncredentialed HTTPS MCP audience, normally ending in `/mcp`. |
| `public_keys` | Map of issuer `kid` to Ed25519 public-key PEM; one to eight keys. |
| `subjects` | One to 32 provisioned issuer subjects. |
| `revoked_token_ids` | Optional list of revoked `jti` values, at most 4,096. |
| `max_token_age_seconds` | Maximum token age and lifetime, 30–3,600 seconds; default 900. |

Each subject has `projects`, optional `enabled` (default true), and optional
`revoked_before` (default zero, UTC epoch). Its `projects` map has at most 16
entries. Each project grant contains:

| Field | Contract |
| --- | --- |
| `seat` | Exact `PROJECT/seat` native identity, exclusively assigned to this subject. |
| `identity_key_file` | Operator-provisioned owner-only native signing-key file. |
| `identity_key_id` | Identifier already enrolled in the native hub trust bundle. |
| `task_prefix` | Exactly `PROJECT/`, including the terminating slash. |
| `tools` | Optional explicit action list; omission permits the five read tools below. |

The resource server verifies **EdDSA** only, using a configured `kid`. A token
must contain `iss`, `sub`, a single exact `aud`, integer `iat` and `exp`, `jti`,
`client_id`, and space-separated `scope`. It must be unexpired, within the
configured age/lifetime, and issued after the subject's `revoked_before`.
Scopes are limited to `synapse:read` and `synapse:mutate`; read is mandatory.
No token claim creates an operator grant.

The read defaults are `synapse_board`, `synapse_state`, `synapse_manifest`,
`synapse_directory` and `synapse_status`. Two further reads are served only to
a grant that names them: `synapse_inbox_page` and `synapse_owned_work`, each
under `synapse:read` (see [the seat's own inbox and work](#the-seats-own-inbox-and-work)).
Every one of these reads refuses an argument that is not in its own list,
before the hub is asked. The five defaults accept no caller arguments.
`synapse_inbox_page` accepts only `hub_id`, `after_seq` and `limit`.
`synapse_owned_work` accepts only `mode`, `hub_id`, `after_key`, `revision`,
`limit`, `key`, `item_version`, `offset`, `digest` and `limit_chars`.
The consuming `synapse_inbox` tool is not offered over HTTP, because a lost
reply must not advance a cursor on the server. To admit a mutation, add its exact
tool to the provisioned grant and issue a token with `synapse:mutate`. Supported
mutations are `synapse_task_declare`, `synapse_task_update`, `synapse_claim`,
`synapse_release`, `synapse_handoff` and `synapse_send`. A remote
`synapse_claim` must pass `task_only=true` and no `paths`. A file claim needs
local workspace authority, and a pathless claim would otherwise cover the
server's own worktree.

The process reloads current issuer keys, disabled subjects, revoked tokens and
tool removals on each request and again at operation dispatch. Replacing the
issuer/resource URL, seat or signing-key binding requires a restart. New tools
require reprovisioning; an existing session cannot acquire greater authority.
This is a resource-server verifier, not an OAuth authorization server. Public
protected-resource metadata points at the configured issuer; login, discovery,
consent and token delivery remain that issuer's responsibility.

## Project and retry semantics

Reads project the actual hub board, state and capability data. Foreign tasks,
claims, advertisements and resources are removed before resource rendering.
Unscoped tasks and tasks whose creator is outside the project are omitted.
Views may reflect the native hub's bounded snapshots and do not claim global
completeness. Imported descriptions and messages remain untrusted data.

Declare a project-qualified task before claiming it. Existing task references
must match both the actual board project and its native creator namespace;
dependencies must refer to existing scoped tasks. Recipients must be exact
project-qualified identities: broadcasts, globs and comma-separated targets
are refused. The HTTP face provides no local file claims, file receipts,
filesystem reads, shell execution, account ledger or operator actions.

Every mutation requires a stable operation identifier that the caller
supplies. A client that sends tool arguments can use the HTTP-only
`operation_id` argument:

```json
{
  "name": "synapse_task_declare",
  "arguments": {
    "task_id": "MY-PROJECT/inspect",
    "title": "Inspect the current state",
    "operation_id": "declare-inspect-1"
  }
}
```

The HTTP tool catalogue describes this argument on all six mutation tools. The
adapter takes it out before it passes the business arguments to the shared
tool, and the stdio signatures are unchanged. A client can instead supply the
request `_meta` entry:

```json
{"synapse/operation-id": "declare-task-20260927-1"}
```

If both forms are supplied they must match. A missing, invalid or conflicting
identifier is refused before anything is sent to the hub. An identifier has 1
to 128 ASCII characters: a letter or digit first, then letters, digits, `.`,
`_`, `:` or `-`. The schema marks the argument optional so that clients which
use the metadata entry stay valid; execution still needs one valid form. No
identifier is generated for the caller, and an identifier grants no permission.

Use a new identifier for a new operation. Inspect current state before deciding
on an explicit recovery attempt; retain the original identifier and arguments
if using an applicable retained retry contract. The native hub provides retained idempotency for board
and lease writes. Durable replay additionally requires a journaled hub; an
unjournaled hub does not establish cross-restart deduplication. The adapter
keeps the lease fence each keyed operation was first sent with in a private
bounded file under the data home (`synapse/http-operation-epochs`, one file per
provisioned identity, at most 1,024 operations), so a retry after an adapter
restart is the same request. A hint never crosses hubs, and a hub started
without a configured identifier takes a new one at each start: only a hub with
a stable identifier lets a hint survive the hub's own restart.

A `synapse_release` that repeats an earlier operation identifier after the
same seat has taken the task again is asked about first: the adapter reads the
hub's retained receipt for that identifier and sends no release. A confirmed
receipt of the same request is returned as the result. The text keeps the
original receipt and adds that this is an earlier release confirmed again and
that the newer lease is kept; `synapse_owned_work` reads that lease. The
outcome code is `replayed_release_receipt`, distinct from a fresh release's
`matching_release_receipt`. If it cannot be confirmed, or the request differs
from the one the identifier was first used for, the newer lease is kept and
the call ends as an error. Directed chat
uses native message identifiers and receiver deduplication, preserving its
at-least-once delivery semantics. A send confirmation establishes submission,
not recipient acknowledgement or completed business work.

HTTP sessions are isolated per provisioned subject. A stolen session identifier
with another valid subject token is refused. Reinitialise after an expired or
unknown session; session identifiers are transport state, not mutation keys.
The adapter does not promise durable SSE event replay. A timeout, cancellation
or lost reply does not prove that a native mutation failed to commit. Inspect
the actual task/receipt before considering an explicit keyed recovery. The
adapter never automatically repeats a mutation.
Native refusal or an unconfirmed mutation is an MCP error with generic details.

Mutation tool envelopes carry [scoped execution outcomes](execution-outcomes.md)
in `structuredContent.execution_outcome`. Their observation ID is stable for
the same native seat, tool and caller operation ID. A matched exchange and a
successful chat submission remain distinct from verified business effects.

Each provisioned seat has one serial native connection-maintenance loop. After
a backend disconnect it reconnects with the same seat and signing key using
the [bounded MCP retry policy](mcp.md#hub-connection-recovery). Existing HTTP
sessions retain their normal subject binding and expiry; restoration of the
hub connection does not reissue an HTTP mutation. Requests made during the
outage still obey their operation timeout and confirmation contract.

## The seat's own inbox and work

`synapse_inbox_page` reads the provisioned seat's durable inbox from the hub's
journal. Start with an empty `hub_id` and `after_seq=0`. Take over the returned
`hub_id` and `cursor` only after accepting the response, and repeat the same
arguments after a lost reply; on the next request pass `cursor` as `after_seq`.
No read writes a cursor, acknowledges processing or confirms a business
effect. The tool accepts no identity, role, local path or project from the
caller: any other argument is refused. Only messages addressed exactly to the
provisioned seat are returned; broadcasts, groups and multi-recipient rows are
left out, so a page can be empty with `has_more=true`; continue from its
cursor. A restart of the hub keeps the replay only when its journal and hub
identity are kept. Another hub identity, or a refused or unavailable query, is
a fixed MCP error.

The native reader checks the hub reply against the requested message count
before filtering by recipient. It rejects the entire page if that count is
exceeded. The HTTP reply has a separate byte limit.

A page is held to the reply limit of the table below. A page that would exceed
it is shortened from its end: `cursor` is then the sequence of the last message
returned and `has_more` is `true`, so the next read starts at the first message
left out. A single message that cannot fit alone is not delivered over this
transport. It is returned once as a row with `oversize: true`, its `seq`,
`sender` and `target`, its serialised size as `row_bytes` and a `note`, without
its payload; the cursor moves past it, and the message stays in the hub's
journal for a native connection to read. A reader that must not miss content
treats such a row as a message it has not read.

When shortening a page, the transport checks its JSON against a limit of 512
object or array levels before rebuilding the reply.

`synapse_owned_work` reads the whole current records assigned to the
provisioned seat. The native ACL permission is `owned-work` on the connected
identity; the mailbox permission alone does not open these records. Start with
`mode="list"`: each bounded page returns opaque keys, an `item_version` per
record, a scoped `revision` and a `cursor`. Follow `has_more` with `hub_id`,
`revision` and `after_key=cursor`, empty pages included. A changed scope or a
hub restart refuses the old revision; list again. For each key call
`mode="read"` with `hub_id`, `key` and `item_version`, and join the `content`
fragments in offset order before parsing the JSON; a fragment holds at most
32,768 ASCII characters and may split an escape sequence. Continue with
`offset=next_offset` and `digest=content_sha256`, and check the SHA-256 of the
joined text. A record that was reassigned, finished or changed refuses a stale
read. The adapter fixes the identity and the project, and a caller's attempt
to select either is refused. Reading gives no mutation authority and
acknowledges nothing.

## Resource envelope and diagnostics

| Limit | Default | Allowed range |
| --- | --- | --- |
| Active HTTP requests, including SSE GETs | 32 | 1–128 |
| SDK sessions per provisioned subject | 8 | 1–32 |
| Request body | 65,536 bytes | 1,024–1,048,576 |
| Serialised action/resource content | 262,144 bytes | 1,024–1,048,576 |
| Operation timeout, including dispatcher wait and the hub's reply | 15 seconds | Positive, at most 60 |
| Native startup admission timeout | 5 seconds | Positive, at most 30 |

The flags are `--http-max-requests`, `--http-max-sessions`,
`--http-request-bytes`, `--http-reply-bytes`, `--request-timeout` and
`--ready-timeout`. SDK session idle expiry is 300 seconds. One dispatcher per
subject serialises native correlation; bounded admission limits queued work.
The private CLI also bounds open connections, HTTP headers, listener backlog,
keep-alive and graceful shutdown. Access logs are disabled; startup failures
use content-free diagnostics. This is finite resource admission, not a
guarantee of availability against denial-of-service or compromised native hosts.

## Client qualification profiles and limits

[Protocol conformance tests](protocol-conformance-tests.md) names the tests
behind each HTTP MCP feature, the negotiated protocol versions and the known
deviations of the pinned SDK.

| Client surface | Evidence / support boundary |
| --- | --- |
| MCP Inspector CLI 2.8.0 | Qualification target: initialize at 2025-11-25, list tools, declare, claim, resource read and release over verified HTTPS; check effects in the native hub and retain the exact run/artifact evidence. |
| MCP Python SDK 2.4.1 | Maintained real HTTPS profiles in `tests/test_mcp_http_application.py` and `tests/test_mcp_http_reconnect.py`, including native identities/mutations/resources, two backend hub restarts with the same HTTP session, offline-mutation refusal and principal isolation after recovery. Authentication/refusal profiles are in `tests/test_mcp_http_auth.py` and `tests/test_mcp_http_transport.py`. |
| Installed Synapse HTTP console-script profile | `tests/test_cli_mcp_http.py` invokes the interpreter's installed console script for TLS, native admission, project mutation/refusal and shutdown. Its result qualifies that installation, not every wheel with the same version. |
| Desktop, hosted web and cloud applications | No HTTP acceptance established by these checks; require their own documented client qualification. |

Configure Inspector headers and request metadata in its owner-only config file,
using its [documented configuration surface](https://github.com/modelcontextprotocol/inspector/blob/main/docs/mcp-server-configuration.md).
Never put its bearer in `--header` command arguments. The stdio host rows in
[the MCP guide](mcp.md) remain distinct. Protocol references:
[Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
and [authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization).
