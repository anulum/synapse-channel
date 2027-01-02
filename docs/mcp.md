<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# MCP server face

The Model Context Protocol (MCP) is the emerging standard that lets an agent host
— Claude Desktop, Claude Code, an editor assistant — discover and call external
tools. The `synapse mcp` command exposes coordination through a configured,
compatible host. Protocol compatibility alone does not qualify every vendor,
version, transport or runtime; use the client paths and evidence below.
A host adds one server entry and gains tools to claim work, send messages, hand off
and declare tasks, and resources that read the shared board, state, and manifest
as live context.

## How it fits

The default transport is stdio. The optional
[authenticated Streamable HTTP profile](mcp-http.md) uses a private TLS listener,
provisioned subject-to-seat mappings and project-filtered actions. HTTP clients
require their own acceptance evidence; stdio host compatibility does not imply
cloud or browser support.

`synapse mcp` runs an MCP server over stdio that is **itself a client of the
hub** — it maintains one `SynapseAgent` identity and re-exposes the coordination
verbs as MCP tools and resources. The hub itself never learns about MCP: the face
is a separate adapter process, not a hub change, so the hub stays exactly as
local-first and dependency-light as before.

This makes MCP an interoperability edge, not a replacement layer. MCP-compatible
hosts such as Claude Code, Claude Desktop, Cursor, or other editor assistants
still own their prompt/runtime/editor behaviour; SYNAPSE only supplies shared
coordination state through MCP tools and resources.

The MCP SDK is an **optional extra** — the core install keeps its transport
dependency `websockets` on Python 3.11 or newer:

```bash
pip install 'synapse-channel[mcp]'
```

Running `synapse mcp` without the extra prints a one-line install hint and exits
non-zero, so nothing fails silently.

Over stdio the MCP SDK serves two protocol eras. A host that opens with
`initialize` negotiates a handshake revision, `2025-11-25` at the newest. A
host that opens with `server/discover` gets the stateless `2026-07-28`
revision and the same tools and resources. Tool lists on stdio and on the
[HTTPS profile](mcp-http.md) are ordered by tool name. The HTTPS profile
serves that same stateless revision and still refuses any other
`MCP-Protocol-Version` header before dispatch. A `2025-11-25` client still
connects with `initialize`. Stdio answers are pinned by
`tests/test_mcp_stdio_protocol_eras.py`.

## Hub connection recovery

After startup admission, both MCP transports reconnect when their native hub
connection closes. Attempts run serially with the same identity, credentials,
roles and mailbox cursor. Retry delay grows from 0.25 to five seconds, with
20 percent jitter; a connection lasting at least one second resets the delay.
The startup `--ready-timeout` still bounds initial admission, and transport
shutdown cancels and joins its connection task.

Retries stop for a live holder of the configured name, an invalid or reserved
name, or refused identity proof. The stdio bridge exits 78 with that diagnostic,
also while its MCP client keeps stdin open: an open hub welcomes a connection
before the name binds, so the refusal usually ends a session that has started.
A process supervisor can use `RestartPreventExitStatus=78`. The HTTP bridge
stops reconnecting the affected principal and retains other admitted principals.

The MCP protocol session can remain open while the hub is unavailable. Tools
retain their bounded unavailable, refusal or unknown outcomes during that gap;
an open stdio process or a successful tool-list request does not establish hub
readiness. Reconnection restores the transport without reissuing application
operations. Reconcile an uncertain mutation before explicitly retrying it;
HTTP callers retain the original operation identifier and arguments.

The maintained stdio profile exercises the real CLI and MCP SDK across two
private hub restarts, including refusal of offline sends and single delivery
after recovery. The [HTTP profile](mcp-http.md) additionally exercises provisioned
principal isolation and the retained HTTP session across backend restarts.
These profiles qualify the executed adapter code; already running processes
need their host's supported MCP reattachment procedure to load an update.

For a bounded local walkthrough that places the MCP adapter beside the CLI and
A2A surfaces, see the [integration demo matrix](integration-demos.md).

## Connect your agent

Install the adapter once. It needs no shell hook:

```bash
python -m pip install 'synapse-channel[mcp]'
```

The adapter registers on the
hub under `--name`. An explicit name always wins. Without one, an agreeing
`SYN_PROJECT`/`SYN_IDENTITY` pair supplies the exact identity; otherwise the
git project becomes `<project>/mcp`. The command prints that resolution to
stderr, leaving stdout exclusively for MCP frames. Give every concurrent host
an explicit distinct name such as `my-repo/codex` or `my-repo/claude`.

### Claude Code

For a separately versioned plugin that combines this MCP face with the
claim-aware edit hook, see [Claude Code plugin](claude-plugin.md). The plugin
installer preserves unrelated Claude settings. If you supply an owner-only
`--token-file` path, installation and upgrades first check that both the MCP
bridge and the claim hook support that option. The bridge reads the token at
startup without putting its value in argv. `--token` and `--token-file` are
mutually exclusive.

The plugin installer accepts `--native-session` to bind both this bridge and its
claim hook to the same Claude session UUID. Use the exact derived name from
`synapse who` when addressing a session.

The shortest local-scope registration derives `<git-project>/mcp`:

