<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# API and wire stability

SYNAPSE CHANNEL is in its pre-1.0 (`0.x`) line. This page states what counts as a
stable surface, how each surface is guarded against accidental change, and what
`1.0.0` will lock. It is the contract an integrator can rely on when pinning a
version — in particular an out-of-tree consumer that builds on the core, such as
the commercial fleet tier, which speaks the wire across hubs and imports the
federation primitives directly.

See the [0.x to 1.0 migration guide](migration-1.0.md) for the operator upgrade
runbook and release-cut checklist.

## Versioning

Current `0.x` releases do not promise backward compatibility across minor
releases. A minor release may change a public surface, but only as a reviewed
edit to the pin that guards it (below), with a changelog entry and migration
notes — never silently. Operators and out-of-tree integrators that need a fixed
target must pin the exact package version.

`1.0.0` locks the stable public Python API and the wire contract. After it, a
breaking stable public Python API change requires a package major release, while
a wire-incompatible change bumps the independently versioned wire protocol.

The **wire-protocol version is decoupled from the package version**.
`synapse_channel.core.protocol.WIRE_PROTOCOL_VERSION` (an integer, currently `7`)
changes on a wire vocabulary change, so it is a stable compatibility
signal rather than a release counter. The hub advertises it in the `welcome`
handshake as `protocol_version` and in `/health`; a client reads the peer's
version on connect as `hub_protocol_version`. Version mismatches are accepted
with warning and negotiate down to the lowest common wire version. A peer that
omits the field, or sends a number below one there, is treated as legacy wire
version `1`; a peer that advertises a future version is served at the local version until this build learns the newer
capabilities.

## The stable surfaces and how they are guarded

Each stable surface is pinned by a test, so a rename, removal, or value change
fails CI rather than reaching a release:

