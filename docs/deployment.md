<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Deployment

The hub is the only required shared long-running piece; workers and human clients
connect to it. Optional per-project presence, passive waiter, and exact-seat
active-waker user services keep local reachability and delivery alive. Run one
hub per coordinating group.

## Local automatic startup (systemd user service)

The local-first default is a per-user service that starts the hub on login and
requests automatic restart, without root. Availability still depends on the
user service manager, session or linger configuration, resources and successful
hub startup; a restart policy does not guarantee uninterrupted communication.

```bash
pipx install synapse-channel
synapse init --project myproject --identity myproject/worker --start-user-services
systemctl --user status synapse-hub
```

The hub then listens on `ws://localhost:8876`, persists to `~/synapse/hub.db`, and
mirrors the channel to `~/synapse/feed.ndjson`. To survive a full logout (no
session open), enable lingering once: `loginctl enable-linger "$USER"`.

If you prefer to inspect before installing, run:

```bash
synapse init --project myproject --identity myproject/worker
```

It prints exact `systemctl --user` commands. `synapse git-init` accepts the same
`--install-user-services` and `--start-user-services` flags, so claim-aware git
setup can also write/start the hub, presence, and passive wake-listener units.

If `git-init` cannot write a unit after Git setup, it reports the error
and exits with code 2. Check `~/.config/systemd/user/` for a conflicting
path or missing write permission. Earlier units may already exist. Preserve
local files, correct the problem and repeat the command. The Git hooks
and guide remain in place.

Each service command has a 30-second deadline. On timeout, Synapse stops
sending subsequent setup commands. The user manager may still be carrying
out a request it received, so check the affected units before retrying.
The active provider bridge is intentionally separate and requires an explicit
`synapse waker install` for each exact seat.

### Sandboxing of the generated units

Every generated unit (hub, presence, passive wake listener, active waker) ships
a systemd sandbox
block: `ProtectSystem=strict` with `ProtectHome=read-only` makes the whole
filesystem read-only to the service except its declared `ReadWritePaths=` —
`~/synapse` (event store, relay feed, mailbox cursors, owner leases) and, for
connecting clients, `~/.local/share/synapse` (the trust-on-first-use machine
key). `PrivateTmp`, `NoNewPrivileges`, `UMask=0077`, namespace/realtime/SUID
restrictions, and a per-role `LimitNOFILE` (65536 hub, 4096 listeners) complete
the set. The block is the strongest one a *user* service manager can apply:
directives that need capability-bounding-set changes (`ProtectClock=`,
`ProtectKernelModules=`, `PrivateDevices=`, `CapabilityBoundingSet=`) fail at
spawn with `218/CAPABILITIES` under `systemd --user`, so they are deliberately
absent — one shared module (`synapse_channel/service_hardening.py`) owns the
set, and the checked-in `deploy/*.service` templates are test-pinned to it.
The install paths create the writable directories up front because
`ReadWritePaths=` refuses to mount a path that does not exist. Measured with
`systemd-analyze security --user` on a live workstation, the block moves a
service from 9.8 (UNSAFE) to 7.4 (MEDIUM); the residual score reflects the
user-manager capability ceiling, not missing configuration.

### Memory and processors of the hub unit

The hub unit takes its limits from the host that runs it. `MemoryMax=50%` is
half of the installed memory: a hub that grows without end is stopped before
the host runs out. There is no processor quota, because the kernel already
shares the processors with other work, and a quota would only slow the replay
at the start. The replay reads the event store row by row and holds what the hub
keeps, so its memory does not follow the size of the store: a hub started on a
store of 1.3 GB with a peak of 80 MB. Up to 0.99.81 the measured peaks were
1.9 GB for a store of 850 MB and 2.2 GB for 1.4 GB. On a small host, set a limit
of your own:

```bash
systemctl --user edit synapse-hub.service   # [Service] MemoryMax=75%
systemctl --user show synapse-hub.service -p MemoryPeak -p MemoryMax
```

## Permanent waiter (`synapse arm install`)

Install only the exact-identity waiter when the hub already exists or lives on
another machine:

```bash
# Inspect/write first; this does not install or start a hub.
synapse arm install --identity myproject/worker

# Write, reload systemd, and enable the escaped identity instance now.
synapse arm install --identity myproject/worker --start
systemctl --user status "$(systemd-escape --template=synapse-arm@.service -- 'myproject/worker')"
```

