# Troubleshooting

Symptoms, diagnostics and recovery steps for common problems. Match the exact
client, configured profile and reported close code before choosing a remedy.

## `[NAME] Could not reach hub at ws://…`

The client could not open a WebSocket to the hub. `synapse git-release` prints
this line on standard error and exits 69, then says that claims of that name
may stay held and prints the `synapse release` command. The installed git hook
does not fail the commit. See [Git-native claims](git-claims.md).

In order of likelihood:

- **The hub is not running.** Start one — `synapse hub` (or `synapse team` for a hub
  plus workers). Confirm it is up with `synapse health` (exit `0` reachable, `1` not).
- **The `--uri` does not match the hub.** The default is `ws://localhost:8876`; if the
  hub runs on another `--host`/`--port`, pass the matching `--uri` to every client.
- **The port is taken or firewalled.** Start the hub on a free port
  (`synapse hub --port 8899`) and point clients at it.
- **It is a secured hub and you sent no token** — see [authentication](#a-secured-hub-refuses-me) below.

## `[NAME] The hub at … did not say which claims are held.`

`synapse git-release` signed in, but the hub ended the connection or did not answer within
two seconds. That was before it listed the claims, so nothing was released, or after the
releases were sent, so nobody knows whether it read them. The command exits 69, says that
claims of that name may stay held and prints the `synapse release` command. The hub ends the
connection for example when the seat proves its first key at the same moment; the hook of the
next commit then works again. When it happens at every commit, look at the load of the hub's machine and at
the hub's log.

## `[NAME] The hub refused to release 'TASK': …`

`synapse git-release` asked for the release, and the hub kept the claim. The line ends with
the hub's reason, and the command exits 1; the installed git hook does not fail the commit.
`epoch is stale` means that the task was claimed anew under your name since this machine
claimed it, for example by a second session. Look at the claim with `synapse state` and
release it from the machine that holds it now. `access denied: release on claim:TASK` means
that the hub's access rules let your name claim, but not release; its operator adds a rule
with the permission `release`. A claim that somebody else has released or
taken in the meantime is not reported: nothing of yours stays held.

## `[NAME] The hub at … did not answer the opening of the connection within …`

Nothing refused the connection, and nothing answered it. A machine accepts connections
for a hub that stands still, for example because its disk does not answer. A firewall that
drops the packets looks the same. A port without a hub refuses instead, and the command
says `Could not reach hub`. `synapse wait`, `synapse arm` and `synapse listen` wait for the
answer as long as for the welcome below, other commands until their `--ready-timeout` ends.
Look at the load of the hub's machine and at the hub's log, then try again.

## `[NAME] Connected to hub at … No welcome arrived within …`

The WebSocket opened, and the hub did not send its welcome before the client's
readiness deadline. `synapse wait`, `synapse arm` and `synapse listen` wait 60 seconds
for it, most other commands five; `--ready-timeout` sets another limit, except for
`synapse arm`, which has no such option. Inspect the hub's health, load and logs before
retrying.
A close or registration refusal has its own diagnostic.

## `[NAME] hub at capacity: too many connections … (code 4013)`

The hub is up and serving every already-connected agent, but its connection
table is full, so it closed your new socket with code `4013`. This is **not** an
outage — the clients already online keep working. It happens when many terminals
accumulate: each holds a command socket and a persistent `-rx` waiter, and
presence daemons add more, so a large fleet can reach the ceiling.

- **Free a slot.** Reap stale waiters you no longer need (`syn-reap` removes this
  identity's own waiter sidecar) and stop terminals that have exited but left
  daemons behind.
- **Raise the ceiling.** Restart the hub with a higher budget —
  `synapse hub --max-clients 512` (the default is 256). Also size the independent
  `--max-connections-per-host` budget; increasing only the global cap can still
  leave one workstation refused with code `4015`. Restarting disconnects clients.
  An unbounded waiter or supervised receiver retries; ordinary one-attempt
  clients need their caller to reconnect. Check readiness and pending messages.
- **Retry.** The cap is transient under churn; a moment later a slot usually frees.

## `[NAME] the signed registration reached the hub outside its time window … (code 4013)`

A client signs its registration, and the hub accepts that signature for ten
seconds. A hub or a workstation that stands still for longer, for example for
lack of memory, reads it too late. The key is not refused: connect again. An
unbounded waiter does so by itself. The hub logs `registration signature expired`
with the age of the signature. If an idle hub repeats the refusal, compare the
clocks of both machines.

## A WebSocket handshake fails through an SSH tunnel

The hub checks the exact HTTP Host authority before admitting a WebSocket
upgrade. A tunnel that forwards a different local port sends that local port in
Host; the hub can refuse it with HTTP `403` even though the SSH connection works.
Keep the local forwarded port equal to the hub's listening port, or configure an
explicit advertised authority for the intended route. See
[exposure controls](paranoid-mode.md). Do not disable the Host check.

The Python client ends the unsuccessful attempt, clears readiness and reports
`WebSocket handshake failed` when verbose output is enabled. `synapse health`
returns `1`; `synapse who` reports an unreachable hub and returns `1`. Neither
prints a transport traceback. Correct the URI or forwarding destination before
retrying; a failed handshake does not establish a registered agent.

## A waiter exits at once, or seems to loop re-arming

`synapse wait` is a *one-shot* wake primitive — it is meant to exit and be re-armed:

| Exit code | Meaning |
| --- | --- |
| `0` | a matching message arrived (it is printed) |
| `1` | the hub was unreachable |
| `2` | it waited the full `--timeout` and nothing arrived |
| `3` | a finite wait's connection dropped — **re-arm, do not treat as an error** |

An unbounded `--timeout 0` wait re-arms itself after its first established
connection drops and keeps retrying temporary hub unavailability. Re-arming a
finite wait on exit is normal. A *tight* external re-arm loop almost always
means you are being woken by traffic that is not for you — see the next two
entries.

If that waiter is supposed to wake a terminal provider unattended, do not make
the agent itself responsible for re-arming it. Install the exact-seat bridge
with `synapse waker install --identity NAME --session SESSION --cwd "$PWD"
--agent-command PROVIDER --start`, then inspect all layers with `synapse waker
status --identity NAME`. A healthy verdict requires durable desired state,
active systemd service, valid tmux identity binding, and a live provider pane.

## The message is durable but the terminal agent did not wake

This usually means only the passive `synapse arm` receiver is alive, or an
unsupervised `agent-tmux wait` process exited. Presence and mailbox delivery are
not proof that a provider turn was invoked.

1. Run `synapse waker status --identity NAME`.
2. If `desired state: inhibited`, read the recorded reason and use `waker
   resume` only after the malfunction is resolved.
3. If the service is inactive but desired state is armed, inspect
   `journalctl --user -u "$(systemd-escape --template=synapse-waker@.service --
   NAME)"` and the reported main status/restart count.
4. If the provider is unavailable, inspect the exact tmux session and its
   `SYN_PROJECT`/`SYN_IDENTITY` binding. Do not restart or replace the terminal
   merely to make the service green.
5. If `pending wake: yes`, the routing hint is retained while the provider is
   busy, modal, starting, or otherwise unsafe for injection.
6. If the log says `the registry entry cannot be written for now`, make room in
   the file system of `$XDG_RUNTIME_DIR` (`df -h "$XDG_RUNTIME_DIR"`). The waiter
   goes on meanwhile and needs no restart. A restart before the line `the
   registry entry is written again` loses a wake that is still queued; its
   message stays in the inbox.

To terminate a malfunctioning bridge without losing the provider terminal, use
`synapse waker stop --identity NAME --reason "…"`. The inhibit is written
before systemd stops the exact bridge, and only an explicit `waker resume`
permits automatic restart again.

## `[NAME] connection to ws://… closed; re-arm the waiter.`

The hub closed the connection (for example, during a hub restart or network
drop). This is expected. A finite wait exits with code `3` so its caller can
re-arm it. A `--timeout 0` (indefinite) wait prints the diagnostic, re-arms
internally after a bounded delay, and continues through temporary connection
failures. A superseding waiter or identity refusal remains a terminal verdict;
the old waiter must yield rather than steal or hammer the governed identity.

### Right after a hub restart, `who` / `health` fail and the port shows high Recv-Q

A mass reconnect storm is normal when dozens of waiters re-arm together. Wait
for the accept queue to drain (seconds to half a minute on a large fleet)
before diagnosing further. Prefer staggered restarts, a modest systemd
`RestartSec`, and reaping stale waiters before the bounce. Details:
[Warm-start reconnect storm](deployment.md#warm-start-reconnect-storm-mass-waiter-re-arm).

If this repeats, inspect the hub log. Accepted takeovers, takeover cooldown
refusals, name conflicts, and name-switch denials are logged with the sender
name, remote host, and close reason, without chat or task payloads.

If one name is taken over again and again — two waiters launched for the same
identity will each take the name back from the other, about once per cooldown —
the hub stops the war rather than logging it forever: after a few takeovers of one
name within a short window it **quarantines** the name, pinning whichever socket
holds it and refusing further takeovers for a minute (one `takeover quarantine …
reason=oscillation` warning, not a per-second stream). The fix for the underlying
churn is to run a single waiter per identity; the quarantine just keeps a duplicate
from disrupting the live owner.

## I wake on messages that are not addressed to me

A `--directed-only` waiter wakes on a message addressed to **you**, to a **group glob**
you are in (`quantum/*`), a **CEO** message, or a **`--priority`** message. Routine
broadcasts to `all` are suppressed. A glob counts as a group only inside a named
project: `*`, `*/*` or `q*/*` span projects, so they are broadcasts like `all` and do
not wake a directed-only waiter unless they are flagged priority.

An interactive `agent-tmux` pane bridge is stricter: it wakes only for an exact
identity, role, or group target. A global priority or CEO broadcast stays in the
inbox and does not inject a provider prompt. This prevents one announcement from
spending a provider turn in every terminal.

- **Since 0.42.0**, a priority or CEO message *directed at a different agent* no longer
  wakes you — it must still reach you (a broadcast, or one addressed to you).
- **On a multi-seat project**, arm the **seat** (`--for project/seat`) to wake only on
  seat-addressed traffic. Since 0.42.0 a message to the bare `project` is a routine
  project-level broadcast for a seat (it still reaches the seat's inbox, and a CEO or
  priority message still wakes it). Arm the **bare project** (`--for project`) — the
  default for the `syn arm`/`syn-wait` wrapper — if you want project-level messages
  to wake you.

## A wake prompt is pasted but remains in the input composer

`agent-tmux` must complete both halves of delivery: bracketed paste followed by
an Enter key after a second safety probe. Current provider composers may render
their input marker above status/footer rows, so the probe classifies the complete
visible pane. For Claude Code, the probe checks the composer between the two
rules and looks for busy or modal indicators back to the last completed turn.
The thinking mode next to the version in the footer can remain visible while
idle. A draft, partial box or active spinner prevents a new paste.

In a `codex` pane the probe reads the input row, the rows that touch it, the footer
and the row that a running turn shows above the input. An answer higher up never
blocks the wake, and a draft in the input row does.

A prompt that `claude` or `codex` suggests in its empty input is no draft. Both
draw it in faint type, and the probe reads the type of the row. Names in the status
rows of the footer do not count either: a folder, a branch or a session title may
contain a word such as `allow`. Only the keys that a running turn or a question
offers there block the wake.

The probe still refuses busy, modal,
unknown, or cross-identity panes and requires the exact fixed routing prompt to
remain visible, allowing only terminal line wrapping, before Enter is sent.
It does not equate `tmux send-keys` exit zero with provider consumption. A
post-submit capture must show that the prompt disappeared or that a newer idle
composer appeared after it. During asynchronous startup an ignored Enter leaves
the single prompt staged and pending; the bridge waits for a safe pane and retries
only Enter, never the prompt paste.

For opted-in OpenCode mini input readback, `readback-required` is a qualified
process awaiting an exact input check, not an empty-composer verdict. Status
does not invoke the editor. `readback-unavailable` means the current client or
private profile is not bound; preserve the terminal and inspect the configured
identity, session, pinned version and storage permissions. If a process ID is
invalid, leave the draft in place and allow a new observation. The bridge
requires the current pane and callback to supply valid process IDs. Avoid
editing the private response file to resume a pending wake. A mount that creates
requested private files as `0644` or directories as `0755` is unsuitable for
this profile until its creation semantics are qualified. Keep the privacy
checks enabled. A slow filesystem can also exhaust the five-second readback
window. A callback that finds an expired or replaced request leaves the
previous response intact. Check storage latency and allow a fresh probe
before retrying a pending wake. See the [managed OpenCode terminal
profile](opencode.md#wake-a-managed-mini-terminal), including its external-editor
limitation. A pane-consumption observation alone does not prove a model turn.

If `agent-tmux status` reports `pane readiness: update-required`, the update
chooser belongs to the already running managed provider process; it may be in a
detached tmux session even when visible terminals and the currently installed
binary are up to date. Do not kill or restart a visible Kitty/tmux terminal and
do not assume a package update changed the resident process. Check the exact
session named by the bridge, its identity binding, absolute provider command,
and the local pending-wake record.

New Synapse-managed Codex sessions disable startup update checks through
`--config check_for_update_on_startup=false`, which Codex documents for
centrally managed updates. Existing sessions are preserved. If one is already
on an update chooser, `agent-tmux` marks compatibility degraded and keeps its
pane receiver advertised while the wake stays pending; it does not select a
numbered choice or relaunch the provider. A version handover requires separate
owner authority and must preserve the old terminal until the replacement
session, exact binding, wake consumption, and semantic reply are all proven.

The diagnostic layers are intentionally distinct:

- `-rx` reachable: durable mailbox transport is available;
- `-pane-rx` visible: a pane bridge is currently advertised;
- `pending wake: yes`: a routing hint is retained locally but not yet consumed;
- `pane readiness: idle`: the provider composer can accept the fixed wake;
- semantic reply: the model actually handled the newest actionable message.

Do not report the first layer as proof of the last.

If `syn-name` reports `user/terminal-*` while the command runs inside a plausible
project checkout, upgrade or refresh the local runtime. That identity is only a
non-project fallback; the repository project must win. Pin a multi-seat identity
explicitly (`SYN_PROJECT=<project>` plus `SYN_IDENTITY=<project>/<seat>`) and
verify the matching `agent-tmux` session binding before re-arming the bridge.

## Messages are in the feed but `syn-inbox` shows nothing

Two independent causes:

- **The inbox cursor is consume-on-read and shared.** `syn inbox` advances a per-project
  cursor; if a prior drain (a boot read, a wake handler) already passed those messages,
  a later read shows empty. Re-read against the raw feed (`~/synapse/feed.ndjson`) to
  recover them, or give each reader its own cursor file.
- **A reply went to a name outside your project namespace.** Project membership is the
  `project/id` **slash** form. A reply addressed to `project-keeper` (a **hyphen** suffix)
  is *not* in project `project`, so `syn inbox --project project` will not show it. Send
  as the bare project (`project`) or a slash sub-identity (`project/keeper`), not a
  hyphen-suffixed name, so replies route back to where you read.

## A name conflict, or my agent's own sends are refused

A waiter must not hold the **bare** identity it waits for: the bare name equals the
sender name, so a message to the project would evict the waiter. Arm it as `name-rx`
(the wrapper does this by default). A re-arming waiter *takes over* its own name,
evicting a ghost holder of `name-rx`; if a fresh send is refused with a name conflict,
another live connection already holds that name.

A presence listener or stdio MCP bridge exits 78 if a live holder already
uses its name, the hub refuses the name, or its identity proof is refused.
Correct the name or identity configuration before restarting the client.

## A secured hub refuses me

A hub started with `--token <secret>` requires that token. Present it with `--token`,
`--token-file <path>` (so it is not visible in `ps`), or the `SYNAPSE_TOKEN` environment
variable — precedence is `--token` → `--token-file` → env. An unauthenticated socket gets
no welcome, roster, chat or presence frame, and is closed after `--auth-timeout` seconds
(default 10), so an idle connection cannot sit on the `--max-clients` budget. On an **open** hub the same
deadline applies to the first name-binding registration (`4012` reason
`registration timeout`); a first frame that does not bind is closed with
`registration required` (`4010`).

## A client is closed with `too many connections from host`

The hub refused this connection with close code **4015** because
`--max-connections-per-host` (default **32**) is already reached for the remote
host. This counts sockets, rather than terminals: receivers, hooks, waiters and
temporary commands all consume capacity. A 128-socket budget can be exhausted
by 20 terminals. Loopback clients share one host bucket; a reverse proxy can
also collapse many clients into one bucket.

Inspect active connections and the effective service command before changing
limits. Close only stale clients you own, or raise both the finite per-host and
global budgets with command/reconnect headroom. The global refusal is **4013**;
secured hubs can separately refuse an unauthenticated burst with **4014**.
See the [large local fleet profile](deployment.md#large-local-fleets-and-connection-limits)
for a 100-terminal capacity planning example and durable chat quotas.

This cap is separate from `--host-rate`, which meters frames, and from durable
ingress quotas. Passing `0` disables the connection-count cap; a finite sized
budget keeps resource use bounded. After refusal, reconnect or re-arm the
receiver and verify directed delivery receipts. A larger cap alone does not
prove reliable message delivery during a registration storm.

## `synapse doctor` warns that a filesystem is nearly full

`synapse doctor` checks the root filesystem by default because a full root disk
can break shell hooks, pipx shims, logs, and service state even when the project
checkout lives elsewhere. The warning includes the path, free MiB, and used
percentage. Free space by moving build trees, caches, logs, or virtualenvs off
the pressured filesystem before running long-lived coordination sessions.

To inspect the mount that holds a specific checkout or runtime tree:

```bash
synapse doctor --disk-path /media/anulum/GOTM
synapse doctor --disk-path "$XDG_RUNTIME_DIR"
```

## `lock: cannot execute …`

The claim was granted, but the operating system could not start the wrapped
command. Exit `127` means the executable or its script interpreter was not
found: check the executable path, `PATH`, and shebang interpreter. Exit `126`
means another execution refusal: check permissions and executable format.
The diagnostic names the executable and OS reason; it does not print command
arguments. Lock cleanup still attempts bounded, confirmed release. Check live
claims if reconnecting to the hub failed.

## `Could not acquire lock 'TASK': …` / `release refused for 'TASK': …`

- **Lock denied or timed out** — another agent may hold the lease. Wait, coordinate, or
  raise `--wait-timeout`. `synapse lock` runs the command after a confirmed grant.
- **`the hub did not answer the claim of 'TASK'`** — the claim was sent, no verdict
  came back, and the hub may hold the lease for your own name until it expires. The
  lock returned `3` and started no command. Look for the lease with `syn locks` and
  free it with the printed `synapse release` command before retrying.
- **Access denied** — the hub's ACL does not grant this operation. Lock and release
  report the addressed hub error and return failure. Review the owner's policy;
  increasing a contention timeout does not change an ACL grant.
- **Release refused** — you do not own that claim, the claim is absent, or the hub
  did not confirm the release. The command returns failure and does not report
  success. Check the live claim before retrying.
- **Invalid release receipt** — task and owner must match when supplied, repeated
  fields must contain strings, and freshness must be finite. The CLI rejects
  invalid receipt input before sending the release, leaving the claim held.

## A worker never replies on the channel

- Check the backend: `synapse worker --provider ollama --model <m> --base-url <url>`. For a
  no-network smoke test use `--provider rule` (deterministic canned replies).
- The model server (Ollama or any OpenAI-compatible endpoint) must be reachable at
  `--base-url`, and `--api-key-env` must name an environment variable that holds the key.
- A worker throttles itself with `--min-reply-interval`; it also ignores its own and
  service messages, so it will not answer presence or system traffic.

## `git error: …` on `git-claim` / `git-hook` / `git-release`

The git-aware commands resolve the branch and changed paths **client-side**, so run them
from inside a git working tree, on a branch. `synapse git-hook install` bakes the absolute
`synapse` path into the hook; pass `--synapse-bin` if it cannot be resolved from `PATH`.

## The hub refuses to start when bound off-loopback without a token

Binding `--host 0.0.0.0` (or any non-loopback address) **without** `--token` is **refused**,
not just warned about: the connection secret is the only thing standing between the channel
and the network, so the hub will not start unexposed by accident. Require `--token`, and if
you enable `--metrics`, require `--metrics-token` so the endpoint does not leak operational
metadata. To bind an unauthenticated off-loopback hub anyway (a trusted private network),
pass `--insecure-off-loopback` to downgrade the refusal to a warning.

## The hub refuses to start with a token over plaintext `ws://` off loopback

Binding off loopback *with* `--token` but without native TLS is also **refused**:
the shared token and every coordination frame would travel plaintext `ws://` and
be readable on the network path. Add native TLS (`--tls-certfile` and
`--tls-keyfile`), or keep the hub bound to loopback behind a
`wss://`-terminating reverse proxy. Merely adding a proxy does not make an
off-loopback plaintext bind pass the CLI guard. To bind token-over-plaintext on a trusted private
network, pass `--insecure-off-loopback` to downgrade the refusal to a warning;
`--paranoid` makes native WSS mandatory with no override.

## The hub cannot open an incompatible database

A database with missing required columns or an incompatible delivery schema
can refuse startup before the hub serves requests. The event store closes its
acquired SQLite or SQLCipher connection on any initialization failure, even if
a caller retains the exception traceback. Repeated failed opens therefore do
not retain those connections or their WAL ownership. Uncommitted changes roll
back when the connection closes; earlier schema DDL may already be committed.

Stop the hub and other processes using that database before making a consistent
backup and checking its schema against the installed version. Preserve the
original error in private operator logs. Use a supported migration or restore
a compatible backup before restarting. This cleanup does not repair or discard
event rows, and other live readers may legitimately keep WAL files present.
Never delete WAL/SHM files or replace only the main database file while a
connection is open. A dashboard may run independently of the refused hub;
check service logs and connectivity rather than interpreting a failed startup
as a healthy empty fleet.

## The hub reports degraded health and refuses mutations

Startup found one or more malformed rows in the durable SQLite event log. The hub
recovers the valid prefix/suffix so health and read-only queries remain available,
but the reconstructed state may omit an affected claim, release, or other mutation.
It therefore refuses **all** state-changing frames instead of pretending the partial
projection is authoritative. This includes claims and messages forwarded by peer
hubs. Once the peer is authorised, it receives a refusal instead of a grant or
delivery: `durable journal recovery is required` for a claim, and reason code
`journal_recovery_required` for a message. `/health` reports `status: degraded` and the
`journal_corrupt_rows` count; `/metrics` exposes `synapse_journal_corrupt_rows`.

Do not edit or delete the row ad hoc. First stop the hub and establish the lowest
sequence every ingest consumer has already settled. Then run the offline recovery:

```bash
synapse compact ~/synapse/hub.db \
  --floor-seq <settled-seq> \
  --drop-corrupt \
  --archive-report ./corrupt-recovery.html
```

The archive records only the row sequence, safe original kind, validation reasons,
and a domain-separated SHA-256 digest; it never copies the malformed raw payload.
It is persisted as a planned operation before deletion, so an archive-write
failure leaves the database unchanged. Rows above the floor remain untouched.
Restart the hub and verify health is `ok`
and `journal_corrupt_rows` is `0` before allowing agents to mutate state again.
Use `--all` instead of `--floor-seq` only when no read-side consumer can still need
any event in the log.

## The activity page names no row

One chat, task or handoff row the journal cannot read refuses the activity
page for every identity whose cursor is still before that row. The scan is
shared. It is not that identity's private inbox.

The history snapshot answers with `activity_page.error` set to
`activity page unavailable`, `available` false, `cursor` 0 and `items` empty.
The scan raises `activity journal row is not available` and does not put that
text, or the sequence, in the answer. There is no command-line activity query.
The hub does not log this refusal.

An MCP read fails with
`durable activity page unavailable; observer cursor unchanged` and does not
move the observer cursor.

The hub refuses rather than skips. A skip would move the shared cursor past a
row it could not prove, and later pages would look complete.

The sequence is on the startup record for that row:

- An undecodable payload is logged, with `N` and `SEQ` filled in, as:

  ```text
  Recovered around N corrupt event row(s); first affected seq=SEQ. Replayed state may omit affected mutations, health is degraded, and the hub refuses all mutations. After every consumer has settled the affected prefix, archive and remove it explicitly with `synapse compact <db> --floor-seq <settled-seq> --drop-corrupt --archive-report <path>`.
  ```

  `/health` reports `status: degraded` and `journal_corrupt_rows`. `/metrics`
  exposes `synapse_journal_corrupt_rows`. Repair is the compact run in
  [The hub reports degraded health and refuses mutations](#the-hub-reports-degraded-health-and-refuses-mutations).
  `synapse compact --drop-corrupt` removes rows the journal marks corrupt. It
  does not remove a row that still decodes.
- A row that fails authentication is printed on standard error as
  `synapse hub: WARNING N event row(s) failed row authentication and are quarantined (seq SEQ); the hub serves read-only until an operator removes them or restores the log from a trusted copy`.
  The sequences are in that line. When more than ten rows fail, the line adds
  a space followed by `and N more`. `synapse compact --drop-corrupt` does not select these rows.
  No command deletes them by sequence. Restore the log from a trusted copy,
  which is the recovery that line names.

## A malformed assignment origin stops the hub

A task row can carry `_assignment_origin`. The hub is the only writer. On
start, replay reads it. A present value that is not exactly version 1 with an
owner, an integer anchor and a boolean legacy marker raises
`invalid assignment origin`. Fields that are present but whose owner or anchor
does not match the task raise `assignment origin does not match its task`.
Either exception stops `synapse hub` before it serves. The process exits 2
and prints one of these lines on standard error:

```text
synapse hub: could not initialise hub: invalid assignment origin
synapse hub: could not initialise hub: assignment origin does not match its task
```

Neither line names a sequence. There is no further log line and no MCP answer,
because the hub is not up.

Replay does not quarantine the row. An undecodable payload becomes a corrupt
marker and start continues, degraded, as the previous section describes. This
row still decodes as a task. Continuing would rebuild pending work and owned
work without the assignment the journal recorded, so the hub stops.

Nothing shipped names the row. `synapse compact --drop-corrupt` removes only
rows that decode as corrupt markers, so it leaves this task row in place.
`synapse export create` copies the journal out and does not point at the field
or rewrite it. No command moves a cursor past the row. Restore the database
from a trusted copy taken before the bad row, then start again. Do not rewrite
the row by hand: no tool checks that edit.

## Still stuck?

- `synapse <command> --help` documents every flag.
- The [CLI reference](cli.md) and the [coordination model](coordination-model.md) cover the
  full surface and the concepts behind it.
- Report a reproducible problem on the [issue tracker](https://github.com/anulum/synapse-channel/issues);
  see [`SUPPORT.md`](https://github.com/anulum/synapse-channel/blob/main/SUPPORT.md).

A Git claim timeout is an **unknown outcome** (exit `3`), not proof of denial. Use `--confirm-only` with the original identity and scope to verify an exact live lease without replaying a mutation. [Claim recovery](git-claims.md#claim-outcomes-and-recovery).

## A remote wake arrives but the inbox stays empty

Compare the inbox's `source` with the connected hub endpoint. Default CLI
and MCP reads use a local file, so a working remote hub or SSH forward does
not prove that file is current. Use `syn inbox --source hub` with `--uri`,
or start the MCP adapter with `SYN_INBOX_SOURCE=hub`. Both hub and reader
must support the [durable inbox query](protocol.md#durable-inbox-query).
A first hub read with no stored cursor shows the newest page. Older mail
is `syn inbox --source hub --since 0`, which pages forward on the known hub.

Unavailable means the connection, protocol, journal or cursor storage needs
repair; it is not an empty inbox. If the exact identity is already connected,
use that connection's MCP inbox. Repeat successful pages while `has_more`
is true. Feed and hub cursors remain separate. Changed hubs and corrupt
cursors refuse reads rather than hiding the problem behind a stale feed.

### Manual release refused before sending

A fresh manual `release` first sends a private, correlated read of its prepared
operation key and request digest. Only an exact confirmation projection admits
sending the mutation. Missing, malformed or legacy responses return exit `1`
with `no release sent`; the claim remains held. A matching already-committed
receipt returns success without another release. After a mutation is sent,
missing confirmation still returns exit `3` and never authorizes replay.

Published hubs 0.48.0 and 0.99.27 lack this read extension and cannot admit a
fresh manual release from this client. Upgrade the hub and client together;
there is no automatic fallback to an unbound grant. Existing `lock` cleanup,
non-blocking `git-release` hooks, MCP receipt matching and low-level Python/JS
`release` methods retain their separate contracts. SDK `release` sends a
frame; it does not promise the manual CLI's admission or exact confirmation.
Use the SDK's `request_release_confirmation` / `requestReleaseConfirmation`
query and validate the private correlation and exact intent when implementing
that workflow. A dashboard action wrapping this CLI must preserve the exit `1`
pre-send refusal and exit `3` uncertain outcome instead of displaying success.