| Surface | What is frozen | Guard |
| --- | --- | --- |
| Public Python API | the exact package `__all__` export list | `tests/test_public_api.py` |
| Public Python signatures | every public object griffe reads in `synapse_channel` (a name without a leading underscore, or one listed in its module's `__all__`): that it exists, its parameters and defaults, and its declared types, against the base of each push or pull request | `tools/check_api_breaks.py` in the CI lint job, held by `tests/test_check_api_breaks.py` |
| Wire message vocabulary | every `MessageType` name→value pair, the envelope's reserved keys, and the wire-protocol version | `tests/test_wire_surface_freeze.py` |
| Federation primitives | the deep `core.*` symbols out-of-tree consumers import — the persisted event shape, the multihub follower and its fetcher, claim forwarding, the federation store and its peer records, the TLS pin helper — with their required fields and parameters; and the name and kind (class, callable or value) of every Core symbol in the fleet tier's inventory, including the operation record projector, read-only store reader, Fleet mirror contract, and owner-only path validation names adopted in its retirement units (141 symbols in 44 modules) | `tests/test_federation_consumer_contract.py` |
| Federation interface | `synapse_channel.federation_api`, the compatibility facade for out-of-tree federation consumers: the exact sorted list of names, equal to the federation inventory including the operation record projector, read-only store reader, Fleet mirror contract, and owner-only path validation names adopted in the fleet retirement units, the public event view a follower applies before it fingerprints a peer's events with its version, its released versions and withheld-event test, the release-receipt body-signature, content-digest and log-binding verifiers, and the row-MAC key-ring types and loader (109 at its introduction, now 151), each the defining module's own object and loaded on first use, so importing the module loads nothing else | `tests/test_federation_api.py`, `tests/test_federation_consumer_contract.py` |
| Integrator contract | the command options, Python names, wire names and schema identifiers of the six steps in the [integrator contract](integrator-contract.md), and a runnable adapter over them | `tests/test_integrator_contract.py` |
| CLI surface | every subcommand is classified into a stability tier | `tests/test_surface_taxonomy.py` |
| First-use and usage profiles | exact concepts, journey, dependency extras, activation/deactivation boundaries, and full-surface preservation | `tests/test_surface_taxonomy.py`, `tests/test_cli_e2e_journey.py` |
| Capability counts | class, module, wire-type, subcommand, and test counts | the capability manifest (`tools/capability_manifest.py --check`) |
| Error taxonomy codes | every domain exception's class→`code` pair | `tests/test_core_errors.py` |
| Hub verb routing and guards | request aliases, concrete handlers, replay protection and ACL/journal guard membership | `tests/test_verb_registry.py`, `tests/test_verb_registry_runtime.py` |

The manifest pins counts, which catches an addition or removal; the freeze tests
pin identities and values, which catches a rename that keeps a count constant.
The two together close the gap either leaves open alone.

Local allowance and model inputs use the stable codes `allowance_alert`,
`allowance_snapshot`, `allowance_read`, `model_catalogue` and `model_routing`.
Guardrail input validation uses `guardrail_input`, while an incomplete check
uses `guardrail_check`. Seat model apply exposes `invalid_seat_model_reference`
and `seat_model_refusal` for its reference validation and policy decisions.
These exceptions also retain their original Python
`ValueError` or `RuntimeError` base.

The handler protocols in `core.handler_context` and individual handler modules
are internal contracts. They are runtime protocols with abstract members, but no
handler imports them outside `TYPE_CHECKING`, and none is in the package
`__all__`. The type checkers hold the concrete hub to each protocol at dispatch
registration, and a test compares every member with a real hub. These contracts
do not change the stable Python API, message vocabulary or CLI surface.

Handler-owned `VerbSpec` declarations and the collected `handlers.VERBS`
registry are internal contracts. Request/reply vocabulary, event kinds, wire
introduction floors and known CLI entry points accompany the concrete handler.
Dispatch and both guard sets derive from these declarations; duplicate requests
and guarded declarations without an ACL mapper fail during collection. Wire
introduction metadata does not add a new protocol-negotiation gate.

ACL admission resolves lease targets using the handler's accepted aliases:
`task_update` uses `task_id`, then `id`; `release` uses `task_id`, then `payload`.
An unrelated `payload` no longer authorizes an id-based task update. These
corrections retain the envelope and reply shapes while enforcing the existing
target-scoped permission contract.

### Error taxonomy

The Python `SynapseAgent.connect()` lifecycle treats refused or invalid
WebSocket upgrades as unsuccessful connection attempts, alongside connection
refusals and disconnects. It returns with readiness cleared and permits a fresh
attempt on the same instance. `wait_until_ready()` remains the success check;
returning from `connect()` alone does not prove registration. Verbose output
uses an authored handshake diagnostic. This changes no public signature, wire
message, or WebSocket close-code meaning.

Every domain exception derives from `synapse_channel.core.errors.SynapseError`
and carries a stable machine-readable `code` (snake_case), so a boundary layer
— the CLI, the A2A bridge, the MCP server, an embedding application — can
classify a failure without matching on message text
(`synapse_channel.core.errors.error_code(exc)` returns the code, or `""` for a
foreign exception). Each class keeps its historical built-in base
(`ValueError`, `RuntimeError`, `PermissionError`) through multiple inheritance,
so pre-existing `except` clauses keep catching exactly what they caught before
the taxonomy landed. A released code never changes meaning and is never reused;
the registry test freezes the full map, and an AST drift gate refuses any new
`*Error` class that does not join the taxonomy.

The taxonomy code belongs to the class: `error_code(exc)` reads
`type(exc).code`. Setup exceptions retain their existing instance `exc.code`
for the concrete refusal reason used in CLI documents and receipts. This
instance reason does not change the class-level classification. Constructors,
exception messages and setup refusal codes remain compatible.

Task causal-parent validation uses `TaskCausalParentInputError` from
`synapse_channel.core.task_causality`, with code `task_causal_parent_input`.
It remains a `ValueError` and preserves the existing authored messages.
Planning and CLI boundaries echo only this deliberate refusal type; unrelated
parser exceptions use fixed error text. This adds a Python taxonomy entry
without changing causal-parent fields or task response shapes.

Protected-write representation and replay refusals, and remote MCP policy
loading, also participate in this classification contract:

| Exception | Stable code | Historical base |
| --- | --- | --- |
| `UnsupportedProtectedWriteHistoryError` | `unsupported_protected_write_history` | `RuntimeError` |
| `ProtectedWriteJsonError` | `protected_write_json` | `ValueError` |
| `ProtectedWriteOperationsError` | `protected_write_operations` | `ValueError` |
| `ProtectedWriteProposalError` | `protected_write_proposal` | `ValueError` |
| `ProtectedWriteRequestError` | `protected_write_request` | `ValueError` |
| `ProtectedWriteResultError` | `protected_write_result` | `ValueError` |
| `HttpConfigError` | `mcp_http_config` | `ValueError` |

Protected-write codes classify validation and custody-replay failures; execution
still requires separately admitted authority. Exception messages, constructor
arguments and historical built-in catches retain their existing behaviour.

Boundary projections are explicit and frozen by focused tests. A2A validation,
not-found, conflict, quota, and store codes map to HTTP 400, 404, 409, 429, and
500 respectively. Outbound MCP config, access, and tool codes map to CLI exits
2, 3, and 1. Foreign exceptions take the boundary caller's explicit default;
neither projection parses exception text or infers semantics from wording.
Caller-actionable 4xx responses retain their detail, while mapped 5xx responses
omit exception text so internal paths and storage diagnostics stay server-side.

Dashboard causality builders distinguish `DashboardCausalityInputError`
(`dashboard_causality_input`, HTTP 400) and
`DashboardCausalityTaskNotFoundError`
(`dashboard_causality_task_not_found`, HTTP 404) in
`synapse_channel.dashboard_store_feeds`. Both remain `ValueError` subclasses
and preserve authored refusal messages. Durable dashboard feed builders and
JSON encoding otherwise map unexpected exceptions to a fixed HTTP 503;
exception text cannot impersonate an authored query refusal. Successful feed
documents, bearer checks and hub wire vocabulary retain their existing shape.

### Declared breaks before 1.0

The CI lint job compares the package with the base of each push (its previous
tip) or pull request (the merge commit's first parent) through griffe. Both
sides are read from source; nothing is imported. A break, such as a removed
public object, a removed or newly required parameter or a changed default,
passes only when `CHANGELOG.md` names the object's exact dotted path under
`## [Unreleased]`, in `### Changed` or `### Removed`, with what a caller must
change. Naming a module does not cover its members, a declaration in any other
section or in a released version does not count, and no comment or
configuration list waives a break. A base that cannot be resolved, or a side
griffe cannot read, fails the job.

At `1.0.0` this gate tightens: a break of the stable public Python API is then
refused outside a major release, whatever the changelog says.

## Stability tiers

Every CLI subcommand carries a tier (`synapse_channel.surface_taxonomy`):

- **stable** — the coordination core used for daily operations, subject to the
  versioning policy above and each command's admission controls.
- **analysis** — inspection-focused command groups. Explicit verbs may change
  state or configuration, persist records, or export; consult each verb's
  effects and permissions. The tier is not a read-only or safety guarantee.
- **governance** — advisory governance: policy, approvals, access control, release integrity.
- **adapter** — bridges to other ecosystems and tools; optional extras, not core.
- **experimental** — newer or advisory surfaces still settling; shape may change before 1.0.

An `experimental` surface is explicitly outside the stability guarantee until it
graduates to another tier.

The additive usage-profile contract is exposed by `synapse commands --profile
NAME --json`. It measures discovery and package boundaries; it does not remove a
command, grant authority, or silently start an optional process. During `0.x`, a
profile change follows the same reviewed changelog and migration discipline as
the classified CLI surface.

## Deprecation

Within `0.x`, a surface removed or changed is a reviewed edit to its guard plus a
CHANGELOG entry; a wire change also bumps `WIRE_PROTOCOL_VERSION`. After `1.0.0`,
a stable surface is removed only across a major version, with the prior behaviour
kept for a deprecation window where feasible.

### Recipient-granted attachment peer API

Wire version six adds `attachment_peer_request` and `attachment_peer_result`.
The Python `core.attachment_transport.request_attachment` API returns validated
metadata or one bounded bytes chunk after checking the named source and its wire
version. `core.attachment_serving.AttachmentServingPolicy` supplies the source
operator's reloadable exact grants. These are separate from local seat
attachments; no existing local request changes shape or permission semantics.
Older consumers retain their earlier wire floor. See the [attachment
contract](attachments.md#recipient-granted-cross-hub-reads-wire-version-6).

## Hub inbox reader modules

`hub_inbox` provides `inbox_query(identity, cursor, limit)`,
`validate_inbox_page(response, identity, cursor, *, roles=())`, and async
`read_hub_inbox(*, uri, identity, home, token=None, limit=50, timeout=30.0, since=None)`.
The reader prints one page and persists its cursor; it returns zero on
success or one on an unavailable result. `since=None` uses the stored
cursor, and an absent cursor reads the newest page. An explicit `since`,
including 0, names the known hub and pages forward. Validation raises
`ValueError` before consuming unsupported or malformed pages.

`hub_inbox_cursor` provides frozen `HubInboxCursor(hub_id="", seq=0)`,
`hub_inbox_cursor_path(home, uri, identity)`, `load_hub_inbox_cursor(path)`
and `save_hub_inbox_cursor(path, cursor)`. These public filesystem helpers
refuse malformed state and isolate endpoint and identity cursors. Storage
failures raise `OSError`.

`mcp.hub_inbox.drain_hub_inbox(agent, await_reply, *, uri, home, limit)`
returns page or unavailable JSON over the bridge connection. The handler is
`core.handlers.inbox.handle_inbox_query(hub, sender, data, websocket)`.
All modules are under `synapse_channel`; they are implementation surfaces,
not new package-root exports or SDK methods. Python and JavaScript support
the additive query through their existing generic-send methods.

### Manual release admission

The manual CLI now requires an exact correlated read response before sending a
release mutation. Published 0.48.0 and 0.99.27 hubs do not implement that query:
a fresh manual release returns `1` and leaves the claim held. Upgrade the hub
and client together. Previously sent operations retain read-only `--confirm-only`
recovery and exit `3` uncertainty when the old hub cannot prove the operation.
The wire extension remains additive. Low-level Python/JS sends, MCP receipt
matching, `lock` teardown and non-blocking Git hooks have separate unchanged
contracts; their successful sends do not prove this manual CLI journey.

## Public federation capability modules

Import shared event and peer records from `synapse_channel.federation_api.models`.
Capability-specific operations and types use the modules below. The existing
`synapse_channel.federation_api` facade retains all of its exports and their object
identity. Both import paths resolve to the original Core objects on first access.

| Module under `synapse_channel.federation_api` | Surface |
| --- | --- |
| `models` | Event kinds, peer and federation records, journal identity and stored events |
| `attachments` | Peer object fetch, bounds and storage |
| `claims` | Claim forwarding, requests and results |
| `evidence` | Causal graphs and OpenTelemetry evidence |
| `health` | Fleet health and entitlement advertisement validation |
| `identity` | Peer registration, identity keys and TLS pins |
| `peers` | Federation transport, public event views and observed journals |
| `protocol` | Client and wire negotiation types |
| `receipts` | Journal authentication, Merkle roots and signed receipts |
| `records` | Read-only event records and retention |
| `security` | Owner-only input validation |
| `spend` | Spend requests, grants and revocation |

The [current capability manifest](https://github.com/anulum/synapse-channel/blob/main/docs/_generated/capability_manifest.json)
lists the names for each module on `main`. For a specific release, read
`docs/_generated/capability_manifest.json` at its Git tag.

Importing the shared models module leaves the owning
modules unloaded until a model is requested. Existing Fleet pins continue to
resolve the facade. A Fleet consumer can migrate after it admits a Core release
that exposes the new capability modules.