The generated user template runs `synapse arm --mailbox`, has
`Restart=always` within a [start budget](#start-budgets-when-a-unit-stops-trying),
and is enabled under `default.target`. It therefore survives
terminal closure and recovers directed messages that landed during reconnect
gaps. Enable lingering once with `loginctl enable-linger "$USER"` if it must
remain up after every login session closes. To remove it, disable the same
escaped instance with `systemctl --user disable --now ...`; the shared template
can remain for other identities.

Receiver roles have distinct names and may coexist for one identity. The
permanent mailbox arm keeps `<identity>-rx`; `agent-tmux wait` registers
`<identity>-pane-rx`. Both wait for the bare identity, but one owns durable gap
replay and the other owns active pane injection, so neither takes over the
other's socket. A plain non-mailbox arm still yields when an active provider is
detected because it adds no durable function. Existing installed services pick
up this arbitration only after an explicitly authorised package update and
service restart; installation does not restart unrelated live units.

Keep each waiter PID file to one positive decimal PID (1 to 2147483647,
at most ten ASCII digits, optionally followed by LF or CRLF). A damaged
record does not establish that a provider is running. If `worker-session`
cannot read an existing record, check the runtime directory and file
permissions. Startup reports the I/O error to avoid launching a duplicate.

For a remote or secured hub, bake the URI and a protected token-file path into
the unit:

```bash
chmod 600 ~/.config/synapse/token
synapse arm install --identity myproject/worker \
  --uri wss://hub.example:8876 \
  --token-file ~/.config/synapse/token \
  --start
```

The installer stores an absolute token-file path in the unit, never the secret.
It refuses a raw `--token` or ambient
`SYNAPSE_TOKEN` because embedding either in a persistent unit would expose the
credential. `--start` returns nonzero if `systemd-escape`, `daemon-reload`, or
`enable --now` fails; a write-only install prints the exact follow-up commands.

This service is a permanent, model-token-free passive receiver: it keeps the exact
identity's mailbox reachable and writes wakes to the user journal, but does not
paste untrusted message bodies into a model terminal or spend provider tokens.
Use `agent-tmux`/`codex-tmux` when a running terminal provider also needs a fixed
safe prompt. The bridge submits only after two provider-specific idle-composer
probes; modal, busy, unknown, or ambiguous panes receive no key and retain a
durable local pending wake for a later safe retry. After Enter, it also requires
observable prompt consumption. If asynchronous provider startup ignores the key,
the same staged prompt remains pending and only Enter is retried once the pane is
safe; the routing text is never pasted a second time.

Native Windows Task Scheduler installation is not implemented or claimed.
`synapse arm install` exits `2` outside Linux; on Windows, use WSL with systemd
enabled and install the unit inside that distribution. This is the supported
permanent-waiter path until a real native Windows service is validated.

## Unattended active waker (`synapse waker`)

The permanent waiter above preserves durable reachability but deliberately does
not invoke a model provider. To deliver a routing hint into an already bound
terminal provider without relying on the agent to re-arm a one-shot waiter,
install one exact-seat active waker:

```bash
synapse waker install \
  --identity myproject/codex-main \
  --session myproject-codex \
  --cwd "$PWD" \
  --agent-command "codex" \
  --start
synapse waker status --identity myproject/codex-main
```

The owner-only JSON configuration records the exact identity, tmux session,
working directory, provider command, hub URI, optional token-file path, desired
state, and a monotonically increasing generation. It never stores a token
value. For a secured or remote hub, add `--uri wss://… --token-file
~/.config/synapse/token`; the nested wait process receives the file path.

The waker is not the provider execution boundary: it neither runs model work
nor writes the configured workspace. Its systemd unit receives network access,
the shared tmux socket namespace, read access to the configured token file, and
write access only to Synapse state. The already-running provider process must
separately have a non-interactive permission profile sufficient for its own
workspace and continuity operations. Synapse never auto-approves a provider
prompt or silently widens its sandbox; validate that provider profile before
enabling unattended delivery. A modal permission request is reported as a
blocked provider rather than approved by the waker.

`synapse-waker@.service` uses `Restart=always` within a
[start budget](#start-budgets-when-a-unit-stops-trying), `Type=notify`, and
`WatchdogSec=600`. Heartbeats come from the advancing delivery loop, so a stuck
loop is restarted rather than merely masked by a detached heartbeat thread. One
wake on a busy machine can take several minutes, and the waker reports once per
wake. It asks systemd for the ten minutes when it starts, so a unit installed by
an earlier version with `WatchdogSec=90` gets them as well.
The bridge retries temporary hub failure with bounded jitter and retains a
pending wake while the provider is busy or modal. It uses the existing
`<identity>-pane-rx` receiver and exact tmux binding checks.

The service owns only the bridge, not the provider terminal. A missing,
inactive, or mismatched provider makes status unhealthy and fails closed; the
waker never kills or silently replaces an owner terminal. Stop a malfunctioning
bridge safely with:

```bash
generation=$(synapse waker status --identity myproject/codex-main | sed -n 's/^generation: //p')
synapse waker stop \
  --identity myproject/codex-main \
  --reason "provider bridge malfunction" \
  --expect-generation "$generation"
```

`stop` persists `inhibited` before stopping the exact escaped unit.
The identity lock remains held until service commands finish, including during
installation and resume. Concurrent controls fail without changing the stored
generation; inspect status and retry once the active operation completes.
Service failures preserve desired state, so inspect systemd state separately.
Direct operator `systemctl` calls do not participate in this CLI lock.
Each service command has a configurable 30-second wait limit. A timeout or
controller crash leaves durable uncertainty; a delayed service start cannot
silently wake the provider once that controller is gone. The running bridge
checks this state at its existing control heartbeat, not continuously.

After an uncertain operation, verify the old command processes and the exact
unit's systemd jobs have settled. `stop` and offline `install` do not clear the
recovery gate. Read the new generation and use `resume --expect-generation ...
--acknowledge-uncertain` only after that verification. Acknowledgement is explicit
operator authority, not a service-manager cancellation guarantee. Status keeps
desired, control-outcome, systemd and provider observations separate.
`RestartPreventExitStatus=78` also prevents a manual or Fleet start from
overriding that intent. Recovery is explicit and generation-guarded:

```bash
synapse waker resume \
  --identity myproject/codex-main \
  --expect-generation "$((generation + 1))"
```

The passive `synapse arm install` receiver may remain enabled alongside the
active waker: mailbox recovery and pane injection have distinct receiver names
and responsibilities. Native Windows service installation is not claimed; use
WSL with systemd.

## Provider-independent presence

An agent's wake loop (a backgrounded `synapse wait`) gives prompt wakes, but it
dies with the agent — so when a turn-based assistant is down or its API is rate
limited, the project drops off the roster. Decouple *reachability* from the agent
with a presence holder: a per-project systemd template that holds the hub
connection and is restarted by systemd if it dies, within a
[start budget](#start-budgets-when-a-unit-stops-trying).

`synapse init --start-user-services` installs this as `synapse-presence@...`.
The checked-in `deploy/synapse-presence@.service` remains a copyable template for
operators who manage units by hand.

It registers as `myproject-presence` and holds a process and socket without a model
turn. It keeps the project visible in `synapse who` while the agent is offline.
The holder runs `synapse listen`, which declares the wake capability `passive`: it
prints what it receives and never acts on it. `synapse who` therefore lists it
under "Presence holders", `synapse doctor` does not ask it for a waiter, and the
dashboard counts it (`presence_holders`) without making it an agent or a seat. A
unit installed by an older package takes this once
`synapse init --start-user-services` has written it again and it has been restarted;
until then it reads as an agent, as before.
Recovery depends on admitted records in a configured durable journal/feed and
its retention; presence alone does not preserve or deliver messages. A returning
operator can inspect retained project records with `synapse relay --project myproject`.
These layers are complementary: the presence holder is project-level visibility; the
exact-identity `synapse arm install` service is a durable passive receiver; and
the tmux bridge supplies active terminal promptness when a provider is running.

> **Presence is not a wake.** The presence holder keeps the project in the roster and
> project address visible, but it does **not** make a feed durable or wake the agent. Use the mailbox-enabled
> `synapse arm` `<identity>-rx` listener for durable gap recovery and
> `synapse codex-tmux`'s distinct `<identity>-pane-rx` bridge when an existing
> Codex terminal must receive a fixed wake prompt. The presence daemon is a
> safety net for reachability and durability, not a substitute for either wake
> path.

## Provider-neutral worker session

Use `worker-session` when launching a coding agent from a terminal:

```bash
synapse worker-session --identity myproject/worker -- codex --sandbox danger-full-access
```

The launcher exports `SYN_PROJECT` and `SYN_IDENTITY` before the provider starts.
For interactive terminal providers (`codex`, `claude`, `kimi`, `grok`) launched
from an interactive terminal, it starts or attaches a persistent tmux session,
starts a directed waiter for that identity, and attaches the current terminal to
the tmux session. Non-terminal commands keep the temporary `syn arm` sidecar
path. The listener is only a local socket holder; it does not spend model tokens
while waiting.

## Codex tmux wake transport

Use `codex-tmux` only when you need to inspect or control the tmux wake path
manually:

```bash
synapse codex-tmux start --identity myproject/codex-main --session myproject-codex --cwd "$PWD"
synapse codex-tmux wait --identity myproject/codex-main --session myproject-codex --cwd "$PWD"
```

The wait loop blocks on `synapse wait` and then injects one fixed prompt into the
tmux pane. It never pastes the Synapse message body into the terminal; the
provider reads its inbox after the prompt. DIRECTOR-style routing can sit above
this later, but the local tmux transport remains the only component that writes
to the terminal.

One tmux session is bound to exactly one Synapse seat. The launcher records
`SYN_PROJECT` and `SYN_IDENTITY` in the tmux session environment; `start`,
`status`, and `wake` read that live environment and refuse a missing or
mismatched binding before accepting the pane or sending keys. Use a unique
session name per exact identity. Do not point Core and Fleet services at the
same session.

Pane-bridge presence is continuously bounded rather than assumed forever.
`--pane-probe-interval` defaults to five seconds: one long `synapse wait` stays
connected while the bridge re-proves the session, exact binding, and active
agent pane every interval. A missing pane stops the wait at once and makes the
bridge exit without sending keys or starting/stopping an owner application. The
bridge starts one Python process per long wait instead of one per interval, so
a fleet of bridges no longer restarts a process and a hub connection every few
seconds each. This holds while a wake is queued for a pane that is not yet
safe, too: the retries run inside the one long wait. The wait exits with the bridge, and the supervisor heartbeat still
runs every interval.

### Provider/session compatibility without terminal downtime

The installed provider executable and an already running terminal process are
separate version surfaces. Replacing a Codex or Claude executable does not
rewrite the process already resident in a tmux or Kitty session. Synapse never
stops or relaunches that provider merely to make the versions equal: an active
turn, composer, transcript, and terminal remain owner state.

For new Synapse-managed Codex tmux sessions, the launcher adds
`--config check_for_update_on_startup=false`. This is the official Codex setting
for centrally managed updates and prevents the interactive update chooser from
occupying the composer. An explicit `check_for_update_on_startup` value already
present in `--agent-command` wins and is not duplicated. Other providers retain
their supplied command unchanged.

Compatibility means that the bound session has a supported provider pane
profile and can preserve or consume a wake safely; it does not claim that every
already running provider process is the newest installed build. Inspect the two
states explicitly:

```bash
synapse agent-tmux status \
  --identity myproject/codex-main \
  --session myproject-codex \
  --agent-command /absolute/path/to/codex
```

The status reports the identity binding, active process, pane readiness
(`idle`, `blocked`, `update-required`, `readback-required`,
`readback-unavailable`, or `unknown`), pending wake state, and
provider compatibility. `update-required` is degraded: the bridge does not
press a numbered update choice, update the executable, or restart the terminal.
A pending bridge remains registered on Synapse while it retries the safe pane,
so later exact wakes coalesce instead of becoming passive-mailbox-only traffic.
Once the pane consumes the pending prompt, the bridge restarts its retry
schedule. Connection failures on either side of that delivery count as
separate outages.

When an existing session predates the managed Codex setting, preserve it. Apply
the setting to the canonical user or managed configuration for future starts,
record the exact running and installed versions, and schedule a controlled
session handover only with owner authority. Updating the package, restarting a
bridge sidecar, and restarting a provider terminal are three separate actions;
none authorizes the next.

New pinned OpenCode 1.18.32 `--mini` sessions can use
`--opencode-editor-readback` on `agent-tmux` or `waker install`. Startup qualifies
an empty input and the actual editor shortcut before publishing the session;
existing clients are preserved. A qualified status reports `readback-required`
until the bridge checks exact input for a wake. Process IDs for the pane,
editor and callback must be in the range 2 to 2,147,483,647. Missing or stale process proof
reports `readback-unavailable` and cannot authorize input. This mode replaces
external-editor editing in the new client with a draft-preserving callback.
The private profile filesystem must support nonblocking file locks and atomic
replacement within one directory for both requests and responses.
See the [OpenCode terminal profile](opencode.md#wake-a-managed-mini-terminal)
before enabling it. These CLI states do not imply a dashboard configuration
control or prove a model completed the requested work.

## Fresh terminal auto-connect

Install the shell hook once when you want every new terminal to join the local
coordination layer automatically:

```bash
synapse install-shell-hook --shell auto
```

For Bash, Fish, and Zsh, the installed block loads the current package hook from
`synapse shell-hook` on shell startup. Each prompt exports `SYN_PROJECT` and
`SYN_IDENTITY` and keeps a background `synapse arm` listener alive for that
terminal. The listener is only a socket holder; it does not call a model or spend
provider tokens while waiting.

Before long-running fleet sessions, run `synapse doctor`. The doctor check
includes root-filesystem pressure by default; pass `--disk-path <workspace>` when
the workspace, build tree, or package cache lives on a different mount.

After upgrading a local fleet, run:

```bash
synapse doctor --project myproject --id worker --redeploy-checklist
```

The checklist prints package, service, roster, durable-state, and git-hook checks
for the installed executable, hub service, presence daemon, wake listener, SQLite
event log, and claim-aware hooks. It does not restart services by itself, and
restart commands are withheld by default. Inspect the reported exact hub PID,
active claims, and waiters before seeking disruption authority.

Only with fresh owner authority for that exact running hub may you render the
disruptive step:

```bash
synapse doctor --project myproject --id worker --redeploy-checklist \
  --redeploy-authorize-restart-pid CURRENT_MAIN_PID
```

Replace `CURRENT_MAIN_PID` with the explicitly reviewed positive PID; do not use
a stale value or command substitution. The generated command rechecks that PID
inside a fail-fast
`${XDG_RUNTIME_DIR}/synapse-channel-redeploy.lock` host-local custody lock and
restarts the hub, presence, and wake-listener units as one operator-held action.
That lock remains held while the hub itself is unavailable. Doctor only prints
the command. Use `--db-path` if your hub service stores the event log somewhere
other than `~/synapse/hub.db`.

### Verifying a local upgrade

When the operator chooses to adopt a release, retain the exact public artifact
and record the following bounded verification sequence under the approved
maintenance procedure:

1. Install the exact tagged public artifact and verify its version and digest.
2. Inspect the current hub PID and live claims/waiters.
3. Keep the way back: an offline copy of the event log, its `-wal`/`-shm`
   siblings and its keys, taken while the hub is stopped (see
   [Store format and the way back](#store-format-and-the-way-back)).
4. Render the disruptive checklist for that explicitly reviewed PID and run its
   single host-locked hub/presence/waiter restart transaction.
5. Verify the installed version, active service, fresh PID, zero unexpected
   restart loop, roster/waiter reconnect, durable replay, and hook wiring.

The JSON readers for deployment health reports, generation slots, service
start records and filesystem startup witness receipts refuse nesting beyond
512 object or array levels.

These steps describe verification of an operator-selected local upgrade.
They do not grant authority to restart services or interrupt active applications;
use the deployment operator's approved maintenance procedure.

For multi-seat fleets on one machine, start the hub with
[`--team-secure`](team-secure.md) (token + identity trust + role grants + private
directed messages). For an exposed or multi-host bind, add
[`--paranoid`](paranoid-mode.md) (token, durable log, per-message auth, ACL,
native WSS) or use both together. For a multi-seat hub that is also
network-exposed, [`--secure`](secure-mode.md) composes both profiles and adds
bounded per-agent, per-host, and per-host-connection flood limits in one switch.
Without `--secure`, the hub still auto-fills disabled flood limits when the
startup posture is exposed (off-loopback bind, connect token, multi-seat intent,
or bridge exposed) — see [Auto flood-enable](secure-mode.md#auto-flood-enable-without-secure).
Pass **`--expect-multi-seat`** when multi-seat is intended without the trust
profile flags, and **`--bridge-exposed`** when `synapse a2a-serve` or
`synapse mcp` runs against the hub (default off; not auto-detected). Use the
[A2A deployment threat model](a2a-deployment-threat-model.md) for exposed
`synapse a2a-serve` deployments.
The [at-rest encryption profile](at-rest-encryption.md) describes shipped
SQLCipher and envelope options, key custody, rotation and backup recovery.
Their use requires explicit operator configuration and platform qualification;
none is enabled merely by the shell hook or the network profile flags.

The hook does not infer the project from the current git checkout by default.
Unassigned terminals join `SYNAPSE_DEFAULT_PROJECT`, or the neutral `user` lane
when unset. Bind a terminal or provider session to a project explicitly with
`SYN_PROJECT`/`SYN_IDENTITY`, or opt a repository into auto-binding with:

```bash
mkdir -p .synapse
printf '%s\n' myproject > .synapse/project
```

Set `SYNAPSE_AUTO_PROJECT_FROM_CWD=1` only when you intentionally want legacy
CWD-derived project names.

The hook also wraps common provider commands through `synapse worker-session`:
`codex`, `claude`, `kimi`, `grok`, `gemini`, `agy`, `agent`, `ask`, and `ollama`. That
keeps cloud providers and local LLM entry points on the same identity path from
process start. In an interactive terminal, Codex, Claude, Kimi, Grok and
Antigravity (`agy`) use the persistent tmux wake bridge automatically. Disable tmux autostart for terminal
providers with `SYNAPSE_PROVIDER_TMUX=0`, or disable the hook for one terminal
with:

```bash
export SYNAPSE_AUTO_CONNECT=0   # Bash/Zsh
set -gx SYNAPSE_AUTO_CONNECT 0  # Fish
```

## Container

The standalone image defaults to the unprivileged UID 10001 and the
primary group of its `synapse` account. Compose selects the owner UID and
GID of the mounted files.

The canonical Compose profile is production-oriented and fails before startup
unless you provide owner-controlled paths for its token, SQLCipher key, TLS
certificate/key, identity trust bundle, health-probe key, and data directory.
The hub binds identity, so the container healthcheck signs its `HEALTH`
registration with an enrolled key, and every seat that connects needs its own
key in the same bundle. The hub runs as the numeric owner of those files,
preserving the normal owner-only secret checks:

```bash
install -d -m 700 runtime/compose-production/data
openssl rand -hex 32 > runtime/compose-production/token
synapse encrypt-key generate runtime/compose-production/db.key
# Copy a trusted certificate chain and private key into tls.crt and tls.key.
synapse identity keygen --sender HEALTH --key-id compose-health \
  --private-out runtime/compose-production/health.pem \
  --trust runtime/compose-production/identity-trust.json
# Enrol every seat in the same bundle; on each client machine run
# `synapse identity machine-key --sender PROJECT/agent ...` and add the printed entry.
chmod 600 runtime/compose-production/{token,db.key,tls.crt,tls.key,health.pem}

export SYNAPSE_UID="$(id -u)" SYNAPSE_GID="$(id -g)"
export SYNAPSE_DATA_DIR="$PWD/runtime/compose-production/data"
export SYNAPSE_TOKEN_FILE="$PWD/runtime/compose-production/token"
export SYNAPSE_DB_KEY_FILE="$PWD/runtime/compose-production/db.key"
export SYNAPSE_TLS_CERT_FILE="$PWD/runtime/compose-production/tls.crt"
export SYNAPSE_TLS_KEY_FILE="$PWD/runtime/compose-production/tls.key"
export SYNAPSE_IDENTITY_TRUST_FILE="$PWD/runtime/compose-production/identity-trust.json"
export SYNAPSE_HEALTH_KEY_FILE="$PWD/runtime/compose-production/health.pem"

docker compose up -d --build
docker compose logs -f hub
```

`docker-compose.yml` contains no insecure override. It publishes on host
loopback, requires token-file authentication, native WSS and identity-bound
registrations, and encrypts the durable database with the mounted SQLCipher key.
On first start the hub also creates its row-authentication key,
`/data/hub.db.rowmac.key`, beside the database. Back it up with the database: a
log whose rows carry MACs refuses to start without it. The image includes the exact
hash-locked SQLCipher runtime needed by this profile, and the `cryptography`
runtime (the `encryption` extra) that verifies Ed25519 identity-bound
registrations, so `--require-identity-binding` and `--team-secure` work inside
the container. The compose smoke signs a registration inside the running image and
checks that a foreign sender is refused.

For a disposable single-host experiment only, use the separately named downgrade:

```bash
docker compose -f docker-compose.local-development.yml up -d --build
```

That file is marked `INSECURE LOCAL DEVELOPMENT ONLY`, remains host-loopback
published on a dedicated single-service network, and is never the implicit
Compose default. It accepts plaintext transport and storage and unbound
identities explicitly; do not reuse it for a shared, remote, or production hub.

After the verified GitHub Release is created, the release workflow dispatches the
`docker` workflow with its immutable `vX.Y.Z` tag. The image is published as that tag
and `latest` at `ghcr.io/anulum/synapse-channel`. The dispatch is also the bounded
recovery path if registry publication needs to be retried. Every change to the image
or compose file runs a compose smoke that waits for the container to report healthy,
and a grype scan of the built image: every vulnerability that has a fix is reported
to code scanning, and a critical one fails the build, so a stale base image or
package is replaced before it is published. The scan reads the image's OpenVEX
document, `.github/container-vex.openvex.json`: a finding assessed as `not_affected`
is set aside with its justification, and one assessed as `affected` stays reported
until the image takes the release that fixes it.

A vulnerability without a repair would stay silent in that scan. A second one therefore
reads everything, and a third the SQLite and OpenSSL that are compiled into the wheels
`sqlcipher3` and `cryptography`, which no scan of the packages sees.
`tools/check_image_findings.py` lists, in the summary of the run, each high or critical
finding that the document does not assess for that very package; a critical one fails
the job. The document's statements are kept true in two places:
`tests/test_container_vex.py` fails when `synapse_channel` or a runtime dependency
starts to use what a statement calls unused, and `tools/image_contents.py` looks into
every built image for a file, a mount or a locale that a statement calls absent, and for
a compiled library, other than those of `apt`, that needs one the statements call
unused. The versions inside the wheels are judged by their name alone, so a fault that
the vulnerability data list only for a Debian package is not found there.

The image build uses the same hash-locked build frontend/backend inputs as the
distribution workflow, disables isolated backend resolution, installs an exact
hashed base-runtime closure, and installs the locally built wheel with `--no-deps`
and `--no-index`. Debian fixes published after the base image was built are
installed from dated snapshots of Debian's archive and security feed on
`snapshot.debian.org`, so every build of one commit gets the same package
versions; moving the snapshot dates is how the image takes newer fixes. No program in
the image can raise its rights: the build takes the set-user-ID and set-group-ID bits
from every file that Debian ships with them, `mount`, `su` and `passwd` among them.

The release job then generates an SPDX 2.3 SBOM from the published
digest and records two GitHub attestations against that digest: build provenance and
the SBOM binding. It then signs the digest with cosign (keyless, so the certificate
names this workflow and the ref it ran on), verifies that signature against the same
identity, and requires the signature and both attestations among the image's OCI
referrers. GHCR has no referrers API, so they live under the fallback tag
`sha256-<hex>`; `tools/check_image_referrers.py` reads the API first and the tag on a
404, as the OCI distribution specification says. On every change to the workflow or
the tool, the `image-signing` job runs the same signing, verification and check against
real `registry:2` and `registry:3` services, which like GHCR answer the referrers API
with 404 and keep referrers under the fallback tag, with an
ephemeral key and nothing published. Seven release assets preserve the portable evidence:

- `synapse-channel-vX.Y.Z-container-release-manifest.json` binds source tag and
  commit, immutable image reference, SBOM digest, and both attestation bundles;
- `synapse-channel-vX.Y.Z-image.spdx.json` is the image SBOM;
- `synapse-channel-vX.Y.Z-image-{provenance,sbom}.sigstore.json` are the portable
  attestation bundles;
- `synapse-channel-vX.Y.Z-image-referrers.json` lists the image's referrers as the
  release job found them: each one's digest, type and, for an attestation, predicate;
- `synapse-channel-vX.Y.Z-image-vex.openvex.json` is the image's OpenVEX document, the
  assessment the release's scan used;
- `synapse-channel-vX.Y.Z-container-SHA256SUMS` covers the six files above.

Runs for one release tag never overlap. A second start for a tag first looks at the
release: when it holds all seven files, and the tag in the registry still names the digest
of the release's manifest, the run publishes and signs nothing. Only the trial start of the
compose file still runs, with an image that it builds from the tag and does not push. A
release that holds only some of the files ends the run with an error, before anything is
pushed.

The release workflow publishes the image by dispatching `docker.yml` on `main`, so the
attestations and the signature name `refs/heads/main` as the ref they were made on; a
release published by hand runs the job on its tag and names `refs/tags/vX.Y.Z` instead.
The tag itself is bound by the release manifest, which records the tag, its commit and
the digest.

Verify the release evidence before pulling by mutable tag:

```bash
tag=vX.Y.Z
gh release download "$tag" -R anulum/synapse-channel \
  --pattern "synapse-channel-${tag}-container-*" \
  --pattern "synapse-channel-${tag}-image-*"
sha256sum --check "synapse-channel-${tag}-container-SHA256SUMS"
manifest="synapse-channel-${tag}-container-release-manifest.json"
image="$(jq -r '.image.reference' "$manifest")"
sbom="$(jq -r '.sbom.name' "$manifest")"
test "sha256:$(sha256sum "$sbom" | cut -d' ' -f1)" = \
  "$(jq -r '.sbom.digest' "$manifest")"
test "$(jq -r '.image.tag' "$manifest")" = "$tag"
ref=refs/heads/main   # refs/tags/${tag} for a release published by hand
gh attestation verify "oci://${image}" \
  --repo anulum/synapse-channel \
  --signer-workflow anulum/synapse-channel/.github/workflows/docker.yml \
  --source-ref "$ref" \
  --deny-self-hosted-runners
cosign verify "$image" \
  --certificate-identity "https://github.com/anulum/synapse-channel/.github/workflows/docker.yml@${ref}" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
docker pull "$image"
```

The workflow never overwrites an existing release asset: a retry accepts a
byte-identical asset and fails if the same name already carries different bytes.

## Exposure and security

The hub binds loopback and runs unauthenticated by default — correct for one
operator on one machine. Before exposing it beyond `localhost`:

- The recommended team shape is a token **and** TLS together: `synapse hub
  --host 0.0.0.0 --token "$SYNAPSE_TOKEN" --tls-certfile ./hub.crt
  --tls-keyfile ./hub.key` serves native `wss://` (the certificate and key must
  be PEM files readable by the hub process), or terminate TLS at a reverse
  proxy and keep the hub bound to a private interface behind it. Native TLS
  protects the transport; it does not replace `--token` or per-host limits.
- A token alone is not enough off loopback: `synapse hub --host 0.0.0.0 --token
  "$SYNAPSE_TOKEN"` is **refused**, because the shared token and every
  coordination frame would ride plaintext `ws://` readable on the network path.
  The hub also **refuses to start** off-loopback without any token. Either add
  native TLS (above) or a `wss://` proxy, or pass `--insecure-off-loopback` to
  accept the risk and bind anyway on a trusted LAN. Treat token-without-TLS as an
  explicit opt-in fallback, not the team default.
- Per-host connection churn is capped by default (`--max-connections-per-host`,
  default **32**; pass `0` to disable). This counts simultaneous sockets,
  including sockets still in their first-frame window, and complements
  `--host-rate`, which limits frame rate rather than connection count. Idle
  sockets that never register a name are also reaped after `--auth-timeout` on
  both open and secured hubs.
- In compose, changing the port mapping to `8876:8876` does not require a new
  insecure flag: keep the canonical token-file, encrypted store, and TLS
  mounts, then ensure the certificate covers the advertised external host.
- The token is a proportionate gate (constant-time check), not a cryptographic
  identity system; put real network controls in front of a multi-host hub.

For reverse-proxy deployments, terminate TLS at the proxy and keep the hub bound
to loopback or a private interface behind it. In both native and proxy-terminated
deployments, clients use `wss://host:port` and still pass the shared token for a
secured hub.

For **federation** traffic, treat the proxy as part of the trust boundary. A
plain TLS-terminating reverse proxy presents the proxy certificate to the remote
peer, not the hub certificate; socket-level client certificates also stop at the
proxy unless the proxy runs a separate verified forwarding policy. That is fine
for ordinary token-gated clients, but it is not the same as direct mTLS or a
certificate-pinned hub-to-hub path. Federated peers that rely on certificate
pins or hub-side client certificates should use one of these paths:

- Direct native WSS/mTLS to the hub process.
- TCP/TLS passthrough, so the hub still owns the TLS handshake and sees client
  certificates.
- A private tailnet path, paired with the normal token and pinned-certificate
  ceremony when `wss://` is used.

Declare the intended mode in diagnostics before relying on the path:

```bash
synapse doctor --federation-peer atelier=wss://atelier.example:8876 \
  --federation-path atelier=tls-passthrough \
  --federation-token "$SYNAPSE_TOKEN"
```

`--federation-path atelier=tls-terminating-proxy` intentionally fails for
certificate-pinned federation: it is a different trust boundary, not a direct
hub mTLS path.

A worked example with [Caddy](https://github.com/caddyserver/caddy) terminating TLS in
front of a loopback hub (`reverse_proxy` speaks WebSocket without extra
directives). The hub runs privately with its token:

```bash
synapse hub --port 8899 --token "$SYNAPSE_TOKEN" --db ~/synapse/hub.db
```

and this `Caddyfile` publishes it as `wss://` on 8443:

```text
{
	auto_https off
}

https://localhost:8443 {
	tls /certs/cert.pem /certs/key.pem
	reverse_proxy 127.0.0.1:8899
}
```

Clients then connect through the proxy:

```console
$ synapse who --uri wss://localhost:8443 --token "$SYNAPSE_TOKEN"
Online (1 agents · 0 waiters):
  USER
```

This exact configuration was validated end to end (Caddy 2 in a container
with host networking, a self-signed certificate with a `localhost` SAN, the
client trusting it via `SSL_CERT_FILE=cert.pem`). For a real deployment,
substitute your hostname for `localhost`, drop the `auto_https off` global
block and the `tls` line, and Caddy provisions publicly trusted certificates
itself; the client-side `SSL_CERT_FILE` override is then unnecessary because
the certificate chains to the system trust store. The proxy terminates TLS
only — the hub still requires its `--token`, and per-host limits keep
applying to the proxy's forwarded connections as one host, so set
`--max-connections-per-host` with that in mind.

Do not reuse this terminating Caddy shape as the certificate-pinned federation
path unless the intended peer pin is the proxy certificate and the deployment has
a separate policy for client identity at the proxy. For the hub certificate to
remain the pinned object, use direct native WSS/mTLS or TCP/TLS passthrough.

The example shows the transport only. An internet-exposed hub also needs
provisioned identity (see the posture table in `SECURITY.md`). Enrol each seat
(`synapse identity machine-key --sender NAME --trust FILE`) and start the hub
with `--expect-multi-seat --identity-trust FILE --require-identity-binding`. The
hub binds loopback here, so without `--expect-multi-seat` the start-up identity
check does not apply. Seat clients sign their registration inside the
WebSocket frame, so their proof passes through the proxy.

A peer hub's client certificate stops at the proxy. A peer hub can instead sign
its frames the same way:

- Start it with `--peer-identity-key FILE --peer-identity-key-id ID`.
- Enrol that key on this hub for the peer's `--hub-id`, for example with
  `synapse identity machine-key --sender PEER-HUB-ID --trust FILE`.

What a signature carries through the proxy:

- It proves the peer's id, so an identity-bound hub admits its registration.
- Admission alone serves nothing. The hub serves its log, and applies forwarded
  claims, messages, operator relays and dead-letter forwards, only to a
  `--multihub-serving-policy` grant for that sender.
- A plain grant is bound to the peer's live client certificate, which the proxy
  removes. Behind the proxy, give the grant an `identity_key_id` naming the key
  enrolled above; see *Serving policy* in `multi-hub-sync.md`.
- Without such a grant, a signed peer behind the proxy is admitted but receives
  empty log snapshots, and its forwards are refused. In that case use direct
  native WSS/mTLS or TCP/TLS passthrough.
- Core 0.99.33 said signed log pulls work behind the proxy. That was wrong: the
  pull was admitted but served nothing. Serving needs the identity grant added
  in 0.99.34.

## Persistence and backups

With `--db`, the hub uses a SQLite event log in WAL mode and rebuilds state from
admitted replay records on start-up. Retention, expiry, integrity validation and
quarantine determine which records remain available; persistence does not
promise that every chat body survives indefinitely.

For an offline backup, stop the hub and every other writer, then copy the database
with its `-wal`/`-shm` siblings or the whole data directory. For an online backup
of an ordinary unencrypted SQLite store, run
`synapse backup create --db hub.db --dest /private/backup`. It copies the
checkpoint store and then the log, and writes a manifest that
[`synapse backup verify`](cli.md#backup) checks. With other tools, such as the
SQLite CLI's `.backup` command, keep that order: copy `<db>.checkpoint.db` first
and the log second. In the other order the hub can anchor newer events in
between, and it then refuses the restored log as shorter than its checkpoint.
An encrypted store requires a SQLCipher-compatible backup procedure and the
original key configuration; the ordinary SQLite CLI is not a substitute.

Keep the original row-authentication key (by default `<db>.rowmac.key`) and any
configured encryption keys with the backup under owner-only permissions. A
fresh replacement row key cannot authenticate existing journal rows. Restore
also needs the configured external anti-rollback checkpoint store (by default
`<db>.checkpoint.db`) and any separately configured trust or identity material.
Capture these companions consistently with the database: copying its rows alone
does not preserve the recovery trust boundary. `synapse backup create` captures
the checkpoint store, not the keys. Restore to an isolated copy with
the matching keys, checkpoint and runtime configuration, verify integrity and
replay, and retain the backup before adopting it. The
[delivery recovery guide](delivery-journal-recovery.md) describes additional
receiving-hub ownership and rollback requirements.

The `--relay-log` feed is derived state and bounded by `--relay-max-lines`; it is
not a replacement for the journal and its keys.

The hub trims the feed into a new file beside it. A hub that is killed at that
moment leaves the unfinished file behind. With the first line it writes, a hub
removes such files from the folder of the feed: `.private-` with sixteen
hexadecimal digits and `.tmp`, and from releases up to 0.99.81 the name of the feed
with eight characters and `.tmp`. It takes only regular files that belong to the
owner of the feed and that nobody wrote to for a day, and names each one in its log.

### Store format and the way back

The event log records a store format in the SQLite header (`user_version`) and in
a one-row `store_format` table that names the release which last raised it. A
release writes its own format when it opens the log and reads every format up
to it. A later release raises the format only when it writes something an older
release would misread.

A release that finds a newer format refuses the log before it reads or creates
any table, and leaves every byte as it was. `synapse hub` then exits with status
78, and the generated and shipped hub units do not restart on that status
(`RestartPreventExitStatus=78`). Every other command that opens the log, and the
plaintext-to-SQLCipher conversion, refuses it the same way. The message names the
log, its format, the release that set it and the formats the running release
reads. Run a release that reads that format, or restore the copy of the log taken
before the upgrade. A log that a crashed hub left with a `-wal` beside it is checked
read-only, so the refusal does not fold that WAL into the log; it stays where the
writer left it.

The `store_format` record also carries a durable sequence watermark
(`receipt_backfill_through_seq`) for delivery-receipt projection, and the event
table carries two partial indexes: `events_delivery_receipt_kind_seq_idx`
covering legacy delivery-receipt events and `events_delivery_intent_kind_seq_idx`
covering version-three delivery events. Transactional receipt writes advance the
watermark atomically when no earlier unprojected receipt exists, and startup
backfill queries only receipt events strictly above the watermark through the
partial index. Once a store is up to date, a later `EventStore` open performs
neither a full-table `events` scan nor a write transaction, so CLI or diagnostic
opens do not contend for the SQLite write lock against an active writer, while
any unprojected receipt written by an older release beyond the watermark is
still projected on reopen without a table scan.

The index `events_kind_seq_ts_idx` covers the kind of every event, so a read of
chosen kinds skips the rest of the log. A log of an older release gets it the first
time this release opens it for writing. That open reads the whole log once and
takes longer: 0.8 seconds for 200,000 events on a server, and longer on a slow disk. The
index does not raise the format, and it makes the file about 2 % larger.

Releases from before the first one that records a format do not read it, so a
downgrade below that release is not guarded. Across a raised format the only way
back is a copy of the stopped log, with its siblings and keys as described above,
taken before the upgrade.

## Mailboxes nobody collects

A session name rarely comes back, so directed mail to an ended session waits for
nobody. Mail addressed to a role (`project/role`) waits in the role's own
mailbox, `role:project/role`, for its next holder. Neither is ever deleted; a
custodian hands it on or closes it, and the journal records who did it and why.

**Name the custodians.** Start the hub with `--mailbox-custodians FILE`, a JSON
object from a name, a project or `*` to the custodian's name:

```json
{"*": "owner/desk", "api": "api/manager", "web": "web/manager"}
```

A value may be a role: `api/manager` here is held by whichever session runs the
api project's manager seat, so custody follows the role, not a session name.
A name's own entry wins, then its project's (a role mailbox's project is the
role's, and a bare `<project>-presence` presence holder's project is
`<project>`), then `*`. A missing file names no custodian, so every custodian action
is refused; a malformed file stops the hub at startup. Changes take effect at the
next start.

**Check regularly.** As a recurring task of each project's manager (a TODO item,
not a timer), run:

```bash
synapse doctor --mailbox-orphans --db-path ~/.synapse/hub.db
synapse mailbox drain ~/.synapse/hub.db --project api --name api/manager --live --close --reason "sessions ended"
```

The doctor warns while the project has mail waiting for names quiet for 7 days
or more. `drain` prints the plan; review it, then add `--execute`, or use
`--to NAME` instead of `--close` to hand the mail to a successor or a role.

A drain waits 30 seconds for each verdict by default. On a slow hub, set
`--timeout SECONDS` to a longer wait. After exit 2, check the journal for
a `mailbox_handover` record and run the plan again without `--execute`.
A lost reply can leave the mailbox closed or its mail already forwarded.

**Upgrading to role mailboxes.** Older hubs counted mail to a role under the
plain role name as well. A role mailbox starts where that name's mailbox stood,
so mail acknowledged or closed under the plain name is not delivered again; the
rest of the role's retained mail goes to the first holder that reconnects with
its mailbox, at most 1000 messages per reconnect. To retire old role mail,
close it under the plain role name before the upgrade, while the old hub still
runs (`synapse mailbox orphans` lists the plain role names with pending mail;
`synapse mailbox close api/reviewer --name api/manager --reason "..."` or a
`drain --close` of the project closes them). Then upgrade and restart the hub.

## When the hub stops on its own

While it serves, the hub runs background work: the delivery deadline sweep,
message-forward retries, live checkpoint anchoring, the token-set file check
and, with `--require-signed-frames`, the re-check of signing connections'
keys.

- **A storage failure stops the hub, on purpose.** When the event store fails
  under the delivery sweep, the forward retries or the checkpoint anchoring,
  `synapse hub` ends with that error. A sweep or anchor that stopped quietly
  would leave deadlines unexpired, forwards unretried or writes unanchored
  while the hub looked healthy. The service unit restarts the hub within its
  start budget (next section).
- **A connection that cannot be written to never stops the hub.** A delivery
  notification for a connection that is already going away is logged and
  stays pending in the journal. An identity-key refusal that cannot be
  delivered is logged, and the connection is still closed.
- **The token-set check and the key re-check log a failure and try again**
  at their next interval.

## Start budgets: when a unit stops trying

Every generated user unit restarts after a failure, waits longer before each
new attempt, and stops after a fixed number of starts inside a fixed window.
A unit that cannot start then rests in the `failed` state. It does not restart
without end.

| Unit | First delay | Longest delay | Starts allowed | Window | Failed after |
| --- | --- | --- | --- | --- | --- |
| `synapse-hub.service` | 2 s | 30 s | 10 | 600 s | about 3.5 minutes |
| `synapse-presence@`, `synapse-arm@`, `synapse-waker@` | 5 s | 60 s | 30 | 1800 s | about 26 minutes |

"Failed after" is the time a unit that fails at once keeps trying.

- **The hub budget is short.** A hub that cannot start, for example because
  its event store cannot be opened, is a fault to see at once. A store that
  needs a newer store format stops the hub with status 78 and no restart at
  all ([Store format and the way back](#store-format-and-the-way-back)).
- **The listener budget is long.** A presence holder exits whenever the hub is
  unreachable, so it must outlast an ordinary hub restart or upgrade. The wake
  listener and the waker reconnect inside their process and use a start only
  when the process itself dies.
- **Presence registration refusals stop the unit.** The shipped and generated
  presence units use `RestartPreventExitStatus=78`. An occupied or invalid name,
  a reserved name or a refused identity proof needs attention before restarting
  the unit. Transient hub unavailability keeps the configured restart budget.
- **A hub outage longer than the listener budget** leaves presence holders
  failed. After the hub is back, start them again (see below);
  [`synapse service status`](#seeing-what-needs-attention-synapse-service-status)
  names them.

To see what has stopped trying, and to start it again:

```bash
systemctl --user --failed 'synapse-*'
systemctl --user reset-failed 'synapse-presence@*'
systemctl --user start "$(systemd-escape --template=synapse-presence@.service -- 'myproject')"
```

`reset-failed` clears the used-up budget; without it systemd refuses the start
until the window has passed.

The growing delay uses `RestartSteps=` and `RestartMaxDelaySec=`, which systemd
understands from version 254. An older systemd logs both lines as unknown and
restarts at the first delay every time: the hub is then failed after 20
seconds and a listener after 150 seconds of continuous failure. On such a
host a hub upgrade that takes longer than 150 seconds leaves presence holders
failed.

Each generated unit names the processes it owns in its `# Owns:` line. Stopping
a unit kills everything in its control group. The waker unit therefore never
starts the tmux server: a tmux server started inside a unit dies with that
unit, together with every session of every seat on it.

Units installed by an earlier release keep their old text, which restarts
without limit, until they are regenerated with `synapse init
--install-user-services`, `synapse arm install` or `synapse waker install` and
restarted. Installation does not restart running units.

### Installing over a unit you changed

An installation replaces the text of the units it writes. A unit that you
changed is not lost: its former text stays beside the new one, for example as
`synapse-hub.service.before-3f2a91c07d5e`. systemd ignores that file.

If the former `ExecStart` had options that the new one lacks or sets to another
value, the installer names them. It prints the names only, because a value can
be a secret. To keep such options, put them into a drop-in, which no
installation touches:

```bash
systemctl --user edit synapse-hub.service
```

```ini
[Service]
ExecStart=
ExecStart=%h/.local/bin/synapse hub --port=8876 --db=%h/synapse/hub.db \
    --relay-log=%h/synapse/feed.ndjson --relay-max-lines=20000 \
    --max-connections-per-host=128
```

The empty `ExecStart=` clears the generated command. The second one repeats it
and adds your option. Remove the former copy when you no longer need it.

## Seeing what needs attention: `synapse service status`

`synapse service status` reads from systemd every `synapse-*` user unit and
every unit related to the hub, and prints one line per unit: what is wanted of
it, what it does, and the start limit it was loaded with. It changes nothing.

"Wanted" is read from the unit-file state: only `enabled` and
`enabled-runtime` mean that the operator asked for the unit to run. A unit
that is merely `linked`, `static`, `disabled` or transient is reported with
that state and is not counted as wanted.

```text
$ synapse service status
synapse-hub.service: unit file enabled, is active/running, restarts 0, result success, start limit 10 starts in 10min
  owns: the hub process
synapse-presence@myproject.service [WantedBy, Before]: unit file enabled, is failed/failed, restarts 30, result exit-code, start limit 30 starts in 30min
  owns: one presence listener process for %I
  attention: enabled but failed: it stopped trying; reset and start it
tmux server pid 4810 is in tmux-server-4810.scope
units: 2, needing attention: 1
to bring back units that are enabled but not running, after checking why:
  systemctl --user reset-failed -- synapse-presence@myproject.service
  systemctl --user start -- synapse-presence@myproject.service
```

A unit gets an `attention` line when it is:

- **enabled but failed**: it used up its [start budget](#start-budgets-when-a-unit-stops-trying)
  or could not start. This is what a presence holder looks like after a hub
  outage longer than its budget;
- **enabled but not running**;
- **restarting**, with the number of restarts so far;
- **restarting without a start limit**: the unit was installed before start
  budgets existed and would restart without end. Regenerate it;
- **restarted without a start limit**: the same kind of unit, caught running
  between restarts. A unit that runs for a while before each failure is
  usually caught this way, so its restart count is the sign. Regenerate it.

The report also says where the tmux server lives and flags a server inside a
service unit; see [The tmux server and unit stops](#the-tmux-server-and-unit-stops).

The command prints the `reset-failed` and `start` commands for units that are
enabled but not running. It does not run them: why a unit stopped trying is
for the operator to check first. Recovery after a long hub outage is therefore
a visible, manual step, not an automatic one.

The exit status is 0 when nothing needs attention, 1 when something does, and
2 when the service manager does not answer. `--json` prints the same report
with a `healthy` flag and an `attention` list, as a feed for a dashboard or a
monitoring check.

## The tmux server and unit stops

The first `tmux new-session` on a host forks the tmux server, and the server
stays in the control group of whoever ran that command. When that is a systemd
service unit, for example a hand-written unit that runs `synapse agent-tmux
start`, stopping the unit kills the server and with it every session of every
seat on the host.

Synapse keeps the server out of every other unit in two ways:

- **A new server starts in a service of its own.** When `synapse agent-tmux
  start` or `synapse worker-session` would create the tmux server, Synapse
  first starts an empty server with `systemd-run --user
  --service-type=forking` in a transient service named
  `synapse-tmux-server-<id>.service` that holds only the server
  (`exit-empty` is off, so it waits for the first session). The user service
  manager starts that service, so the server does not inherit the caller's
  sandbox: a server first created from a unit with `NoNewPrivileges`, a user
  namespace or a seccomp filter would otherwise pass them to every later pane,
  and `sudo` or a helper that needs privileges would fail in every seat. The
  caller's `PATH`, `LANG`, `LC_ALL` and `TMUX_TMPDIR` are passed on by name;
  other variables come from the user manager. The session itself is then
  created by the caller's own `tmux new-session`, so its exit code, output and
  environment are unchanged. When a server already runs, nothing is started.
  Without a systemd user manager, or when the service start is refused, the
  server is started in place, as the caller's own child, where tmux would
  have started it anyway.
- **A new server keeps only a small, fixed environment.** Every session copies
  the server's global environment, so whatever the server holds reaches every
  seat. Right after Synapse starts a server, before any session exists, it
  unsets every global variable except the user, locale and desktop-session
  ones (`HOME`, `USER`, `LOGNAME`, `SHELL`, `PATH`, `LANG`, `LANGUAGE`,
  `LC_*`, `TZ`, `TMUX_TMPDIR`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`,
  `DISPLAY`, `WAYLAND_DISPLAY`, `XAUTHORITY`, `SSH_AUTH_SOCK`). That removes
  what a launcher service would otherwise hand to every seat: its `TMPDIR`
  and `XDG_*_HOME` directories, its `SYN_*` identity, and systemd's
  per-service keys such as `INVOCATION_ID` and `JOURNAL_STREAM`. The names
  dropped, never their values, are logged at debug level. A server that
  already runs is never changed.

  If you set `XDG_DATA_HOME`, `XDG_CONFIG_HOME` or `XDG_STATE_HOME` on purpose,
  list them in `SYNAPSE_TMUX_SERVER_KEEP_ENV`, comma-separated, in the
  environment that starts the first seat. Otherwise every seat looks for its
  Synapse machine key under `~/.local/share` instead of your data directory,
  proves a different key, and the hub refuses the identity it pinned. A listed
  variable is kept and also copied into a server the user manager starts.
- **A running server can be moved.** `synapse service tmux-server` prints
  where the server lives:

  ```text
  $ synapse service tmux-server
  tmux server pid 4810 is in my-bridge.service
  stopping my-bridge.service would kill the tmux server and every session on it
  to move it into a scope of its own, without a restart: add --move
  $ synapse service tmux-server --move
  tmux server pid 4810 is in my-bridge.service
  stopping my-bridge.service would kill the tmux server and every session on it
  tmux server pid 4810 moved from my-bridge.service to tmux-server-4810.scope
  ```

  The move asks the user service manager for a new transient scope that holds
  the server process. The server is not restarted and no session is touched.
  The command reports the move only after it has read the server's control
  group back. It exits 1 while the server is in another service unit and 0 otherwise;
  the server's own `synapse-tmux-server-<id>.service` does not count.

Only the server process is placed. A tmux built with systemd support, 3.4 and
later, already runs every pane in a scope of its own. With an older tmux the
panes stay children of the server in the original control group, and a stop of
that unit still ends them.

The generated waker unit never starts tmux, so it cannot own the server; see
its `# Owns:` line.

## Restarting the hub safely

The hub restarts cleanly because both ends are built for it. With `--db`, a restart
replays the event log, so active leases are **restored rather than dropped**. On the
client side a finite waiter **exits with code 3 when its socket drops** instead
of hanging on a dead connection, so its caller can re-arm it rather than go
dark. An unbounded `synapse wait --timeout 0` re-arms internally after an
established connection drops and retries temporary hub unavailability with a
bounded delay. Takeover and identity-refusal verdicts still stop it.

On `SIGTERM` or `SIGINT`, the hub stops accepting new sockets, closes active
WebSocket sessions through the server close path, and bounds the close handshake
with `--shutdown-close-timeout` (default 5 seconds). Authoritative mutations are
appended when the hub accepts them; shutdown does not batch unflushed claims for
later. If `--db` is enabled, a claim accepted before the stop event replays from
the event log on the next start.

When a waiter re-arms right after its process was killed, its old name can still
linger on the hub until the WebSocket keepalive reaps it. By default the hub
sends a ping every `15` seconds and, after sending one, waits another `15`
seconds for its pong. A failure just before the next ping is noticed in about
15 seconds; one just after the previous ping can therefore retain its name for
almost 30 seconds (ping interval plus pong timeout). The wait for the pong is made of
steps and counts them, not the seconds: when the hub itself stands still, for example
because its disk does not answer, that uses up one step, and the pongs that arrived in
the meantime are read before the hub closes anything. A 0.29.0+ client
re-arms with **takeover**: the hub evicts the stale holder (closing it with code
`4010` *superseded*) and rebinds the name, so the re-arm succeeds instead of failing
with a `4009` name conflict. Takeover needs **both ends on 0.29.0+** — the client to
ask for it and the hub to perform the eviction. The keepalive's bounded
15-to-30-second detection window is the backstop for a genuine ghost.

A connection whose end the hub has seen is no conflict at all, with or without a
takeover. On a busy hub it can keep its name until its last frames are handled; a
client that is back before that waits for it, for about three seconds at most, and
then takes the free name. An ownership lease protects the name in this time too, and a
claim does not outlast a revocation of its name, a new key of its seat or the first key
that the name is pinned to. The same holds for a claim on the release connection of the
seat. A client that closes its connection while it waits gets neither the name nor a
lease on it.

The takeover swap is atomic from every other session's point of view: the hub rebinds the name to the new socket *before* the
eviction close handshake runs, so a directed message racing the takeover is
delivered to the new owner, never to the evicted socket, and two takeovers
racing each other can never co-bind one name. The hub logs takeover outcomes without
message payloads: accepted takeovers, cooldown refusals, plain name conflicts,
and name-switch denials include the sender name, remote host, and close reason.

So a coordinated restart is safe when every live client is on 0.28.1+: announce,
restart the service with the command below, and the fleet re-arms against the
fresh hub on its own. Pick a
quiet moment, announce before and after, and never start a restart that would strand
a client too old to exit-on-drop.

### One job, checked before and after: `synapse service hub-restart`

`synapse service hub-restart` reads from systemd which user units depend on the
hub and prints the plan. It changes nothing:

```text
$ synapse service hub-restart
hub unit: synapse-hub.service — active/running pid 4711, restarts 0
dependent service units: 6
systemd would stop or restart with the hub: 1:
  my-bridge.service [RequiredBy, Before] active/running pid 4802
left alone by systemd: 5 (6 of all dependents running now)
no restart requested; to restart, pass the hub pid shown above: --authorized-hub-pid 4711
```

Two kinds of dependent behave differently:

- A unit with `Requires=`, `BindsTo=` or `PartOf=` on the hub is **stopped or
  restarted by systemd together with the hub**, with everything in its control
  group. The command refuses to restart the hub while such a unit exists.
  Replace the requirement with `After=synapse-hub.service`, or pass
  `--allow-dependent-restart` when restarting that unit too is intended.
- A unit with only `After=` or `Wants=` is left alone by systemd. Its process
  reconnects, or exits and is restarted within its
  [start budget](#start-budgets-when-a-unit-stops-trying).

To restart, pass the process id from the plan:

```bash
synapse service hub-restart --authorized-hub-pid 4711
```

The command then:

1. refuses if the hub no longer runs as that process, so an authorisation
   cannot be replayed against a later hub;
2. takes the host-local lock `$XDG_RUNTIME_DIR/synapse-channel-redeploy.lock`,
   the same one the redeploy checklist command takes, and refuses if it is held;
3. sends **one** `systemctl --user restart` job for the hub unit. It never
   stops the hub as a separate step: a separate stop lets units that want the
   hub start it again in the gap and leaves units that require it stopped;
4. waits until the hub answers a roster question (`--answer-timeout`, default
   60 seconds);
5. watches the dependents that were running until each runs as a new process,
   for at most `--settle-timeout` (default 45 seconds), and prints what happened
   to each one. A dependent that keeps its process is called unchanged only at
   the end of that time: right after the restart it may not have noticed yet
   that the hub went.

It starts, stops and resets no other unit. When a dependent is left not
running, the command prints the `reset-failed` and `start` commands for it and
exits 1.

| Exit status | Meaning |
| --- | --- |
| 0 | The plan was printed, or the hub was restarted, answers, and no dependent that was running is left not running. |
| 1 | The restart job was sent, but the hub did not answer or a dependent stayed down. |
| 2 | Refused, or the service manager did not answer; nothing was restarted. |

A restart job that times out is reported as `uncertain`: systemd may still
carry it out. Run the command again without `--authorized-hub-pid` to see the
state before deciding anything further.

### Warm-start reconnect storm (mass waiter re-arm)

After a hub process restart (upgrade, `systemctl --user restart synapse-hub`,
or a crash recovery), **every** live waiter and presence socket tries to
reconnect at once. On a busy dogfood workstation that can briefly:

- fill the listen accept queue (`ss` shows large `Recv-Q` on the hub port);
- make `synapse who` / `synapse health` fail or time out for a few seconds;
- log a burst of connect/welcome frames until the queue drains.

This is **expected transient behaviour**, not a permanent outage. Mitigations:

1. **Expect brief unavailability.** Allow 5–30 seconds for the accept queue to
   drain before treating `who` failures as a broken install.
2. **Stagger intentional restarts when you can.** Prefer upgrading one machine
   at a time; avoid bouncing the hub during a fleet-wide agent restart storm.
3. **Systemd restart pacing.** The generated units start with a short delay
   (2 seconds for the hub, 5 for listeners) and lengthen it on repeated
   failure, which spreads a reconnect storm; see
   [start budgets](#start-budgets-when-a-unit-stops-trying).
4. **Capacity.** If the storm routinely hits `--max-clients`, raise the ceiling
   or reap stale waiters (`syn-reap`) before the bounce so fewer sockets re-arm.
5. **Do not SIGKILL the hub while Recv-Q is still draining** unless the process
   is wedged; a second restart only multiplies the reconnect wave.

See also [Troubleshooting](troubleshooting.md) for capacity and exit-code `3`
re-arm behaviour.

## Large local fleets and connection limits

Size capacity by simultaneous WebSocket connections, rather than terminal count.
A terminal can have a receiver, hooks, waiters and temporary send or lock clients;
20 terminals can therefore consume a 128-connection host budget. Open local clients
share the loopback host bucket. A reverse proxy can also place all clients in one
host bucket. Reserve capacity for commands and reconnect overlap.

For a trusted local fleet targeting 100 terminals, an operator profile is:

```bash
synapse hub --port 8876 --db /path/to/hub.db --hub-id EXISTING_HUB_ID \
  --max-connections-per-host 2048 --max-clients 4096 \
  --durable-ingress-events 10000 --durable-ingress-bytes 16777216 \
  --durable-ingress-window 60
```

Retain the existing database and hub ID when changing a service command. Persist
these flags in the service configuration, verify the effective command after
restart, and retain a consistent database backup before maintenance. This profile
raises finite ceilings; the generic defaults remain 32 connections per host and
256 clients overall. It is not a throughput or uninterrupted-delivery guarantee.
Verify the workload on the deployment hardware before declaring it supported.

The per-host refusal is close code `4015`; the global client refusal is `4013`.
The separate unauthenticated connection ceiling can produce `4014` on a secured
hub. Connection ceilings do not replace frame rate limits (`--host-rate` and
`--host-burst`) or durable chat quotas. On an open loopback hub, durable ingress
budgets are also shared across local clients, so raising only the connection cap
can leave a busy fleet blocked by the default chat quota. Keep all limits finite
and size the byte budget for actual message sizes.

Include existing services, hooks and reconnect overlap in the socket budget, and
check file descriptor limits, memory, delivery latency and disk growth under load.
Receivers must continuously consume protocol frames. Use unique client message IDs,
check delivery receipts, and re-arm or reconnect after a refused connection; a
successful WebSocket handshake alone does not prove registration or delivery.

### What the hub writes to its log

At its normal level the hub writes one line for each admitted frame that is not a
service call, with the body of a channel message and of an attachment left out. A frame that a connection sends
all the time is the exception: a heartbeat or a receipt (`ack`) of a connection that
already holds a name is written only with `--log-level DEBUG`. The heartbeat that
registers a name keeps its line, so the log still shows when each seat came. That a
connection was opened or closed is written with `--log-level DEBUG` too. A refused or
failed connection is always logged.

## Outbound backpressure

A peer that stops reading must not hold the hub's fan-out indefinitely. Each
outbound socket write has a five-second drain deadline. On expiry the hub attempts
close code `1013` (`outbound delivery timeout`) for one second, then aborts the
stalled transport and drains the write task. Healthy sockets continue independently;
receivers must reconnect and replay their durable mailbox after a disconnect.

The sender of a message waits for the writes to its recipients, because its receipt
reports them. For every other client the hub waits half a second at most. A write
that takes longer goes on by itself, in order and with the same deadline, so a
suspended terminal delays neither the messages between others nor a client that
registers.

The default replay queue holds 1,000 frames per socket. Cancelled frames free
space for new arrivals. Deferred broadcasts still count toward the limit.
A full queue closes the socket with code `1013` and reason `outbound replay budget`.

Directed receipts count only completed writes to a consume-live recipient or its
waiter. A sender echo or observer copy cannot make a failed recipient successful.
If every eligible recipient write fails, the receipt is negative with reason
`recipient_transport_unavailable`; the durable message remains available, and a
retry with the same `client_msg_id` is allowed. Once a recipient write succeeds,
the normal retry deduplication applies. A negative receipt does not prove that no
bytes arrived before the deadline; receivers must deduplicate retries by sender
and client message ID. Transport acceptance does not prove task execution.

Private-channel writes also run concurrently and use the same finite deadlines.
Channel receipts list only members whose writes completed; an entirely failed
fan-out remains retryable with the same client message ID.

## Claim-quota principals

`--max-claims-per-agent` is enforced against a hub-derived **quota principal**, not
the sender name written in a frame. On a token-protected hub, every connection using
the same connect token shares one claim budget even when that token permits several
agent names. Separate tokens retain separate budgets. The hub stores only a
domain-separated credential fingerprint in private claim-journal snapshots; it does
not expose that fingerprint in claim grants, public state snapshots, operator text
logs, or error text.

An open hub has no authenticated identity, so it fails conservatively to a remote-host
bucket. On the default loopback deployment that means all unsigned local connections
share the configured claim cap. This is the explicit compatibility fallback that
prevents a process from reconnecting as `agent-1`, `agent-2`, and so on to freeze an
unbounded number of scopes. If local workers need independent quota budgets, protect
the hub with distinct high-entropy connect tokens. Forwarded claims are charged to
the already-authorised federation peer, never to the nested claimant name asserted by
that peer.

Handoffs keep their original quota charge until the receiving agent renews the lease
through its own admitted connection. That renewal transfers the charge only if the
recipient principal still has capacity, preventing offline handoffs to invented names
from becoming a quota bypass. Legacy journal rows without a principal remain charged
to their recorded owner after replay.

## Fleet-wide announcements

A global priority or CEO broadcast can wake every general-purpose directed-only
waiter at the same instant. Automation that invokes a model on each wake can then
hit the provider's request-rate limiter. Interactive `agent-tmux` pane bridges
ignore these global broadcasts and retain them as passive inbox traffic. For
other wake consumers, use both defences below:

- **Receiver side:** `synapse wait --wake-jitter` (default 8s) spreads broadcast
  wakes over a few seconds so the re-invocations do not land at once.
- **Sender side:** to roll an update out to a fleet, do **not** `--target all`.
  Send **directed and staggered** — one message per terminal, a few seconds apart —
  so pane bridges receive an exact target and other wakes remain spread:

  ```bash
  for p in api-dev test-dev docs-dev; do
    synapse send --target "$p" "upgrade to 0.30.0: pipx upgrade synapse-channel; restart your waiter"
    sleep 5
  done
  ```