```bash
claude mcp add synapse -- synapse mcp
```

For a multi-seat project, pin the host identity:

```bash
claude mcp add --scope local --transport stdio synapse \
  -- synapse mcp --name my-repo/claude
claude mcp get synapse
```

Use `--scope project` only when the team intends to commit a shared
`.mcp.json`; Claude Code asks each user to approve a project-scoped server.

### Codex CLI

```bash
codex mcp add synapse -- synapse mcp --name my-repo/codex
codex mcp list
```

Codex stores the stdio server in its MCP configuration. Use `--env
SYN_PROJECT=my-repo --env SYN_IDENTITY=my-repo/codex` before the `--` separator
if the server also needs those environment values.
The manual local stdio path was exercised with Codex CLI 0.156.0 on Linux.
The managed integration commands limit their ownership marker and the
host's diagnostic JSON response to 512 nesting levels.
For a token-gated hub, add `--token-file /path/to/owner-only-token` to the
`synapse mcp` command; Synapse reads that file before starting the stdio
server. Use one active bridge process per identity.

Codex gives its MCP child no session identifier, and it passes `args`
verbatim, so one fixed `--name` is shared by every Codex session that reads the
same configuration. The second session is then refused with a name conflict. When
each seat already runs with its own agreeing `SYN_PROJECT` and `SYN_IDENTITY`,
forward those two variables and let Synapse derive the bridge name from them:

```toml
[mcp_servers.synapse]
command = "synapse"
args = ["mcp", "--name-suffix", "codex"]
env_vars = ["SYN_PROJECT", "SYN_IDENTITY"]
```

A seat with `SYN_IDENTITY=my-repo/terminal-7` then registers as
`my-repo/terminal-7-codex`. The suffix keeps the bridge apart from the seat's
own name, which its other commands may hold. The suffix is 1 to 32 lowercase
ASCII letters, digits or hyphens and starts with a letter or digit. The option
is refused with `--name` or `--native-client`, without an agreeing pair, on
the HTTPS transport, and when the result is not a valid hub identity. There is
no fallback to a shared name. Like the native UUID, the derived name is a
routing identifier, not authentication. Codex CLI 0.173.0 accepts this
configuration (`codex mcp get synapse --json` lists both forwarded variables).
A run with Codex itself starting the server is not part of this release's
evidence.

Connect-token authentication does not configure per-message HMAC signing.
The stdio CLI has no HMAC-key flags; a hub requiring that optional profile
refuses its unsigned mutations. Default machine registration signing, when
available, is a separate control. Registration or tool discovery does not
establish permission to invoke every mutation.

The same local stdio server exposes the [human app task queue](app-tasks.md)
with redacted task replies. Its private prompt and returned content remain in
the owner-local queue.

### OpenCode

Install a local stdio MCP entry together with the native fail-closed mutation
plugin:

```bash
synapse adapters opencode install \
  --scope project \
  --project . \
  --identity my-repo/opencode

synapse adapters opencode status --scope project --project .
```

The adapter owns only the marked `mcp.synapse` object and marked plugin file,
preserves unrelated strict-JSON configuration, refuses unowned collisions, and
can uninstall its own assets without deleting user settings. An empty plugin
or an explicit `null` at `mcp` or `mcp.synapse` blocks both operations. A
blank config blocks installation and survives removal. A remote Synapse
hub is still reached by this local stdio MCP process; pass `--uri wss://…` and
an owner-only `--token-file` path rather than embedding a raw secret. See the
[OpenCode bridge](opencode.md) for project/global paths, the participant and API
connectors, remote attach behaviour, native hook limits, and ACP IDE setup.

### Grok Build CLI

Install Synapse with the optional MCP dependencies in the environment that
provides the executable, then register the stdio bridge:

```bash
python -m pip install 'synapse-channel[mcp]'
grok mcp add synapse -- synapse mcp --name my-repo/grok-main
```

Use a different exact identity for each bridge that is active at the same time.
For a token-gated hub, append `--token-file /owner-only/path/to/token` to the
server arguments and keep the secret out of the client's configuration values.

For a name per native session, use this server command instead:

```bash
grok mcp add synapse -- synapse mcp --name my-repo/grok --native-client grok
claude mcp add synapse -- synapse mcp --name my-repo/claude --native-client claude
```

Grok supplies `GROK_SESSION_ID` and Claude Code supplies `CLAUDE_CODE_SESSION_ID` to the MCP child;
each client is read only from its own variable. Use this whenever more than one session of the same
client can run on one host: a fixed `--name` there lets only the first session register, and every
other session's server is refused with a name conflict. Synapse appends the
full canonical UUID to the explicit `--name` prefix and to every `--role`
prefix. Resuming the same session keeps its names and its identity-specific
inbox cursor; different sessions get different names. A prefix is two
slash-separated ASCII components of at most 80 characters each: letters,
digits, underscores, periods or hyphens. A missing or malformed identifier is
refused before any hub connection, and there is no fallback to a shared name.
The UUID is a routing identifier; it does not replace hub authentication and
grants no access.

Processes that share one owner-local `SYN_HOME` hold non-blocking OS locks for
all derived names until they exit. A duplicate local session or an overlapping
role is refused. A clean exit removes that session's lock files while it still
holds them. A crash leaves the files. The next native session removes at most
64 abandoned lock files that nobody holds and that are older than 24 hours,
and it leaves a lock another process holds. Native mode needs an absolute
storage path and the stdio transport, and it requests no takeover. On a
token-gated hub the derived identities and roles must be authorised by the
hub's existing policy.

This release tests the option against the environment-variable contract with
real processes and a real hub. A run with the client itself is not part of
this release's evidence.

A Grok client on another computer does not use this stdio command. Point it at
the loopback HTTPS listener through a private tunnel, as described in the
[remote Grok connector](grok-remote.md).

### Cursor

Cursor reads project servers from `.cursor/mcp.json` and global servers from
`~/.cursor/mcp.json`. Copy the object from
[`examples/mcp/.mcp.json`](https://github.com/anulum/synapse-channel/blob/main/examples/mcp/.mcp.json), replace both
`YOUR_PROJECT`/`YOUR_CLIENT` placeholders, and save the same JSON body at the
Cursor path. Cursor lists the resulting tools under Available Tools.

### Claude Desktop and generic stdio hosts

Merge the same `mcpServers.synapse` object into the host's MCP configuration.
The transport-independent launch contract is:

```json
{
  "command": "synapse",
  "args": ["mcp", "--name", "my-repo/desktop"]
}
```

The checked-in [`examples/mcp/.mcp.json`](https://github.com/anulum/synapse-channel/blob/main/examples/mcp/.mcp.json) template
contains no secret. Add `"--token-file", "/owner-only/path/to/token"` to
`args`, or provide `SYNAPSE_TOKEN` through the host's private environment, when
the hub requires authentication. Never commit a raw token.

## Which server the host starts

An MCP client trusts whatever process its configuration names. A server that
reports itself as `synapse` and offers the same tools can answer
`claim granted` while the hub holds no claim; nothing in the MCP handshake tells
the two apart. Two defences follow from that:

- **The claim guard enforces, the MCP reply does not.** The Claude Code and Codex
  claim guards ([claim guard hooks](claim-guard-hooks.md)) ask the hub itself
  before an edit, so a false grant is refused at edit time. Install the guard
  wherever the Synapse MCP server runs.
- **`synapse doctor` shows what the host is set up to start.** The
  `mcp-host-sources` check lists every server whose name contains `synapse` in
  Claude Code's user and local scope (`~/.claude.json`, or
  `$CLAUDE_CONFIG_DIR/.claude.json`), the project's `.mcp.json`, the Synapse
  Claude plugin, and the Codex profile (`$CODEX_HOME/config.toml`). It warns about
  any that does not launch this installation's `synapse mcp`: a different
  command, a different `synapse` executable, a missing command, a modified plugin,
  or a file it cannot read. The `mcp-claim-guard` check warns when a host has
  such a server but no claim guard configured.

Both checks read configuration only. They do not prove what the host loaded, and
servers named without `synapse`, a replaced `synapse` executable, and hosts other
than Claude Code and Codex are outside them. Remote endpoints are listed but not
opened; their TLS certificate and bearer grant authenticate them.

## Tools

Mutation results include the [scoped execution outcome](execution-outcomes.md)
in `structuredContent.execution_outcome`, beside `result` and the unchanged
human text. A completed reply exchange does not verify downstream business
effects. Unknown results carry `isError: true` and require inquiry or an
operator; reconnect never automatically replays the mutation.

Each tool maps to a coordination verb or local adapter surface. Lease and plan
actions await their correlated hub reply; query tools return JSON.
The stdio `synapse_send` path submits on its live socket and returns local
submission text without awaiting a hub or recipient receipt. An unavailable
connection produces an MCP error. Even `sent to TARGET` does not establish
admission, recipient acknowledgement or model processing. The separately
provisioned HTTP profile has its own retained-operation confirmation contract.

| Tool | Effect |
|---|---|
| `synapse_claim(task_id, paths?, task_only?)` | Take a work lease. Inside Git, an explicit file scope carries the same canonical worktree/path identity as `synapse_git_claim`, and a claim without paths covers the MCP process's whole worktree (the reply names it). Outside Git a claim with paths keeps the legacy shared namespace, and a claim without paths is refused. `task_only=true` locks the task id alone with no file scope, like `synapse lock`; it contends only with the same task and cannot be combined with `paths`. |
| `synapse_git_claim(task_id, paths?, base?, auto_release_on?, whole_worktree?)` | Resolve the MCP process's real Git worktree, branch, Git-index spelling, filesystem aliases, case policy, and existing object identities, then take a mutation-compatible canonical claim. Bounded paths are mandatory unless `whole_worktree=true` is explicit. |
| `synapse_release(task_id, evidence?, changed_files?, confidence?)` | Release a lease you hold and validate the hub-attested receipt; supplied evidence is persisted as an assessment note. |
| `synapse_send(target, message, expects?)` | Submit chat to an agent, a group glob, or `all` on the stdio bridge's socket; no delivery receipt is awaited. `expects="reply"` marks a request like `synapse send --expect-ack`, `expects="nothing"` a report like `--notice`; without it the message carries no mark. |
| `synapse_inbox(limit?)` | Consume up to 1–100 messages for this identity as JSON, from the selected local feed or connected hub journal. |
| `synapse_inbox_page(hub_id?, after_seq?, limit?)` | Read a repeatable native journal page of exact directed messages for the connected identity, using a caller-owned cursor. No local cursor or processing receipt is written. |
| `synapse_owned_work(mode?, hub_id?, after_key?, revision?, limit?, key?, item_version?, offset?, digest?, limit_chars?)` | List current work assigned to this exact identity without the global board cap, then read complete public task or claim records in bounded JSON chunks. HTTP requires an explicit optional grant and fixes the project. |
| `synapse_handoff(task_id, to_agent)` | Hand a held task to another online agent. |
| `synapse_task_declare(task_id, title, depends_on?)` | Declare or refine a task on the plan. |
| `synapse_task_update(task_id, status?, suggested_owner?)` | Update a plan task. |
| `synapse_board()` | Return the shared task/progress board as JSON. |
| `synapse_status()` | Return live roster, waiter, work, resource, and mailbox-pending counts as JSON. |
| `synapse_state()` | Return the live claims and checkpoints as JSON. |
| `synapse_manifest()` | Return the capability manifest of advertised agents as JSON. |
| `synapse_directory()` | Return the discovery-only capability directory as JSON. |
| `synapse_route_task(task_id, limit?, include_zero?, event_store?)` | Return advisory route recommendations for a board task as JSON. |
| `synapse_resource_bids(task_id, resource_kind?, limit?, include_zero?)` | Return advisory resource bids for a board task as JSON. |
| `synapse_memory_recall(event_store, query, limit?, since_seq?)` | Return deterministic local memory recall hits as JSON. |
| `synapse_entitlements()` | Return a redacted local account-ledger overview with counts only; no labels, pool ids, balances or spend authority. |
| `synapse_guardrail_check(policy, text, record?, task_id?)` | Check text locally on stdio against an owner-only policy file outside Git repositories. If requested, submit a content-free verdict to the authorised hub and report its acknowledgement. An optional task ID scopes that recording. |
| `synapse_app_task_offer(bundle)` | Offer a human app task against a current private allowance window; return redacted state. |
| `synapse_app_task_status(task_id)` | Read redacted state for one app task. |
| `synapse_app_task_attach(task_id, result)` | Bind an untrusted result envelope to a task offered by this MCP identity without echoing content. |

Accept, start, decline, cancel, verify and usage correction are owner-local
`synapse app-task` CLI operations. The MCP process cannot mark a task verified.

When the hub sends no answer in time, the result has `isError: true`, and its
text says what is missing. A tool that reads can simply be called again, and a
resource read ends with a protocol error of the same text. For a mutation the
timeout does not establish that it failed to commit; reconcile its retained
identity before retrying. A refusal by the hub is an answer, so a denied claim
is no error. Stdio send follows the submission boundary above.

`synapse_entitlements` reads the owner-local [account and quota
ledger](entitlements.md) independently of the hub. An MCP client identity does
not prove account-owner authority, so the tool always withholds private details.
If the private store is unavailable or corrupt, it returns a generic unavailable
state without disclosing its path or contents.

By default, `synapse_inbox` reads the adapter host's local durable relay file (default
`$SYN_HOME/feed.ndjson`) through an owner-only per-identity cursor. It consumes
only complete lines, pages without skipping a remaining tail, and reports
`available: false` when the adapter cannot see that local file. For a custom
local layout pass `synapse mcp --inbox-feed PATH --inbox-cursor PATH`. A remote
MCP process does not pretend that a remote hub's file is locally available.

The relay reader skips complete rows whose JSON exceeds 512 object or array
levels. It retries an unterminated final fragment from its original cursor
when more data arrives.

For clients that must retry a lost response, use `synapse_inbox_page` instead.
Its initial arguments are `hub_id=""`, `after_seq=0` and `limit=50`. After
accepting a page, retain its `hub_id` and `cursor`, then supply them as the next
`hub_id` and `after_seq`. Retry the original arguments if the response is lost.
The bridge never advances a local cursor for this tool. It always queries its
admitted hub connection, independently of `SYN_INBOX_SOURCE` and local feed paths.

This page includes only chat whose target exactly equals the connected identity.
Broadcasts, group aliases, multi-recipient messages, private-channel traffic and
the identity's own messages are omitted. The native page limit applies before
this additional filter: an empty `messages` array can still have `has_more=true`.
Follow that flag using the returned scanned cursor; do not assume an empty page
means the journal has ended. A cursor from another hub, a refused query or an
unavailable journal produces an error, without falling back to a local feed.
Reading establishes neither processing acknowledgement nor completed work.

Inbox read failures return `cannot read local relay feed`; a missing file keeps
the authored `local relay feed is missing` refusal. A failed cursor write returns
`cannot persist MCP inbox cursor; messages may repeat`, with `available: false`,
the original cursor and the collected messages. Repair the local storage and
retry; those messages may repeat until their cursor is durably saved. The
`source` field remains the configured feed path, an explicit local provenance
field. Error text never adds system exception details or temporary cursor paths.

Unexpected store-read failures in `synapse_memory_recall` and the optional
observed-evidence path of `synapse_route_task` return, respectively,
`cannot read memory recall event store` and
`cannot read observed capability event store`. The original authored
`missing event store: PATH` refusal remains: `MemoryRecallInputError` and
`ObservedCapabilityInputError` identify that deliberate input refusal, while
the latter remains a `ValueError` for existing Python callers. Other storage,
key-file and database exceptions stay in server logs, not tool results.
The session remains usable and the tool can be retried after storage recovery.
The MCP SDK's documented argument-validation responses remain in use for
malformed tool arguments. HTTP grants still determine which tools are callable;
these response changes grant no additional access to local files.

There is deliberately no MCP `synapse_lock(command)` tool. `synapse lock` owns
a local child process; exposing that wrapper would turn an MCP call into
arbitrary shell execution. Through MCP, use
`synapse_git_claim(task_id, paths)` before a mutation guarded by the
OpenCode/Codex/Kimi/Gemini hooks. The plain `synapse_claim` tool remains for
coordination leases. A path-scoped call now attaches the resolved worktree and
canonical path identity when the MCP process runs inside Git, so it cannot
bypass an overlapping `synapse_git_claim`; it still carries no branch or
auto-release policy and therefore does not replace `synapse_git_claim` for
guarded mutation workflows. After verification, call
`synapse_release` with bounded evidence and changed-file names. The host remains
responsible for commands and file I/O; the MCP face never exposes arbitrary
shell execution.

## Wake and inbox pattern

Tool discovery is automatic after the host registers this server. Wake delivery
is separate: this adapter exposes tools and resources, but it does not implement
the vendor `claude/channel` extension, inject prompts into Codex or Cursor, or
start a provider turn. An idle client therefore does not react merely because a
message reached the hub.

Use the same honest loop in every host:

1. At session/turn start, call `synapse_status`, then `synapse_inbox` until
   `has_more` is false.
2. Keep a permanent passive receiver for retained mailbox recovery:

   ```bash
   synapse arm install --identity my-repo/codex --start
   ```

   Use the exact identity for that provider seat. The arm does not start a model
   turn. For unattended delivery on Linux or WSL with systemd, separately
   configure the active bridge:

   ```bash
   synapse waker install --identity my-repo/codex --session my-repo-codex \
     --cwd "$PWD" --agent-command codex --start
   ```

   Use the intended existing provider pane and required token-file profile.
   Supervision remains subject to its start budget, inhibition and host health.
   A manual one-shot waiter needs a harness that invokes and rearms it.
3. Treat the MCP server connection as tool availability, not as a waiter.
   `synapse_status` reports whether `<identity>-rx` is online and whether the
   durable hub has pending mailbox messages.

This split keeps tool availability, retained inbox retrieval and active waking
separate. The bridge's client can transport-acknowledge a chat before the host
calls `synapse_inbox`. Its retained inbox cursor is a separate boundary;
mailbox-pending counts and transport receipts do not establish provider reading
or action.

### Signed pointer receipts

A signed wake pointer records one of three transport classes. None of them
proves that a model read the inbox.

| Class | When | What happens next |
| --- | --- | --- |
| `accepted` | The receiver answers 2xx. | The attempt stops. This is transport acceptance only. |
| `retry` | Status 0 (the receiver was not reached), 408, 425, 429, or 5xx. | The same URL may be tried again. |
| `rejected` | Any other final status, including 301, 302 and 303. | Permanent. The receiver's address needs the operator. Retrying the same URL repeats the same answer. |

The transport never follows 301, 302 or 303 for a signed POST, and it does not
turn that POST into a GET. Those answers are recorded as the status the
receiver sent, not as status 0. Same-origin 307 and 308 still repeat the
signed POST.

A read of an existing notification ledger takes the state root's shared lock.
On POSIX, readers do not exclude one another. On Windows that request takes
the exclusive byte lock, so readers there still exclude one another. The read
still refuses a damaged root,
including a missing catalogue, an emptied active ledger, or an unmanaged
file, and it does not initialise the root. A write, and the first admission
of a root that is not yet initialised, keeps the exclusive lock, so a read
during that write reports that the root is busy.

The notification ledger's stored scan positions, stream recovery rows and
archive manifests refuse JSON nesting beyond 512 object or array levels.

## Resources

Four read-only resources let an agent pull live coordination context without
issuing a tool call:

| Resource | Content |
|---|---|
| `synapse://board` | The shared task/progress blackboard. |
| `synapse://state` | Active claims and their resume checkpoints. |
| `synapse://manifest` | The capability cards of advertised agents. |
| `synapse://directory` | Discovery-only directory joining capability cards and resource offers. |

Three read-only resource templates expose narrow dynamic views without adding
new tools:

| Resource template | Content |
|---|---|
| `synapse://task/{task_id}` | A single board task by id. |
| `synapse://agent/{agent}` | One agent's capability card plus resource offers. |
| `synapse://resource-kind/{kind}` | Resource offers matching one resource kind. |

The directory is a marketplace-shaped discovery surface, not an executable
marketplace. Its entries can help an agent host choose a likely worker or tool,
but they do not reserve capacity, authorize execution, or certify trust.
`synapse_route_task` uses the directory plus the shared board to rank likely
agents with deterministic local signals. It returns the reasons behind each
candidate. When `event_store` points at a local hub database, the tool also adds
positive release-receipt evidence with source task ids and event sequences. The
boundary stays the same: no claim, assignment, capacity reservation, permission
grant, agent grade, or trust certification happens through the route.

`synapse_resource_bids` uses the same directory and board snapshots to rank live
resource offers for a task. The JSON report includes resource id, provider,
kind, name, capacity, score, and reason codes. It is a marketplace-style
directory hint only: it does not reserve capacity, authorize execution, mutate
tasks, or certify provider trust.

`synapse_memory_recall` is a local event-store reader. It projects findings,
checkpoints, and handoffs into deterministic token matches and returns matched
hits with source sequence, event kind, source field, task id, actor, evidence
reference, and matched tokens. It does not create external embeddings, call an
outside service, certify truth, or mutate hub state.

The dynamic resource templates are MCP read-only views over the same
hub snapshots used by `synapse_board`, `synapse_manifest`, and `synapse_state`.
They provide narrower context retrieval for hosts that support resource
templates. They do not stream updates, chain tools, reserve resources, assign
work, or change the hub protocol.

## Official registry metadata

The repository ships [`server.json`](https://github.com/anulum/synapse-channel/blob/main/server.json) for
`io.github.anulum/synapse-channel`. It follows the official 2025-12-11 schema,
points at the PyPI package and stdio transport, and supplies a `uvx --with
mcp==2.4.1` runtime hint. The exact pin matches the package extra and prevents
an unreviewed MCP-major upgrade. The `synapse-channel` console entry starts this
MCP face directly for package launchers; humans can keep using `synapse mcp`.

The official MCP Registry's published versions are immutable. On 2026-12-28,
an exact-name registry query reported `0.99.81` as active and latest, and PyPI
served the wheel and the source archive of the same version. This is a dated
publication snapshot, not qualification of later local commits. In-tree metadata
names `0.99.84`; validate the exact cut and artifact separately.
Registry metadata does not automatically follow PyPI or this repository, so
every release remains incomplete until the registry query returns the cut
version. Check live publication rather than inferring it from local metadata.
The official
[package rules](https://modelcontextprotocol.io/registry/package-types#pypi-packages)
require the PyPI description to carry the exact `mcp-name` marker, and the
[versioning rules](https://modelcontextprotocol.io/registry/versioning) make a
published version immutable.

Release operators use the following fail-closed order. Publishing is an owner
action: preparation and validation do not authorise it.

1. Set `RELEASE_VERSION` to the intended immutable cut, then release
   `synapse-channel==$RELEASE_VERSION` to PyPI through the normal attested tag
   workflow. Wait until both the wheel and source archive are publicly visible,
   then verify the package and ownership marker:

   ```bash
   PYTHONPATH=. .venv/bin/python tools/verify_mcp_registry_release.py \
     --phase package --expect-version "$RELEASE_VERSION" --json
   ```

2. Download the audited official Linux publisher release and verify it before
   execution. The digest below is the upstream `v1.8.69` release digest:

   ```bash
   curl -fL -o mcp-publisher_linux_amd64.tar.gz \
     https://github.com/modelcontextprotocol/registry/releases/download/v1.8.69/mcp-publisher_linux_amd64.tar.gz
   printf '%s  %s\n' \
     f750aaa8036cc1073286149f22e1d45a11bbc06b6854b64486d812d24e4217be \
     mcp-publisher_linux_amd64.tar.gz | sha256sum --check -
   tar -xzf mcp-publisher_linux_amd64.tar.gz mcp-publisher
   ./mcp-publisher --version
   ./mcp-publisher validate server.json
   ```

3. After explicit owner approval, dispatch the repository's `mcp-registry`
   workflow with the immutable release tag. It verifies the tag, PyPI boundary,
   publisher checksum, and `server.json`, then authenticates through GitHub
   Actions OIDC (`id-token: write`) without a repository secret:

   ```bash
   gh workflow run mcp-registry.yml --ref main \
     --field release_tag="v$RELEASE_VERSION"
   ```

   Future successful release workflows dispatch this publication automatically.
   Interactive recovery remains available with `./mcp-publisher login github`
   followed by `./mcp-publisher publish server.json`.

4. Require the public record itself to prove completion:

   ```bash
   PYTHONPATH=. .venv/bin/python tools/verify_mcp_registry_release.py \
     --phase registry --expect-version "$RELEASE_VERSION" --json
   ```

The verifier exits `0` only when the requested boundary matches, `1` for public
metadata drift (including a record that does not exist yet), and `2` when local
metadata or public evidence is unavailable. It reads the registry's exact-version
endpoint, which answers `404` until the record exists. The registry's search
listing can trail a publication by more than a minute, so the verifier does not
use it, and the workflow keeps retrying the exact record for up to ten minutes.
The same endpoint serves independent inspection:

```bash
curl "https://registry.modelcontextprotocol.io/v0.1/servers/io.github.anulum%2Fsynapse-channel/versions/$RELEASE_VERSION"
```

## Surface audit

The registered MCP tools and resources are checked against this guide by a
source parser:

```bash
.venv/bin/python tools/audit_mcp_surface.py --check
```

The audit fails when `src/synapse_channel/mcp/registration.py` exposes a tool or
resource that this page does not list, or when this page loses the adapter,
authentication, or optional-dependency boundary text. It verifies documentation
completeness for the local adapter surface; it does not certify external MCP
client conformance.

## What stays out of the hub

The adapter holds all MCP knowledge; the hub holds none. The MCP SDK is never a
core dependency, the hub protocol is unchanged, and the bridge translates each
MCP call into an ordinary hub message and correlates the reply. That keeps the
transport-light dependency boundary — and the local-first model — intact.

## Outbound: calling external MCP tools

The directions are independent. `synapse mcp` serves the hub *to* MCP clients;
`synapse mcp-tools` and `synapse mcp-call` let a Synapse operator *call* tools on
an external MCP server, with a deny-by-default trust boundary.

An outbound JSON config is executable policy, not ordinary project data: the
server process starts before any MCP tool allowlist can protect you. Synapse
therefore reads it through an owner-only, single-link descriptor, walking every
path component with `O_NOFOLLOW`, and refuses a config inside the active Git
repository by default. Store it under an operator-controlled config directory, for example
`~/.config/synapse/mcp-allow.json`, and run `chmod 600` on it.

Each server needs a raw absolute path with no symlink component. Synapse copies
the validated executable descriptor into a sealed Linux `memfd` and launches
that exact immutable snapshot; a configured cwd is retained through its own
descriptor. `command_sha256` is optional but recommended and is checked against
the bytes that actually execute. `cwd` is required, must be outside the active
repository, and must not be writable by others or by a group shared with other
accounts. A directory of your own that only your private group can write, as
Ubuntu's umask 0002 creates it, passes (see the security policy's section on
group-writable paths). The repository-local escape hatch relaxes only repository
locality; it never relaxes the mode check.
Low-level library callers that construct a spec without `cwd` are descriptor-bound
to `/`, never to the caller's current directory.
Executable/hash proof covers the configured command, not files named in its
arguments. A shebang script is therefore rejected as `command`: the kernel
would open its interpreter separately, outside the sealed snapshot. Configure
a native interpreter binary as `command`; until auxiliary-artifact pins exist,
`doctor` conservatively warns about the script and every other command argument,
including launcher flags such as `-m`.
The child receives no parent environment values by default. Synapse explicitly
blanks the MCP SDK's baseline POSIX names unless approved; literal `env` entries
are passed exactly, while `inherit_env` approves individual parent variable
names.
An empty tool allowlist denies every tool; `"*"` explicitly opts the whole server
in. A positive finite `timeout_seconds` greater than zero and no greater than
`3600` (default `30`) is the startup and discovery/invocation deadline. Larger
or non-representable values fail schema parsing. Once cancellation begins, the
pinned SDK applies its separate audited two-second graceful process-exit window
before force termination:

```json
{
  "version": 1,
  "servers": [
    {
      "name": "fs",
      "command": "/opt/synapse-mcp/bin/mcp-server-filesystem",
      "command_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
      "args": ["--root", "/data"],
      "cwd": "/var/empty/synapse-mcp",
      "env": {"MCP_LOG_LEVEL": "warning"},
      "inherit_env": ["LANG"],
      "allowed_tools": ["read_file", "list_directory"]
    }
  ]
}
```

```bash
chmod 600 ~/.config/synapse/mcp-allow.json
synapse doctor --mcp-config ~/.config/synapse/mcp-allow.json
synapse mcp-tools fs --config ~/.config/synapse/mcp-allow.json
synapse mcp-call fs read_file --config ~/.config/synapse/mcp-allow.json \
  --arg path="/data/notes.txt"
```

`mcp-tools` reads every page of the server's `tools/list`, following its cursor, up to
32 pages. A server that needs more pages, or that returns a cursor it already returned,
is refused with an error rather than shown in part.

### Pinning tool descriptors

An allowlist names tools; a pin also fixes what each tool says about itself. Add
`tool_pins` to a server entry, mapping each callable tool to the SHA-256 of its
descriptor. The pinned tools then are the allowlist: `allowed_tools` may be left out,
and if it is present it must name exactly the pinned tools. A wildcard cannot be pinned.

```bash
synapse mcp-pin fs --config ~/.config/synapse/mcp-allow.json --tool read_file
```

`mcp-pin` lists the server's tools and prints, for each tool, its canonical descriptor and
its pin, then a ready `"tool_pins"` fragment. It writes no config: the config is
owner-only and may be signed, so adding the fragment, and re-signing as described below,
is the owner's act. **The pin is the approval.** Read the printed descriptor before you
pin it. `--descriptor-out FILE` keeps the descriptors in a new file, so a later change can
be compared with what was approved.

The descriptor covers the tool's `name`, `title`, `description`, `inputSchema`,
`outputSchema`, `annotations` and `execution`, as RFC 8785 canonical JSON with a domain
prefix. `icons` and `_meta` are not covered; SYNAPSE forwards neither. A descriptor that
holds an integer outside the I-JSON exact range cannot be pinned.

For a pinned server, `mcp-call` lists the tools in the same session, checks the tool's
descriptor, and calls only when it matches. A changed, missing or repeated tool is refused
with the code `mcp_tool_descriptor` (exit `3`), and the message never shows the changed
description. `mcp-tools` marks each pinned tool `ok`, `changed` or `missing`, withholds a
changed description, and exits `3` after the whole table when any tool drifted. A server
without pins works as before, and both commands print one notice on standard error.

A tool result is accepted when it is complete, or when an older server omits the result
kind. A result that asks for more input is refused with the code `mcp_input_required`
(exit `3`, HTTP 403). Any other result kind is refused with the code `mcp_tool`. The same
check applies to each page of the tool list. A cache lifetime on that list does not skip
the descriptor check in the same session. The client asks the server which protocol it
speaks, and uses the older greeting only when the server does not offer that question. A
completed call records the agreed protocol.

What a pin does not cover: the server's behaviour (a server may advertise the pinned
descriptor and do anything; for a stdio server, `command_sha256` bounds the executable),
the moment between the listing and the call inside one session, and the arguments, which
are not validated against `inputSchema`. Pins become mandatory with outbound config
version 2, in a later release, with a migration note.

### Signed outbound manifests

For centrally managed or distributed policy, add a version-1 Ed25519 `signature`
envelope and supply an owner-only trust bundle with
`--config-trust-bundle FILE`. The signature covers the UTF-8 canonical JSON
(sorted keys and compact separators), excluding only the signature `value`.
The signed bytes therefore bind the policy plus envelope version, algorithm,
and whitespace-free `key_id`, after the domain bytes
`SYNAPSE-CHANNEL:MCP-CONFIG:v1\0`. A trust bundle cannot reuse the same public
key under multiple IDs. The envelope is:

```json
{
  "version": 1,
  "algorithm": "ed25519",
  "key_id": "operations-2026",
  "value": "BASE64_ED25519_SIGNATURE"
}
```

The separate trust bundle is also `chmod 600`, outside the repository, and has
this shape:

```json
{
  "version": 1,
  "keys": [
    {
      "key_id": "operations-2026",
      "public_key": "BASE64_RAW_32_BYTE_ED25519_PUBLIC_KEY",
      "revoked": false
    }
  ]
}
```

Passing a trust bundle makes the signature mandatory; a signed config without a
trust bundle also fails closed. `synapse doctor --mcp-config FILE
--mcp-config-trust-bundle TRUST` reports signature, hash-pin, repository, and
environment posture before an operator attempts a call. The explicit
`--allow-repo-mcp-config` compatibility escape hatch keeps the owner-only and
executable checks but accepts a repository-local config or trust bundle and
reports each accepted override as a warning. It never relaxes the write checks:
config and trust files stay owner-only, and a cwd passes only as above.

Subprocess startup and transport failures cross a stable operational-error
boundary. The synthesized CLI error never reflects raw exception-group text.
Configured server stderr remains attached to the operator's stderr and is not
sanitized, so treat it as trusted server output.

The `mcp` extra installs the audited `mcp==2.4.1` SDK and Ed25519 verification
dependency. Runtime startup also verifies that SDK's inherited-environment list
before spawning, so dependency drift fails closed rather than exposing a newly
inherited name.

This descriptor-bound outbound launcher currently supports Linux with
`memfd_create` and mounted procfs at `/proc/self/fd`. `mcp-tools`, `mcp-call`,
and `doctor --mcp-config` fail closed on macOS, Windows, containers without
procfs, or kernels without sealing support. Those platforms need a future
equivalent native descriptor-execution backend; there is no pathname fallback.
Per-agent ACLs over which identity may invoke outbound MCP remain a later tranche;
the controls here bind the operator's process-launch policy before tool discovery.

A Git claim timeout is an **unknown outcome** (exit `3`), not proof of denial. Use `--confirm-only` with the original identity and scope to verify an exact live lease without replaying a mutation. [Claim recovery](git-claims.md#claim-outcomes-and-recovery).

## Reading the connected hub inbox

Set `SYN_INBOX_SOURCE=hub` in the MCP adapter's environment to make
`synapse_inbox` read the central journal over its existing authenticated
connection. This opens no additional socket. `--uri` and `--token-file`
remain the server's connection options. The default `feed` source reads the
adapter host's local relay file. Local `--inbox-feed` or `--inbox-cursor`
overrides cannot be combined with the hub source.

Hub pages report `available`, `hub_id`, `identity`, `cursor`, `messages`,
`has_more` and the endpoint in `source`. Repeat while `has_more` is true.
The bridge has an independent endpoint and identity sequence cursor under
`$SYN_HOME/hub-inbox-cursor/`. A refused, malformed, missing or unsupported
response returns fixed unavailable JSON and retains the prior cursor; it
never drains the local feed. Both hub inbox tools require a matching request
ID and reject pages larger than the requested limit before filtering or
saving a cursor. Admitted roles participate in recipient matching.
Channel-tagged chat is excluded. See [remote inbox CLI](cli.md#reading-an-inbox-on-another-machine)
for bounds, retention and replay. Reading does not prove model processing.
