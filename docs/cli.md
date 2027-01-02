<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — command line reference
-->

# CLI reference

The `synapse` command exposes the following subcommands.

`send`, `listen`, `wait`, `git-claim` and the stdio MCP bridge identify an
open connection that reached its deadline without a welcome. `listen` and the
stdio MCP bridge exit with status 78 when registration needs a configuration
change. `wait` exits with its existing status 5 when the name cannot register as
asked: a refused identity proof, an invalid or reserved name, or a live holder
the hub will not let it take over. It exits with status 6 for a live holder when
takeover was disabled.

Captured console outputs below are historical examples, not a current-head
benchmark, production qualification or proof of interoperability with every
vendor. Reproduce the relevant command on your selected runtime and configuration.

For end-to-end examples that combine these commands with existing agent tools,
see the [Integration demos](integration-demos.md).

When the console starts with a closed output stream or a detached Python
text wrapper, it discards writes to that stream. A supervisor that detached
the wrapper keeps its binary buffer. The other stream still carries its
usual output. For example, with standard output detached, an invalid
argument still reports a usage error on standard error and exits with
status 2. With standard error detached, `synapse --version` still prints
the build identity on standard output.

Start-up is proportional to the command you run: the CLI imports only the
module family that owns the requested subcommand, so frequent short calls
(`synapse who`, `synapse send`, wake loops) skip the import cost of the rest
of the surface. A standalone `synapse --version` prints the build identity
without loading subcommands or plugins. This keeps the version probe used
by host installers independent of the installed adapters. `synapse --help`
and unknown commands still load the whole command table.

| Command | What it does |
| --- | --- |
| `synapse qualify verify RECEIPT --artefact PATH --junit FILE --public-key FILE --platform OS` | Recompute a qualification receipt offline. The receipt is an evidence-bundle profile. A wheel digest or a clean git tree must match, the JUnit report must match its digest and name the same tests, and a receipt from one operating system does not qualify another. Each Git read has a 30-second deadline. Exits 1 when verification fails and 2 when a file cannot be read. |
| <code>synapse compliance export&#124;retention&#124;report DB</code> | Read one existing snapshot, commit payload-free metadata and observe calendar retention; see [record observations](compliance.md). |
| `synapse hub` | Run the coordination hub. Exits 2 when startup is refused, and 78 when `--db` names an event log that needs a newer store format than this release reads; the log is left unchanged and the hub unit does not restart on 78 (see [Store format and the way back](deployment.md#store-format-and-the-way-back)). |
| <code>synapse progress beat&#124;sweep</code> | Record one strictly increasing execution step, or judge whether that claim has stalled. The default stall action is notify. See [Execution progress](#execution-progress). |
| `synapse commands` | List every subcommand by stability tier, or inspect a measured profile with <code>--profile first-use&#124;core&#124;adapters&#124;governance&#124;labs&#124;all</code> and optional `--json`. |
| `synapse setup` | Emit the `local-single-user` setup specification; inspect, plan, authorize, and apply allow-listed Linux/systemd-user effects; then authorize and prove directed waiter consumption plus durable hub restart replay. |
| `synapse completions` | Print a static tab-completion script for bash, zsh, or fish, generated from the installed CLI. |
| `synapse demo` | Run the real hub/Git/claim/guard/receipt path with scripted in-process identities labelled `CLAUDE` and `CODEX`; no provider CLI or model turn is launched. Writes JSON plus a static dashboard (`--output DIR` selects the destination). |
| `synapse benchmark` | Benchmark the installed package (event store, relay encoding, live hub round-trips) and print a scorecard with honest host context; `--compare BASELINE.json` gates the run against a saved scorecard, exit `1` on regression; `--trend STORE.db` accumulates runs and renders per-metric sparkline trends (`--ascii` for a printable-ASCII trend block); `--alert` gates the run statistically against its own same-host history, exit `1` on drift. |
| `synapse quickstart-coding` | Create a coding-fleet workspace, run the live overlapping-claim refusal demo, and print a success marker. |
| `synapse fleet-init` | Run doctor checks, optional `--fix`, a persistent workspace scaffold, provider-seat probes, scripted demo smoke, and a printed next-steps plan; no vendor sessions are started. |
| `synapse new coding-fleet` | Scaffold a runnable two-agent coding demo workspace. |
| `synapse health` | Probe the hub; exit `0` if reachable, `1` if not (wired as a container healthcheck). For a hub with `--require-identity-binding`, pass `--identity-key-file` and `--identity-key-id` for a key enrolled for the probe's `--name`. |
| `synapse worker` | Run a model worker that answers on the channel. |
| `synapse worker-session` | Run a provider command with `SYN_PROJECT`/`SYN_IDENTITY` and `SYN_OPERATION_ID` (the operation id of its outcome report) set and a waiter armed around it; record a command-file candidate and the separately observed process image. `--outcome-file PATH` creates a new private process report; `--read-outcome PATH` reads it without launching work. `--restore` starts a seat that a crash or reboot cut: always in tmux, and only behind `synapse seat-hold --wake-session`, which also runs the pane's waiter, and whose final marker decides within 80 s; the pane's command starts with `env -i` and a fixed list of names (`PATH`, `HOME`, `USER`, `LOGNAME`, `SHELL`, `LANG`, `LANGUAGE`, `LC_*`, `TERM`, `COLORTERM`, `TZ`, `DBUS_SESSION_BUS_ADDRESS`, `SSH_AUTH_SOCK`, `DISPLAY`, `WAYLAND_DISPLAY`, and the XDG, `TMPDIR` and `TMUX_TMPDIR` paths when absolute and outside every git or coordination tree) taken from this command's environment, never from the tmux server's, with the seat's `SYN_IDENTITY` and `SYN_PROJECT`, so a server that already runs with a stale `SYN_HOME` cannot redirect the seat; a hub token reaches the holder only in a private `0600` file beside its marker, never in the environment or on a command line (twice the holder's 10 s registration timeout plus a 60 s allowance for its start); no separate `agent-tmux wait` is started, the session record gets the holder's command, while the provider, its wake patterns and the managed update setting of `codex` follow the agent's own command after `--`, never the seat's name. It exits 75 and starts nothing when the seat is live (its tmux session exists or a live connection holds `<identity>-seat`), and 69, 70 or 78 when the restore must stop; a session it created for a seat that is not held is ended. `--restore --no-attach` records the restored pane and does not attach this terminal to it, for a caller with no terminal to give the seat; `--no-attach` alone is refused with exit 2. See [execution outcomes](execution-outcomes.md). |
| `synapse ledger` | Show this host's session ledger, schema `synapse.session-ledger.v1`: one row per agent session, keyed by boot, PID and start ticks (read from `/proc`, so only a Linux host records rows; elsewhere `seat-hold` and `worker-session` write none and `ledger restore` has nothing to start), kept in `$XDG_STATE_HOME/synapse/ledger/` (or `~/.local/state`; mode 0700; never inside a git or coordination tree). `seat-hold` and `worker-session` write each agent's start and end; nothing records an argument vector, an environment variable other than `SYN_IDENTITY` and `SYN_PROJECT`, screen text, or a token. `ledger show [--all] [--boot ID] [--json]` lists open rows, or every row. `ledger snapshot [--tmux-bin T]` records what runs now, in tmux panes and outside tmux: a start for each session nobody launched, the vendor's native session id and where it was read (`claude`'s per-process sessions file or `grok`'s list of active sessions, which name the process; the vendor's own session option in an argument vector, read in memory only and ignored when it forks the session; an open `codex` rollout file or agy conversation; last, `gemini`'s chat files, `kimi`'s session index or OpenCode's session database, which name only a working directory and a start, so an id is taken only when exactly one session of that directory began after the agent did, and for `gemini` only once the model has replied in it; a `claude` id, wherever it was read, counts only once `claude` has written its transcript (`~/.claude/projects/<dir>/<id>.jsonl`), because `claude` refuses to resume any other; every store is read without writing, and a file larger than 8 MB gives no id), the label focus and the tmux place, and an end for each session that is gone or was cut by a reboot, never for one that already has an end; it keeps its view in `current.json` and `boots/<boot_id>.json`, and each tmux query has a ten-second deadline. When a query needed for the snapshot times out or fails, it writes nothing and exits 3. If no server is running, it still records sessions outside tmux. `ledger restore [--boot ID] [--from-events --since UTC_TS] [--only IDENTITY …] [--json] [--execute]` starts again the seats a crash or reboot cut, and never arranges windows. A candidate is each identity's last row on this host whose end is `boot_cut` (or an earlier boot's row that never ended), or whose launcher vanished (`observed_gone` from `seat-hold` or `worker-session`); by default the previous boot's rows, with this boot's vanished launchers; never a real end. A row only the collector saw end, or whose last two restores could not start the agent, starts only when `--only` names it. For a same-boot crash (such as a display-server crash that closes terminal windows while tmux survives), `--from-events --since UTC_TS` reads this boot's events at or after that UTC timestamp, includes bare observed sessions that vanished then without needing `--only`, and on `--execute` also reopens unshown live tmux seats that have a recorded placement. A launcher's own end written just after a snapshot found its agent gone replaces that snapshot's end, so a seat ended on purpose does not show as cut; only an end written across a month's turn is not corrected, which the dry run shows before `--execute`. A row is held back with no resume handle (no native id, a carried id, an id not of the shape its vendor's resume option takes, or a vendor without a resume form: `claude --resume`, `codex resume`, `grok --resume`, `agy --conversation`, `gemini --resume` (in the row's working directory, where `gemini` looks its sessions up), `kimi --session`, `opencode --session`, never a permission flag), with a permission profile this host does not define for the seat's vendor, a working directory that is gone, or a tmux session name in use. A host's owner names permission profiles in `$XDG_CONFIG_HOME/synapse/permissions.json` (or `~/.config`), as `{"hosts": {"<host>": {"profiles": {"<name>": {"<vendor>": ["<option>", …]}}, "seats": {"<identity>": "<name>"}}}}`; a seat's profile is the one its row recorded, else the one `seats` gives its identity, and its options for the seat's vendor follow the vendor's executable in the resume command (`agy --dangerously-skip-permissions --conversation <id>`). The dry run shows each seat's profile and its full command. The file must belong to this user and be writable by nobody else; a file that cannot be read, or holds an unknown key, profile name, vendor or seat profile, or more than 16 options or one longer than 256 characters, stops the restore with exit 2. Without `--execute` it is a dry run that writes nothing at all (no line, no `seq`, no view, no lock) and prints the plan, the headroom it would wait for, the names (never the values) of the environment a seat would get and lose, and only the count of stale token files a cut holder left. With `--execute` it holds `restore.lock` (a second run exits 75) and, while holding it, before it plans, removes a regular file in the private marker directory when the name is `<safe-key>.<nonce>.token`, this user owns it, the file is older than the marker wait plus 120 seconds, and no live `synapse seat-hold --nonce` process of this user still holds that nonce. A younger file is left, because the holder process may not exist yet. A host whose process table cannot be read (no `/proc`, or one that does not show this process and its owner) sweeps nothing, because no live holder can be ruled out, and the plan says `stale token files: not checked`. It then takes a snapshot, and holds its own hub connection as `<host>-restore-planner` without a takeover: the first start waits until that connection has been up for 45 s, the hub must answer on it within 5 s before every start, a drop starts the wait again, and another hub, a hub that cannot be reached or a planner name already held stops the run (69, 69, 75). Before each start it waits for the hub's grace, then for headroom (`MemAvailable` at least the larger of 4 GiB and 15 %, 1-minute load at most 0.75 × the CPUs, memory pressure below 10, 30 s between starts; a host may only tighten these in `~/.config/synapse/restore.json`; 300 s without headroom exits 75), then asks the hub once more, so a start goes on a fresh reading of both (a hub answer that took long means a drop, and the host is read again, at most three times before the run exits 75), and reads the host again. Each seat is started by `worker-session --restore --no-attach` in the row's working directory, with the same fixed list of environment names as the restored pane (no `SYN_HOME`, no path inside a git or coordination tree; the hub token in `SYNAPSE_TOKEN`) and 105 s before its process group is ended. A seat's exit code 0 (started), 75 (live) or 70 (could not start) lets the run go on; any other code, or no answer (1), stops it with that code. Each outcome is recorded on the old row as `observe {restore}`, with the new row once seat-hold's start for it is seen. The first `SIGINT` or `SIGTERM` starts no further seat: a seat being started finishes within its usual bound, its real outcome is recorded, and the run exits 130; a second signal, or that bound, ends the seat's child's process group and records `interrupted`. Screens are off by default. A host opts in, in `$XDG_CONFIG_HOME/synapse/screens.json` (or `~/.config`), as `{"hosts": {"<host>": {"lines": 100, "keep_hours": 24}}}` (an empty entry takes these defaults; `lines` 1 to 2000, `keep_hours` 1 to 168). Each snapshot that writes then captures the last `lines` lines of every tmux seat's pane (`tmux capture-pane`) and keeps one file per row, replaced whole, in `screens/` in the ledger's own private directory (0700, files 0600). A dry run captures nothing. Pane text can hold anything a seat printed, so it never goes into a git or coordination tree or to the hub, and a row's screen is removed once the row has not been seen running for `keep_hours`. `ledger screen ROW_ID` prints one and exits 1 when none is kept. A screens file in error never stops a snapshot. A failed or timed-out pane capture leaves that pane’s previous screen in place. A placement adapter is optional and chosen per host in `$XDG_CONFIG_HOME/synapse/placement.json` (or `~/.config`), as <code>{&quot;hosts&quot;: {&quot;&lt;host&gt;&quot;: {&quot;adapter&quot;: &quot;none&quot; &#124; &quot;kitty&quot;, &quot;socket&quot;: &quot;unix:@kitty-{kitty_pid}&quot;}}}</code>. With `none`, the default, nothing is recorded or opened: a restored seat runs in its tmux session, and `tmux attach-session -t =<session>` shows it. With `kitty`, each snapshot records which kitty OS window (its name) and tab show each seat's tmux session, read with `kitty @ ls` on the given remote-control address and `tmux list-clients`. A placement is only ever recorded, never cleared. After `--execute` has started a seat that no tmux client shows, the restore opens a tab for it in the live OS window of the recorded name, or a new OS window of that name in a running kitty, in the recorded tab order. It never moves or arranges windows and never starts a kitty; with none running, it prints the attach command. A placement file in error stops a restore with exit 2, but never a snapshot, which then records no placement. `ledger install-timer [--synapse-bin PATH] [--tmux-bin T] [--interval SECONDS] [--start]` (Linux, systemd user units; exits 2 elsewhere) writes `synapse-ledger.service`, one `ledger snapshot` pass at `Nice=19` and idle I/O priority with at most 50 s, and `synapse-ledger.timer`, every 60 s by default (60 to 3600) and 2 minutes after boot, to `~/.config/systemd/user/`. The service gets no private `/tmp` and no hidden `/proc`: with either, the tmux server would look absent and every seat would be recorded as ended. An executable that is not systemd-safe or an interval out of range writes nothing. With `--drill` it also writes `synapse-ledger-drill.service` (one `ledger drill`, lowest priority, at most 900 s, its whole control group ended with it) and `synapse-ledger-drill.timer` (daily, at a random time within 6 h, caught up after downtime). Without `--start` it prints the two `systemctl --user` commands; with it, it runs `daemon-reload` and `enable --now` for the timers and exits 1 at the first that fails. `ledger drill [--synapse-bin NAME] [--tmux-bin NAME]` (Linux, tmux) proves the restore path works before it is needed. In a private directory (0700) under the temporary directory, it starts a private hub on a free loopback port and a tmux server on a private socket. There it starts a throwaway seat `drill/seat` behind `seat-hold`, with a stub agent named `claude` given a fresh session id. Then it checks, one step at a time: that `ledger snapshot` records the seat with that id; that the holder killed outright (`SIGKILL`) is recorded as gone; and that `ledger restore --execute --only drill/seat` starts the seat again with the agent resumed with that id. It ends the hub, the tmux server and its socket, and removes the directory, pass or fail. Each step passed is printed, and the result (`ok`, seconds, the step that failed and why) is appended to `drills.jsonl` in the ledger. It exits 0 when the drill passed, 1 when a step failed and 2 when it cannot run here (not Linux, no tmux or synapse, or a temporary directory in a git or coordination tree). The restore waits for the hub's grace and the host's headroom like any restore, so a drill takes a minute or more. `ledger read-v0 PATH` reads the interim tool's v0 files as v1 events and writes nothing. v1 keeps every monthly file: there is no retention yet. Exits 2 when the ledger may not be used here, 3 when the host cannot be read. |
| `synapse seat-hold` | Run an agent only while its seat's dedicated name, `<identity>-seat`, is held: `--identity ID [--nonce N] [--marker-dir DIR] [--uri URI] [--token-file FILE] [--wake-session S [--tmux-bin T] [--pane-probe-interval SECONDS]] -- <agent command>`. Without `--nonce` a fresh one is made, so a start from a recorded command never reuses one. The name is registered without a takeover, so a live holder is never displaced, and no ownership-lease token is used. Once the hub accepts it, a private `0600` marker named by the nonce says `held <identity>-seat <nonce>`, and only then does the agent start, as the holder's child in its own process group; once it has started, the marker says `ready <identity>-seat <nonce>`. On Linux the agent gets a parent-death signal, so it never outlives a holder that was killed. That signal and the check that the holder is still the parent run in a short fence step, the interpreter in isolated mode running `synapse_channel/seat_fence.py`, which then becomes the agent; the holder forks it without running the fork handlers of libraries loaded in the holder. A dropped connection is registered again without a takeover, and a stop does not wait for that registration; the seat ends only when the hub refuses the name at least ten times in a row, for ten minutes or longer. The time in which the hub gives no answer does not count, and one attempt without an answer starts the count again, so a hub that is slow or away does not end a healthy agent. Until then, and while a hub keeps failing, a second holder of the name is not recognised and both agents run. With `--wake-session` the holder is also the pane's waiter, in its own process (one Synapse process per seat): it wakes session S's agent on directed messages as `agent-tmux wait` does, and never takes the pane waiter's name from a live waiter. While the agent runs, the holder's own output goes to `<identity>-holder.log` beside the marker (mode 0600, rotated once at 4 MiB), never to the agent's terminal; if the holder dies meanwhile, its last lines are in that log. A waiter that stops leaves the seat running and records why in the log and in the seat's registry entry. A full disk does not stop it: the registry entry is kept in memory and written once there is room, and so are the first few kilobytes of log lines. When this holder ends, it removes `--token-file` only if that path is `<marker-dir>/<identity-key>.<nonce>.token` for its own identity and nonce. A dropped hub connection that it registers again does not remove the file, and a caller's own file is left in place. A holder killed outright (`SIGKILL`) cannot remove the file, so it stays in the private `0700` runtime directory (`/run/user/1000/synapse-seat-hold`) until the next restore sweeps it, or until that directory is cleared at logout or reboot. Exits with the agent's status, 75 when a live connection holds the seat (marker `refused`; nothing started), 69 when the hub cannot be reached (marker `unavailable`), 70 when the agent could not be started with its fence, including an agent command that cannot be executed (marker `failed`), 78 on a platform without a parent-death signal (marker `unsupported`), and 2 without an agent command or with a token file that cannot be read. |
| `synapse team` | Launch a hub plus one or two local workers in one shot. |
| `synapse mcp` | Serve identity-safe coordination tools over stdio, including bounded local-feed inbox and live status; opt-in `--native-client grok` or `--native-client claude` binds explicit name and role prefixes to that client's native session UUID; `--name-suffix <s>` registers `<SYN_IDENTITY>-<s>` from an agreeing forwarded `SYN_PROJECT`/`SYN_IDENTITY` (for Codex); an omitted `--name` resolves from an agreeing environment or `<git-project>/mcp` (see [MCP server](mcp.md)). A remote Grok client uses the [authenticated HTTP profile](mcp-http.md) and the [remote Grok connector](grok-remote.md). |
| `synapse mcp-tools` / `synapse mcp-call` | List and call allowlisted tools on an external MCP server (outbound). Stable taxonomy codes distinguish invalid config (exit `2`), deny-by-default access refusal (exit `3`), and tool failure (exit `1`). |
| `synapse mcp-pin` | Print the canonical descriptor and the SHA-256 pin of an external MCP server's tools, and a ready `"tool_pins"` fragment; it writes no config (`--descriptor-out FILE` keeps the descriptors in a new file). A pinned tool whose advertised descriptor changes is refused by `mcp-call` and marked `changed` by `mcp-tools`, with the code `mcp_tool_descriptor` (exit `3`). |
| `synapse mcp-registry` | Inspect signed registry entries with `list` or `show NAME`, using `--registry FILE --trust-bundle FILE`. The seed keys must be in an owner-only file outside the checkout. Inspection retains owner-only generation state; `--state FILE` overrides its location. `diff --from BEFORE --to AFTER --trust-bundle FILE` authenticates both local inputs without writing state. See [signed registry inspection](mcp-registry.md) for signatures, key rotation and exit codes. |
| `synapse mcp-gate` | `serve --config FILE` runs a stable-bearer gate in front of the [authenticated HTTP MCP listener](mcp-http.md) for a client that keeps one static secret: the bearer is checked on every request and replaced with the seat's current issuer token, the listener's certificate is pinned, and only allow-listed headers pass. `new-bearer --config FILE --seat PROJECT/seat` requires exactly one of `--secret-out FILE` and `--print-secret`, and still accepts `[--replace]`. `--secret-out` writes a new 256-bit bearer to a new owner-only file and prints only that path; `--print-secret` prints it once. The old form, which printed the secret with no flag, now refuses, and the message names both options. Only the digest is stored. Exits 2 on an unusable configuration, a seat with a work-changing grant, or an unusable bearer record. See [MCP bearer gate](mcp-gate.md). |
| `synapse sandbox` | Validate a capability manifest and pre-flight or run a `.wasm` tool against it (`validate`/`test`/`run`). |
| `synapse adapters` | Detect coding tools, wire claim-aware adapters, and inspect mutation posture (`list`/`install`/`uninstall`/`recover`/`mutation-status`). |
| `synapse integrations` | List accepted host versions and run supported `inspect`/`install`/`diagnose`/`uninstall` operations. Use `--profile-root` to isolate settings. For Claude Code and OpenCode, [inspection and diagnosis](integration-catalog.md#inspection-and-diagnosis) distinguish a negative verdict (exit 1) from an adapter error (exit 2). |
| `synapse a2a-card` | Print an Agent2Agent Agent Card projected from the live capability manifest. |
| `synapse a2a-conformance` | Print the local Agent2Agent conformance matrix. |
| `synapse a2a-serve` | Run the stdlib HTTP+JSON Agent2Agent bridge; an optional default-off gRPC subset has a separate security boundary described below. |
| `synapse a2a-client` | Outbound A2A HTTP(S) client: Agent Card discovery, message:send, and GET task against a second peer. |
| `synapse a2a-interop-trace` | Run the repository's separate stdlib HTTP(S) client against a live `a2a-serve` bridge and emit a scoped discovery/task receipt; this is not third-party conformance. |
| `synapse channel` | Manage private-channel membership and member-visible history; pair with `synapse send --channel`. |
| `synapse encrypt-key` | Generate and check at-rest encryption key files (needs the `encryption` extra to encrypt). |
| `synapse row-mac` | Rotate (`rotate`) or inspect (`status`) hub event-row MAC key rings offline safely under `<db>.writer.lock`. |
| `synapse token-set` | Manage a hub's connect-token set for `synapse hub --token-set` (the same file format serves `synapse hub --metrics-token-set`, in a separate file): `new` generates a 256-bit secret, stores only its digest and writes the secret to a new owner-only `--secret-out` file, or prints it once with `--print-secret`; `retire` removes a token; `list` shows identifiers, agents and validity, never a secret or a digest; `status` shows whether each running hub has the set on disk in force, and `status --prune` first removes the leftover files of hubs that are gone. A change whose result would not validate writes nothing. See *Rotating connect tokens* in `SECURITY.md`. |
| `synapse sqlcipher` | SQLCipher page-encryption ops for the hub event store: `rekey` via PRAGMA rekey, `migrate` plaintext → encrypted. |
| `synapse agent-tmux` | Wake an existing terminal-agent tmux session (Codex, Kimi, …) with a fixed safe prompt. `agent-tmux wait --first-no-takeover` joins an existing session only and never starts one; it registers the pane waiter's name without a takeover until one wait has held it, so a live waiter of the same seat is never displaced: it exits 6 when a live connection holds the name, and 2 when its `synapse` cannot wait without a takeover. A wait counts as having held the name only when it wrote the exact line `synapse-wait: registered <name>` on standard error; an exit code alone never does, since a timeout's 2 is also a usage error. Once a wait has held the name, later waits re-arm with a takeover as before. `worker-session --restore` starts its waiter this way. |
| `synapse codex-tmux` | Codex-defaulted alias of `agent-tmux`. |
| `synapse waker` | Install, inspect, persistently inhibit, or explicitly resume a systemd-supervised exact-seat `agent-tmux` bridge. The service restarts the bridge, never the provider terminal. |
| `synapse service hub-restart` | Print which user units depend on the hub and what a restart would do to them. With `--authorized-hub-pid <pid>` naming the running hub, restart it as one service-manager job, wait until it answers, and report each dependent as unchanged, restarted, stopped, started or changed. Refuses when systemd would restart other units with the hub, unless `--allow-dependent-restart` is given. See [Restarting the hub safely](deployment.md#restarting-the-hub-safely). |
| `synapse service tmux-server` | Print which systemd unit's control group holds the tmux server. A server inside another service unit is killed, with every session on it, when that unit is stopped; `--move` puts such a server into a scope of its own without restarting it. The server's own `synapse-tmux-server-<id>.service` does not count. See [The tmux server and unit stops](deployment.md#the-tmux-server-and-unit-stops). |
| `synapse service status` | Print, per Synapse user unit, what is wanted of it (enabled or not) and what it does (state, restart count, last result, start limit), the processes its unit file says it owns, and why it needs an operator if it does. Exit status 1 when a unit or the tmux server placement needs attention. `--json` prints the same report for a dashboard. Read-only. See [Seeing what needs attention](deployment.md#seeing-what-needs-attention-synapse-service-status). |
| `synapse label` | Set the terminal tab label and the status lines of the tmux session this runs in, so that the terminal says which group, project, vendor and seat work in it. Details (`--focus`, `--vendor`, `--model`, `--session-name`, `--native-session`, `--terminal-identity`) are kept on the session and added to by later calls; `--show` prints them, `--restore` puts the session's earlier label and status back. Outside tmux it does nothing. See [Terminal label](terminal-label.md). Inside tmux it labels only the session that owns its own pane (`TMUX_PANE`); if the pane is unknown it labels nothing and exits 1, so pass `--session`. |
| `synapse dashboard` | Serve a local cockpit, read-only by default with separately armed operator relays, over hub snapshots, plus `/snapshot.json`; `--feeds-db` adds durable store feeds including `/postmortem.json?task=ID` and `/receipts.json`, and `--observed-peer HUB=URI` adds advisory peer-hub rows. |
| `synapse route-task` | Recommend agents for a board task using local capability signals. |
| `synapse resource-bids` | Rank live resource offers for a board task without reserving capacity. |
| `synapse memory-recall` | Recall matching durable memory records from a local event store. |
| `synapse work` | Optional: offline work-graph planning, validation and draft review, served by the separately installed `ordinantia` package; see [Offline work-graph review](#offline-work-graph-review-optional). |
| `synapse feed` | `read` prints one page of the hub's forward event feed (findings and marked chat) after a cursor bound to the hub and its journal instance; `ack` records, durably, the highest sequence a consumer has ingested; `bind` moves a legacy, sequence-only position onto a bound cursor once, by proof of its last row. Needs the `feed-read` grant. Experimental. See [The forward event feed](protocol.md#the-forward-event-feed). |
| `synapse send` | Connect, send one message, optionally await replies, and exit. |
| `synapse wait` | Block until a message addressed to you arrives, then exit (a wake trigger). |
| `synapse listen` | Stream channel messages until interrupted or until `--max-messages N` is reached. |
| `synapse arm` | Keep a waiter armed, or use `arm install --identity NAME [--start]` to write a permanent Linux systemd user waiter with mailbox replay and `Restart=always`. |
| `synapse relay` | Decode and print a lite relay log a hub mirrored to a file. |
| `synapse ingest` | Stream durable event-store records since a sequence cursor. |
| `synapse event-query` | Query a hub SQLite event store for temporal task and coordination history. It opens the store read-only and never writes it. |
| `synapse export` | Export a hub store read-only: `create` writes the journal and AEF receipts as plain files with a manifest, `verify` checks their consistency, `to-sqlite` copies them into a plain SQLite file; see [Exporting the journal](export.md). |
| `synapse mailbox handover` / `synapse mailbox close` | Act as `--name` on the pending directed mail of one name through the live hub. `handover NAME --to NEW --reason TEXT` re-addresses that mail to `NEW` (each message keeps its original sender, target and time, and cites its original journal sequence); `close NAME --reason TEXT` closes it and delivers nothing. `--through SEQ` bounds the covered mail. The name itself, its custodian from the hub's `--mailbox-custodians` map, and an operator granted `mailbox-handover` may act. One request covers at most 200 messages; exit 3 means more remain and running it again continues; exit 1 is a refusal with its reason. Exit 2 means the client received no verdict. Set the wait with `--timeout SECONDS` (default 30). |
| `synapse mailbox drain` | Find a project's orphaned mailboxes as `orphans` does (`--project` required) and, with `--execute`, hand each one's mail to `--to NAME` (a name or a role) or `--close` it, as `--name`, over one hub connection, repeating while the hub says more remains. Without `--execute` it prints the plan and changes nothing. The hub decides each request as for `handover`; a refused mailbox is reported and the drain goes on. A missing verdict stops the drain after `--timeout SECONDS` (default 30 per request). Exit 0 drained (or plan printed), 1 a refusal or unreadable store, 2 no verdict, 3 a mailbox still had mail after 100 requests. `--json` prints the plan or the outcome per mailbox. |
| `synapse mailbox orphans` | Read a hub store read-only and list directed mail that waits for names with no journalled activity for `--dormant-after-days` (default 7; `0` includes inactive names immediately): pending count, last activity and oldest pending message per name, most mail first; `--project`, `--active NAME`, `--all` and `--json` narrow or widen the view; `--live` also asks the hub (`--uri`, `--token`) for its roster, and a name connected now is never listed. It changes nothing. Each name shows the roles it (or its receive-only sidecar) last bound, from the hub's `role_binding` records; a role's own mailbox `role:<project>/<role>` is listed once a connection has bound the role or a holder has acknowledged role mail. |
| `synapse multihub` | Observe/follow a peer log read-only, or explicitly recover a stopped local watcher's durable quarantine (see [Multi-hub sync](multi-hub-sync.md)). |
| `synapse participant` | Probe or drive Participant Fabric providers: `list` reports each driver's readiness, `ask` runs one turn, `exchange` and `convene` run multi-party deliberations, `costs` reports per-session spend and telemetry from a hub event store. |
| `synapse adapters claude-plugin` | Inspect, preview, install, upgrade, diagnose and remove the optional [Claude Code plugin](claude-plugin.md) in one Claude profile. Installs and upgrades check the bridge and claim hook options before staging. Use `--native-session` for a separate address and claim owner per Claude session. |
| `synapse deliberate` | Conclude a council into a sealed, verifiable export package (`conclude`/`verify`). |
| `synapse federation` | Exchange, import, list, and revoke operator-confirmed peer-domain bundles (`offer`/`fetch`/`import`/`list`/`revoke`); fetch displays fingerprints and never imports. |
| `synapse compact` | Apply event-store retention and optionally write an HTML archive report. |
| `synapse postmortem` | Build a replayable task postmortem from a hub SQLite event store. |
| `synapse debug` | Fork a task's reconstructed state at a sequence point (read-only what-if). |
| `synapse reproduce` | Fingerprint a task's authoritative history into a deterministic digest. |
| `synapse causality` | Trace coordination causes, effects, or counterfactuals over the event log — federated across hubs with `--peer`; `contention` weighs overlapping live claims and advises who yields; `otel` exports the graph as OpenTelemetry spans; `health` flags orphaned claims, dangling dependencies, and stale claims. |
| `synapse merkle` | Commit the event log to a Merkle root, prove event inclusion, and generate the receipt-signing keypair (`keygen`). |
| `synapse bundle` | Export (`export`) and offline-verify (`verify`) signed `synapse.evidence-bundle.v1` forensic bundles carrying contiguous event ranges, RFC 6962 inclusion proofs, withheld stubs with leaf hashes, `authoritative` vs operator-gated `full` disclosure levels, and preimage-external `anchor_refs`. The Python and TypeScript verifiers refuse disclosed event JSON nested beyond 512 array or object levels. The [evidence bundle page](evidence-bundle.md) describes the document member by member. |
| `synapse aef` | Verify a hub's AEF evidence receipts offline, without the hub: write the trust file (`trust`), export receipts (`export`), verify them (`verify`), check inclusion in a signed tree head (`inclusion`), sign a tree head over a store's log (`sth`) so `verify --sth` can tell a complete export from a cut-off or rolled-back one, and countersign a verified head with a hybrid post-quantum key (`pq-key new`, `countersign`, `verify --countersignature`); see [Verifying AEF evidence offline](aef-verification.md). |
| `synapse reliability` | Build evidence-only reliability memory from a hub SQLite event store. |
| `synapse trust-graph` | Query the evidence trust graph (receipts, stale claims, conflicts) as text, JSON, or Graphviz DOT. |
| `synapse accounting` | Record and report opt-in model cost/token usage from a hub SQLite event store. |
| `synapse spend` | Operate a shared pool's owner-only spend ledger on the owner hub (`configure`, `status`, `audit`, `reconcile`, `verify`), or send one peer <code>request reserve&#124;settle&#124;query&#124;status&#124;verify</code> to an owner hub. |
| `synapse entitlements` | Record private account/pool/window facts, inspect quota evidence, match digest-approved compute work through `compute-subjects` and `suggest-compute` in the owner-local ledger, and `advertise` one pool, redacted, to fleet planners. Use unique JSON field names for records and compute files, and unique task IDs per compute file. Reads and appends reject a stored event whose ID or timestamp differs from its ledger row. See [entitlements](entitlements.md). |
| `synapse guardrail` | Check or sanitise text under a local policy, or explain the configured rules. See [local guardrails](guardrails.md). |
| `synapse app-task` | Offer, accept, start, attach, verify and correct owner-local human app work with a private allowance snapshot; see [Human app tasks](app-tasks.md). |
| `synapse fleet-scorecard` | Compose causality spans, opt-in accounting, live-claim contention, reliability findings, and optional benchmark history into an owner-only JSON bundle or a two-signal OTLP/HTTP collector push. |
| `synapse approval` | Request, decide, and replay human-in-the-loop approval gates from a hub SQLite event store. |
| `synapse verdict` | Declare evidence, record verdicts with the inputs they read, record corrections, and report verdicts that turned stale; approving a SHA-256 subject needs a fresh accepted verdict. See [Verdicts and corrections](verdicts.md). |
| `synapse attention` | List, snooze and resolve owner-local alerts. Optional desktop previews acknowledge only the selected revisions and states. See [Local attention queue](attention.md). |
| `synapse review-feedback` | Bind a Git commit to its author session, ingest a signed GitHub review, inspect an independent hub decision and route a content-minimised notice; see [Review feedback](review-feedback.md). |
| `synapse ttl-advice` | Build read-only lease TTL advice from a hub SQLite event store. |
| `synapse auto-action` | Introspect the opt-in auto-action reactor and manage the durable armed policy the orchestration loop reads (`show`/`arm`/`disarm`/`clear`). |
| `synapse board` | Print the shared task/progress blackboard. |
| `synapse supervisor` | Run an LLM-free supervisor that re-offers stalled tasks. |
| `synapse manifest` | Print the capability manifest of advertised agents. |
| `synapse directory` | Print a read-only capability directory from live agent cards (discovery only). |
| `synapse who` | List the agents currently online and hub-authoritative mailbox pending counts, optionally for one project or this identity with `--me`. The full-roster view shows the 20 largest positive mailboxes plus total identities/messages; `--all-mailbox-pending` (alias `--all`) expands every retained positive identity. `--observed-peer HUB=URI` appends advisory `observed@HUB` peer rows; `--hub HUB_ID` shows a message peer's roster instead, as `seat@HUB_ID`. |
| `synapse status` | Print a one-line hub summary (online agents, active claims, this identity's mailbox pending count) for shell prompts and tmux status bars, the counts as JSON with `--json`, or a refreshing operator dashboard with `--watch`; exit non-zero when the hub is down; `--observed-peer HUB=URI` appends advisory peer counters. |
| `synapse state` | Print active claims and their checkpoints (a resume view); `--observed-peer HUB=URI` appends advisory peer claims marked `observed@HUB`. |
| `synapse dead-letters` | Print directed messages the hub delivered to no consume-live recipient — no socket, or only stale sockets without a recent reaction/live waiter — worst first with the `syn inbox --as NAME` drain remedy. |
| `synapse approvals` | Print the relays awaiting a second operator under the two-person quorum — the pending set of the per-hub approval ledger (enforced but otherwise invisible), oldest first, naming each pending action and its first requester. Rides in the same state snapshot the dashboard and cockpit read. |
| `synapse doctor` | Check common coordination misconfigs, name `XDG_DATA_HOME` as the holder of the pinned machine key (`machine-key-home`; redirecting it creates a second key and the hub refuses with 4013), plus this identity's hub mailbox pending count, Synapse-named MCP servers the hosts would start (`mcp-host-sources`), and hosts running one without a claim guard (`mcp-claim-guard`); exit non-zero on a failure. `--fix` auto-repairs a down default local hub or missing waiter by installing and starting the user services; `--json` emits the verdicts for CI health gates. `--mailbox-orphans` reads the hub store at `--db-path` and warns when this identity's project has directed mail waiting for names quiet for 7 days or more, counting names on the live roster as active (`mailbox-orphans`). |
| `synapse init` | Print or install the local user services (hub, waiter, presence) as systemd units. |
| `synapse install-shell-hook` | Install auto-arming shell integration into Bash, Zsh, and Fish (idempotent, guarded block). |
| `synapse shell-hook` | Print the shell code that auto-arms terminals and wraps agent commands, for manual sourcing. |
| `synapse git-init` | Persist the local claim identity/URI/token-file path, install post-commit/post-merge auto-release hooks, and write a `.synapse/` conventions guide. |
| `synapse git-claim` | Claim work scoped to the current git branch (see [Git-native claims](git-claims.md)). |
| `synapse git-claim-check --staged` | Read the real staged index and fail unless one exact identity owns editable claims covering every path on this worktree and branch. |
| `synapse git-hook` | Install post-commit/post-merge hooks that auto-release a commit's claims. |
| `synapse git-release` | Release the claims whose paths a commit or merge just touched. Exit 69 when the hub cannot be reached or does not answer, so claims may stay held; exit 1 when the hub refused a release and the claim is still held. The installed hook does not fail the commit. |
| `synapse conflicts` | Predict cross-branch merge conflicts between overlapping claims; exit non-zero on a hit. |
| `synapse contracts` | `check --base main --branch A --branch B` finds API contract conflicts between branches that share no file, from `contracts.json` and exact SHA-256 versions: a dependent built against another contract version than a branch's new spec (`stale_dependent`), or a spec change whose dependents were not regenerated (`record_mismatch`). Prints one JSON report; exits 0 none, 1 found, 2 unusable input (including a missing or damaged git object), 3 not configured (no `contracts.json` at the base). Advisory: claims and blocks nothing. See [Contract conflicts](contract-conflicts.md). |
| `synapse cross-repo` | Scan a directory of repositories into a dependency graph (manifests/CODEOWNERS as edges), flag provably conflicting version pins, and join live claims onto it; with `--repo`, exit `1` when a connected repository holds a live claim; `--suggest-resolution` names each conflict's odd-one-out declaration; `--watch --notify-cmd` runs a sink command on coordination-fact transitions. |
| `synapse verify-release` | Run declared verification commands and write an observed release receipt JSON; `--merkle-db` commits the coordination log's Merkle root into it, `--signing-key` attests it with the hub key. |
| `synapse verify-result` | Verify a requested result, not only the exchange: `file` checks a file's exact SHA-256 and then its tests, `git` checks that a commit is on a remote branch, and with `--attempt-id`, `--intent-sha256` and `--base` (all three or none) also reads that attempt's marker beside the branch in the same listing (see [execution outcomes](execution-outcomes.md)), `deployment` checks either a legacy JSON health report (`--report`+`--revision`; independent only when the deployed service wrote it, keeping the report SHA-256 and mtime) or a generation-chain deployment (`--chain`+`--start-record`+`--base-generation`+`--base-artefact-sha256`+`--artefact-sha256`+`--attempt-id`+`--revision`, reading `synapse-generation.v1` strictly for pre-state and slot `base + 1` and reading the service's atomic `synapse-service-start.v1` record `{"artefact","generation","pid","schema","started_at"}`, recording `chain_head`, `slot_sha256`, `start_record_sha256`, `start_record_mtime_ns` and `observed_start_pid`, with procedural independence on single-user hosts), `migration` checks a SQLite migration identity and the defined schema digest (`--print-schema-sha256` prints that digest and exits 0 with no verdict), and `component` runs the catalogue read row that observes a component's own state, under the verifier's own grants, and compares the digest of its projection with the declared one. Prints one result record otherwise; exits 0 verified, 1 not verified, 3 not decided, 2 refused. Never redoes work. |
| `synapse operation` | Bind evidence to a claimed task on the live hub. `declare` comes from the live claim holder before the effect and names `--operation-id` (default `$SYN_OPERATION_ID`, which `worker-session` sets), `--epoch` (the claim's epoch or ownership epoch), `--effect` (`file`, `git_publication`, `deployment`, `migration`) and that effect's identifiers (for `deployment` either `--report`+`--revision` or `--chain`+`--start-record`+`--base-generation`+`--base-artefact-sha256`+`--artefact-sha256`+`--revision`; for `migration` `--database`+`--migration`+`--schema-sha256` with optional `--base-schema-sha256`); `--intent FILE` adds an authorisation intent and prints the digest the hub kept. `outcome FILE` publishes a `synapse.execution-outcome.v1` report (a `worker-session --outcome-file` or its `--read-outcome` output); `verification FILE` publishes a `synapse.result-verification.v1` or attempt-scoped `synapse.result-verification.v2` record from `verify-result` (accepting optional `--attempt-id HEX32` to bind a record as `v2`; the hub refuses `v2` rows whose attempt is unknown with `attempt_unknown` or whose sender is the declarer or any prior attempt executor with `verifier_is_actor`). Both need the `operation-evidence` grant. The local file is never changed. Exits 0 accepted, 1 refused, 2 no verdict, 4 the hub does not know operation records or kept a declaration without its intent, 5 the local record could not be read. `attempt` asks, before the effect, to open an attempt for `--operation-id`, `--epoch` and `--intent-sha256`; it prints the hub's answer and its request key, and `--idem-key KEY` asks again after a lost answer. It exits 0 only when the answer is `approved_fresh` and the attempt is open, 1 for any other answer, 2 no verdict, 4 the hub does not know the request. `state` prints the attempts of `--operation-id` with each one's state and executor (`--json` for a machine-readable answer); the hub answers only an identity holding `operation-read`, `operation-evidence` or `operation-seal` on the task. `intent --operation-id ID --out FILE` writes the exact text of the declared intent to a new file, for whoever approves it: the command computes the digest itself, so `sha256sum FILE` prints what `approval decide --subject sha256:HEX` names. It names every character of the text that a terminal acts on or does not show (`unshown_characters` in `--json`); a hub refuses new intents that hold one. It exits 0 written, 1 refused (no grant, no intent, or a text with another digest), 2 no verdict, 4 the hub cannot send an intent, 5 the file exists or cannot be written. `seal` ends an attempt whose executor fell silent: with `--operation-id`, `--attempt-id`, `--intent-sha256`, `--repository`, `--branch` and `--base` (and `--remote` for an atomic push instead of a local ref transaction) it asks the hub for the attempt's state on one connection and stops when the attempt has already ended, writes the attempt's `sealed` marker so that the effect can no longer land, reads it back, and only then sends the `seal` record; when the effect landed first, it seals nothing and records the `applied` marker that it found, which ends the attempt as applied; it needs `operation-seal`, which no identity holds unless a policy grants it. `unmark` removes one attempt's `applied` marker only when the hub reports the operation closed, does not say that the attempt is without an end, and only while the marker holds that attempt's `applied` blob; it never removes a `sealed` marker. `report DB --operation-id ID` reads one operation's chain from the hub's event store, with no hub connection and no grant, as `synapse postmortem` does: the declaration and its intent digest (recomputed and compared; the recomputed digest is printed when it differs), the kept intent field by field in canonical order with each value's canonical JSON (`intent_fields` and `recomputed_sha256` in `--json`), each approval note on that digest, every answer of the hub, the executor's reports, the independent verifications and the seals, each with its journal sequence. It gives the operation's state from its most consequential attempt (`verified`, `sealed`, `ended, unreconciled`, `outcome reported, unknown`, `attempt open, silent`, `attempt open`, `reconciled`) or, with no attempt, from its latest refusal or approval decision; an executor's report is never a success without a verification, a deadline never ends an attempt, and custody is "not recorded here". `--db-key-file KEY` opens an encrypted store and `--json` prints the document; it exits 0 when the operation is recorded, 1 when it is not, 2 without the store. `state`, `seal` and `unmark` exit 0 done, 1 refused (by the hub, an attempt that has ended, an effect that landed first, an operation that is not closed, an attempt without an end at `unmark`, or a marker that is not this attempt's `applied` one), 2 no verdict (the hub is silent or unreachable, or the seal did not reach the repository: send it again), 3 the repository's state is unknown, 4 the hub does not know `operation_state`, 5 an identifier of the wrong form or no `git`. `stop --scope SCOPE --reason TEXT` stops a scope (`installation`, `project:<namespace>`, `effect:<kind>` or `operation:<id>`): the hub opens no attempt of an operation in it and admits no approval of one until a resume, and prints the attempts in it that are neither sealed nor reconciled (even if an executor already reported an outcome), which the stop does not end; on a hub without an access file it warns that only a restart with one can lift the stop. `stop --seal --repository PATH` (with `--remote URL` to push) then seals each listed attempt (adopting `standing_seq` and its still-open `listed` attempts when the scope is `already_stopped`, while plain `stop` keeps exit 1), as `seal` does, and records what it read back: `sealed` (treating a concurrent `attempt_ended` refusal on `seal` as non-fatal so the read-back still lands), `applied` when the effect landed first, `unsealable` for an effect without a marker, or `unread`; an executor's own report is not trusted, and the request key is printed on every exit path once the hub link is entered. A repeat with the same `--idem-key` or a fresh `--seal` on a standing stop finishes an interrupted run without duplicating kept read-back rows; an attempt on a task the stopper holds no `operation-seal` on is reported `not_permitted`. It exits 0 only when every listed attempt is sealed or applied, 1 otherwise, 2 no verdict, 4 the hub does not know the request, 5 no `git` or no `--repository`. `level --scope SCOPE --level A1..A5 --reason TEXT` sets a scope's autonomy level by hand; it needs `operation-level` on the scope, also on an open hub, refuses a raise above the ratified cap `A2`, any raise under `--ladder on` (a raise there goes through judgement) and a raise while the scope stands stopped, and makes every automated approval from before it stale. It exits 0 recorded or already at that level, 1 any other answer, 2 no verdict, 4 the hub does not know the request. <code>resume --scope SCOPE --reason TEXT --case another_person&#124;only_person</code> lifts it; it needs `operation-resume` on the scope, also on an open hub, and is refused to an actor of the scope. Both print the answer, its journal sequence and the request key (`--idem-key KEY` asks again), and exit 0 recorded, 1 any other answer, 2 no verdict, 4 the hub does not know the request. `admit`, `retain` and `withdraw` settle an attempt that ended and was observed; each needs `--token`, `--task`, `--operation-id` and `--attempt-id`, comes from an identity that is no actor of the operation, and prints the answer, the journal sequence, the admission digest and the request key. `admit --verdict admitted&#124;refused --observation-seq N --evidence-bundle-sha256 HEX --statement-sha256 HEX` records the judgement (`--reason WORD` with `refused`, `--admission-index 1` for the one correction) and needs `operation-admit`; `retain --admission-sha256 HEX --candidate-id commit:HEX --custody-id result-HEX --manifest-sha256 HEX --request-sha256 HEX` records that the result is kept, and `withdraw --admission-sha256 HEX --reason TEXT` takes that back; both need `operation-custody`. The hub opens neither the bundle nor the statement. They exit 0 when the row is recorded, now or earlier, 1 any other answer, 2 no verdict, 4 the hub does not know the request. `settlement --operation-id ID --attempt-id HEX` reads whether the attempt is eligible and why not, and exits 0 only when it is. See the [settlement contract](coordination-settlement.md). |
| `synapse generation` | Inspect, publish, and seal an owner-only local deployment generation chain (`gen-<20 digits>.json`, schema `synapse-generation.v1`), refusing symlinks, group/world-accessible directories, network or FUSE mounts, gaps below the head, and non-canonical slot files. `head --chain DIR` prints `{"head":N}` and exits 0; `read --chain DIR --generation N` prints the canonical slot JSON and exits 0, or `{"generation":N,"status":"absent"}` and exits 1; `publish --chain DIR --base BASE --operation ID --attempt ID --artefact SHA256` writes a synced `.partial` file, hard-links `base + 1`, syncs the directory, and exits 0 (`{"status":"created",...}`) or 1 (`{"status":"refused","record":...}`); `seal --chain DIR --base BASE --operation ID --attempt ID` publishes `kind="sealed"` at `base + 1` carrying generation `base`'s artefact forward (or 64 zeros at generation 0), exiting 0 when sealed or 1 when refused (with the winning record, such as `applied`, in `"record"`). Invalid or corrupt inputs exit 2. |
| `synapse effect-suite` | `run --signing-key KEY --output DIR` runs cases 1 to 4 of the effect-safety suite against this package's own stack: each variant gets a disposable hub and Git repository, and the suite's own observer reads the branch, its reflog and the hub's journal, never the system's own report. It writes one record per variant, signed with an owner-only Ed25519 key file from `synapse merkle keygen`; `--variant NAME` (repeatable) runs only those. Failed and unknown variants print first; there is no score. `verify --public-key KEY.pub RECORD...` checks records offline. Needs `git` on `PATH` and the `cryptography` package of the `encryption` extra. Exits 0 every variant passed or is not applicable (`verify`: every record verifies), 1 a variant failed or is unknown (a record does not verify), 2 an input could not be used. See [effect-safety suite](effect-suite.md). |
| `synapse work-state` | `build` writes a hand-off packet pinning input files by SHA-256 and repositories by commit, with steps, unknown effects, remaining conditions and origin-labelled claims; `verify` re-checks it against the world now. Carries no authority. |
| `synapse policy-check` | Evaluate a release receipt against a policy file; advisory by default, `--enforce` to gate, `--trusted-signing-key` verifies the commitment's hub signature and emits a closed evidence verdict. |
| `synapse policy` | `sign` writes an Ed25519-signed copy of a JSON policy to a new file or stdout; `verify` checks it against a trust bundle (`--min-policy-version` refuses an older one). See [Signed policies](policy-engine.md#signed-policies). |
| `synapse identity` | Inventory and audit declared agent identities for enforcement-rollout blockers. |
| `synapse acl` | Shadow-mode (non-blocking) deny-by-default ACL evaluation of candidate accesses. |
| `synapse role` | Grant, revoke, and list role-claim authorisations (`grant`/`revoke`/`list`). |
| `synapse lock` | Run a command with fenced lease renewal and bounded release confirmation. |
| `synapse release` | Manually drop a claim you own (e.g. an `--auto-release-on manual` claim). |
| `synapse task` | Declare and update the shared task plan. |
| `synapse native-record` | Record caller-reported native-message metadata and optional text; the hub journals the declaration, delivers nothing and does not independently verify vendor action. |
| `synapse native-hook` | Record session-send tool calls from an agent client's hook: `claude` reads one call from standard input, spools it on disk and tries the hub, printing nothing and exiting `0`; `flush` tries the spool again; `status` counts its entries. |
| `synapse native-seat` | Keep the local register of which seat a vendor's native session is (`register`/`resolve`/`list`). |
| `synapse ops` | This host's catalogue of operations that vendor clients offer: `list`/`describe` read it, `gate`/`sign-qualification` decide and sign qualification, `run` runs one admitted row along the checked path and `inquire` reports a run without repeating it. See [Operations catalogue](operations.md). |
| `synapse workflow` | Validate and compile a declarative workflow into blackboard tasks (`validate`/`compile`/`plan`/`run`); `contention` weighs overlapping live claims involving the workflow's tasks. |

The installers of host packages accept the host version that the project tested.
`--accept-host-version VERSION` admits one other exact version for one command;
[the host package guide](integration-catalog.md) says what that leaves untested.

`synapse conflicts` repeats its read-only snapshot request at most once if the
first reply is missing. Both reads share the original two-second response
deadline. A persistent missing snapshot exits `1` and never reports a clean
prediction. This recovery does not retry claims, releases or other mutations.

Programmatic provider selection and the routed deliberation loop use the
[participant routing policy](participant-routing.md). Its cost ceiling checks an
estimated quote for one turn; `synapse participant` does not enforce a billing
reservation.

## First 60 seconds

The Hub's optional `--attachment-root PATH` enables the
[scoped attachment API](attachments.md). It requires the governed token,
identity-binding, durable message-authentication, ACL, role-grant and journal
posture described there. No attachment directory is created by default.
`--attachment-recipient-policy FILE` adds exact source-owned peer read grants;
it requires that local posture and `--multihub-serving-policy`. The owner-only
file is reloaded on every peer metadata and chunk request. See
[recipient-granted reads](attachments.md#recipient-granted-cross-hub-reads-wire-version-6).

`--service-grants FILE` names the programs that may answer `service.call` for a
prefix, each with its public key. The owner-only file is read again after every
change, and a file that cannot be used grants nothing. See
[letting a program answer for a prefix](identity-and-acl.md#letting-a-program-answer-for-a-prefix).

The installed CLI has a source-checkout-free validation path:

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

This is the measured `first-use` profile: three concepts, three shell commands,
no optional extras, and no implicitly started persistent service. Inspect that
contract, or the complete surface, without activating anything:

```bash
synapse commands --profile first-use
synapse commands --profile first-use --json
synapse commands
```

For an agent-consumable setup contract, use `synapse setup spec --profile
local-single-user --json`; use `synapse setup inspect --profile
local-single-user --json` to observe the current host, then `synapse setup plan
--profile local-single-user --json` to bind that fresh observation to an
inert effect plan. After reviewing a saved plan, `synapse setup
authorize --plan FILE --confirm-digest SHA256 --nonce TOKEN --json` emits an
expiring envelope bound to its exact target. Add `--authorize-restart-pid PID`
only when the plan requires restart authority; it must equal the read-only hub
PID already bound into that plan. A first start carries no PID. Save the
authorization and run `synapse setup apply --plan FILE --authorization FILE
--confirm-digest SHA256 --receipt ABSOLUTE_FILE --json`. On Linux/systemd-user,
that command re-inspects the target, reserves the nonce once, and applies only
the package-owned local hub and exact waiter effects. `--protect-pid PID` is
repeatable; bounded failure recovery and digest-bound receipts are mandatory.
After a successful apply, run `verification-plan` with the original plan,
authorization, and application receipt; review and authorize its exact digest
with `authorize-verification`; then run `verify`. Verification sends one
directed canary, observes the exact waiter ACK, restarts only the bound
`synapse-hub.service` PID, proves replay through a different PID, re-inspects
the target, and checks protected processes. `spec`, `inspect`, `plan`,
`authorize`, `verification-plan`, and `authorize-verification` do not mutate the
host. `apply` and `verify` are explicit effect boundaries. No setup command
accepts a secret in argv.
See [Machine-readable setup](machine-readable-setup.md).

The unfiltered command prints all five stability tiers. A profile is a
machine-readable discovery and package boundary, not a global feature toggle;
advanced commands stay available and activate only through their documented
extra plus explicit command or flag.

`synapse doctor` reports local wiring issues, including identity, hub exposure,
root-filesystem pressure, hub reachability, the current identity's waiter, and
**directed messages nobody reads**: one reader often answers to several names
(a terminal identity, an agent identity, a role name like
`project/coordinator`), and a message addressed to a name whose inbox no
cursor drains and whose waiter is absent lands durably in the feed while
waking no one — the human ends up relaying, the exact failure the bus exists
to remove. The doctor names such addresses with their message counts and the
remedy (`syn inbox --as NAME`, repeatable; a standing set goes in the
comma-separated `$SYN_ALIASES`, and each name advances its own cursor so
draining a role never consumes another reader's delta). The primary `syn inbox`
read is exact-identity scoped too: it uses the full resolved identity and an
identity-specific cursor, avoiding accidental cross-seat display or cursor
consumption. This local-feed convention is not an OS access boundary between
processes sharing the same account and readable feed. `syn inbox --project-wide` is the explicit opt-in to
the broader project feed, while `syn inbox --name PROJ/name` reads one exact
address. A bare `--as PROJ` remains an explicit project-wide alias. On
a fresh machine, a missing hub or waiter can be a warning before services are
installed. `synapse doctor --fix` repairs the safely repairable findings: when the
default local hub does not answer or the waiter is missing, it installs and starts
the local hub, presence, and wake services, then re-runs the checks so the exit
code reflects the repaired state. Findings the services cannot repair — identity,
exposure, disk pressure, or any non-default hub — are reported with a remedy but
never touched. `synapse doctor --json` emits every verdict plus the overall
health as one JSON document for CI health gates (it refuses the mutating and
checklist flags so stdout stays a single document); `synapse status --json`
does the same for the status counts, sized for monitoring scripts. Without an
explicit `--name`, status prefers the current worktree's configured
`synapse.identity`, then an agreeing `SYN_PROJECT`/`SYN_IDENTITY` pair; stray
ambient identity state is never reported as the mailbox owner. Roster and state
counts are independently measured: a missing or malformed reply renders as
`roster unavailable` or `state unavailable`, and JSON exposes
`roster_available` / `state_available` instead of presenting an unmeasured zero
as fact.
`synapse doctor --notify-cmd CMD` additionally pipes any warn/fail findings
to the sink command's stdin — one line each, remedy attached, hub URI in
`SYNAPSE_DOCTOR_URI` — turning the diagnostics into a proactive alert: a
healthy run sends nothing, under `--fix` the sink sees the state *after* the
repair. With `--json` the sink's output goes to stderr so stdout contains one
JSON document. As with `cross-repo --notify-cmd`, the command is split without
a shell. Wrap it in `sh -c '…'` if you need pipes. A failing sink does not
change the exit code.
`synapse doctor --token-set FILE` adds a `token-set` check over the hubs that
follow that set (`synapse hub --token-set FILE`). It passes only when a hub
runs and every running hub has the file on disk in force; the pass line
counts tokens in force that a hub's policy refuses. It fails when a running
hub is `stale` (it keeps an older set, so a change such as a retire is not in
force; the reason code is named) and when the hub states cannot be read. It
warns when no hub reports the set, when a hub is `pending`, and when files of
hubs that are gone remain, with `synapse token-set status FILE --prune` as
the remedy. A hub that is gone is never counted healthy.
Federated deployments can opt into peer checks without inferring ambient trust
state: repeat `--federation-peer PEER=URI` for the hubs to probe, add
`--federation-cursor PEER=SEQ` for the local consumed cursor when known, and
optionally pass `--federation-store PATH` to inspect imported bundle expiry and
revocation state. The peer probe uses the multi-hub log request path and reports
reachability, cursor lag (`log_end_seq - cursor` when the peer supports it),
measured clock skew from the peer welcome timestamp, and TLS certificate expiry
warnings. `--federation-token TOKEN` is sent only on these peer probes;
`--federation-skew-warn-seconds` and `--federation-cert-warn-days` tune the
warning thresholds. Add `--federation-path PEER=MODE` to declare the network
shape for certificate-pinned federation checks. Supported modes are
`direct-mtls`, `tls-passthrough`, `tailnet`, and `tls-terminating-proxy`; the
terminating-proxy mode fails because the remote peer pins the proxy certificate
and hub-side client certificates do not reach the hub.
`synapse status --watch` refreshes the line every `--interval` seconds (default
2) as an operator dashboard: each refresh opens its own probe connection so a
hub restart shows as an honest offline line, a colour-capable TTY rewrites
the line in place, and a pipe, a non-empty `NO_COLOR`, or `TERM=dumb` appends
one plain line per refresh. `--json --watch` streams one JSON object per
line (NDJSON). `--count N` stops after N refreshes;
Ctrl-C is the normal way to stop an unbounded watch and exits `0`. `synapse
demo` starts an ephemeral local hub and disposable Git repository, connects
scripted in-process `SynapseAgent` identities labelled `CLAUDE` and `CODEX`,
enforces separate claims, refuses both a deliberate claim
conflict and the corresponding unsafe mutation, transfers authority by atomic
handoff, runs observed checks, and releases with a supported receipt. It
succeeds when it prints:

The labels do not claim provider participation: the demo launches no provider
CLI and spends no model turn.

```text
success: coordination demo completed
```

The command writes `golden-demo.json` and `golden-demo-dashboard.html`. Use
`synapse demo --output ./synapse-golden-demo` to choose the artifact directory;
without it, the command creates a temporary directory and prints both paths.

For post-release local fleet restarts, `synapse doctor --redeploy-checklist`
prints package, service, roster, durable-state, and git-hook checks. It does not
restart services by itself, and restart commands are withheld by default. The
default checklist shows the installed executable, exact live hub PID, live
roster, SQLite event log, and claim-aware hooks. Only after fresh owner
disruption authority may an operator add
`--redeploy-authorize-restart-pid PID`. That opt-in renders, but does not run, a
command that rechecks the exact PID inside the fail-fast
`${XDG_RUNTIME_DIR}/synapse-channel-redeploy.lock` host-local custody lock before
restarting the hub, presence, and wake-listener units together. The lock remains
held while the hub itself is unavailable. Never reuse a PID authorization from
an earlier process or session.

For authorised release adoption, install the exact selected artifact, perform
the authorised locked restart and verify version, service health, roster/waiter
reconnect, retained replay and hook wiring. Publishing a tag alone does not
authorise disruption of an unrelated operator's active applications.

`synapse quickstart-coding` creates a temporary workspace, runs the packaged
two-agent coding demo, removes the temporary workspace after success, and is
successful when it prints:

```text
success: coding fleet demo completed
```

For a generated workspace with editable files and a runnable overlapping-claim
refusal scenario:

```bash
synapse new coding-fleet ./demo-fleet
cd ./demo-fleet
python run_demo.py
```

The generated demo succeeds when it prints `success: coding fleet demo completed`.

`synapse fleet-init [path]` is the one-command version of the whole first-run
sequence for workspace preparation and readiness observations:

```bash
synapse fleet-init            # doctor, ./synapse-fleet scaffold, seat probe, demo smoke
synapse fleet-init --fix      # let the doctor stage repair the default hub and waiter
synapse fleet-init my-fleet --seat claude --seat codex   # plan exactly these seats
```

It runs the real `doctor` (a failing report is a printed remedy, not an abort),
scaffolds a persistent workspace (refused when non-empty unless `--force`),
probes every registered provider CLI without taking a turn, runs the packaged
live overlapping-claim refusal demo (`--no-smoke` to skip), and prints a
next-steps plan — waiter arming, per-provider `worker-session` seat commands,
`git-init`, dashboard — with the workspace's project name filled in. Successful
exit does not certify provider readiness or execution; unavailable seats and
doctor findings remain advisory. Plain `fleet-init` starts no persistent daemon;
`--fix` may activate the doctor-managed services.

## Fastest safe trial path

Use one self-contained path before changing a real checkout:

```bash
python -m pip install synapse-channel
synapse doctor
synapse demo --output ./synapse-golden-demo
```

The demo starts and stops its own local hub, uses a disposable committed Git
repository, proves separate claims and overlapping-claim refusal, denies a
mutation before handoff, permits it after handoff, and writes an observed
verification receipt plus a static dashboard. It needs no persistent hub,
provider CLI, Git hook, MCP host, or A2A bridge. The same exact three-command
block is regression-bound across the README, quick start, and this reference,
and its `synapse demo` command is exercised as a real subprocess.

After that proof passes, use `synapse fleet-init --fix` to prepare a persistent
local workspace, hub, and waiter, then run `synapse git-init --name
trial-agent` inside the real repository before an agent edits it. Optional A2A
interoperability is a follow-on in the [A2A bridge guide](a2a-conformance.md); it is not a
prerequisite for first coordination value.

For the strict hub profile, supply every control that paranoid mode enforces:

```bash
synapse hub --paranoid \
  --db ~/synapse/hub.db \
  --token-file ~/.config/synapse/token \
  --message-auth-key-file ~/.config/synapse/message-auth.keys \
  --require-message-auth \
  --acl-policy ~/.config/synapse/acl.json \
  --require-acl \
  --tls-certfile ~/.config/synapse/tls/server.crt \
  --tls-keyfile ~/.config/synapse/tls/server.key
```

Paranoid hub mode refuses partial configuration: it requires a shared-secret
token, durable event log, per-message authentication, ACL enforcement, and
native TLS. It also requires a metrics bearer token when metrics are enabled,
disables metrics query tokens and the insecure off-loopback override, and prints
the hardening hooks that remain outside the profile. Keep token and HMAC entries
in owner-only files; see [Paranoid mode](paranoid-mode.md) before exposing a hub.

Hub startup constructs and validates its dependency graph before serving.
A refused start releases the checkpoint connection and the CLI-owned stores;
it preserves the journal and checkpoint files for inspection. Python embedding
and component substitution use the same [composition factory](api.md#embedding-a-hub).

The loopback-only `--metrics-query-token-ok` compatibility flag is deprecated,
warns when parsed, and is scheduled for removal in 0.101.0. Send metrics tokens
in the `Authorization: Bearer` header instead; URL credentials can leak into
logs, shell/browser histories, and proxy records.

## Recovery: picking up after a restart

A configured journal and retained feed can recover recorded coordination state
and messages after a terminal disconnect. This does not recover unrecorded
provider context or file edits, and retention, compaction and storage loss still
bound recovery. For an explicit project-wide history view on return:

```bash
synapse relay ./feed.ndjson --project quantum --cursor ./quantum.cursor  # missed messages
synapse board                                                           # the current plan
synapse state --owner quantum                                           # your claims + resume checkpoints
synapse who --project quantum                                           # who is live now
synapse dashboard --port 8765                                           # local read-only HTML/JSON view
```

A lapsed claim retains its declared checkpoint in the state projection; a new
grant can carry that checkpoint. The caller must interpret it and restore its
actual work. A normal release clears the retained task checkpoint.

When planning a session restore, `synapse ledger restore` reads this host's
stricter resource limits from `$XDG_CONFIG_HOME/synapse/restore.json` when
present. A file nested more than 512 JSON levels causes the command to exit
with status 2 before planning. During execution, an unreadable Hub
`/health` response, including JSON above that depth, leaves the ordinary
connection grace period in effect.

`synapse who`, `synapse status`, `synapse state`, and `synapse dashboard` can add
an opt-in observed peer layer with repeatable `--observed-peer HUB=URI`. The peer
URI is pulled through the same multi-hub event-log request path as
`synapse multihub follow`, then folded locally and marked `observed@HUB` wherever
it appears. Observed rows are advisory: they never grant local claims, never
change the local hub's roster, and peer failures render as unreachable peer rows.
Use `--observed-token` for secured peer hubs, `--observed-pin HUB=sha256:<hex>`
to pin a self-signed `wss://` peer's certificate (a pin naming an unfetched hub
is refused), and `--observed-timeout` to bound
each peer pull. When a peer welcome frame carries a usable timestamp,
observed-peer output also carries local-minus-peer clock skew: `who` prints
`skew=+/-Ns`, `status` includes the largest absolute skew, and JSON uses
`clock_skew_seconds` / `observed_max_clock_skew_seconds`.

`synapse dashboard` binds to `127.0.0.1` by default and reads roster, state,
board, and manifest snapshots from the live hub. The state snapshot carries
`dead_letters` — directed chats that reached no live connection, per target
with counts, so a blackhole shows up on the page instead of being discovered
by a human relaying messages. A hub started with a
`dead_letter_escalation_threshold` turns that passive visibility into an active
signal: when a target's undelivered count reaches the threshold, and each further
multiple of it, the hub broadcasts a one-line `dead_letter_escalation` notice to
every connected socket and journals an audit event, so a growing blackhole is
surfaced without polling. It never re-delivers a message — the ledger keeps
counts and names, not bodies — so escalation points a human or an orchestrator at
the blackhole rather than silently re-sending. The default of `0` disables it,
leaving the ledger's visibility unchanged. It serves `/` for the browser
view and `/snapshot.json` for local tooling. The snapshot also includes a derived
`fleet` section for live agents, `-rx` waiters, missing waiters, active and stale
claims, a task-dependency graph from blackboard task edges, branch-conflict candidates
from live git-scoped claims, ready and blocked board tasks, release receipt
notes, and optional A2A task counts. It also carries the live hub's pinning tag —
`hub_version` (the package version) and `config_epoch` (a fingerprint of the hub's
configuration posture) — so a cockpit can badge which hub build and configuration
it is watching and notice a deploy or a config drift; the hub's own `/health`
endpoint reports the same two values. The epoch tracks whether metrics
authentication is enabled, without hashing the metrics token. Rotating that
token leaves the epoch unchanged; enabling or disabling it changes the epoch.
Upgrading a hub that previously hashed a nonempty metrics token changes its
epoch once to the credential-independent representation.
Pass `--a2a-state-file <path>` to
summarise a persisted `synapse a2a-serve --state-file <path>` store in that
section. The task-dependency graph is read-only and does not mutate the
blackboard. Dashboard branch conflicts use the same declared-claim metadata as
`synapse conflicts`; they do not run git or apply `--check-diff` refinement. Use
`--allow-non-loopback` only behind trusted local network controls because the
page exposes agent names, claim scopes, branch names, and task text. Pass
`--dashboard-token <token>` to select the `Authorization: Bearer` credential
for protected pages and feeds. When no token or access file is supplied, Synapse
generates and prints a bearer even on loopback. Packaged Studio pages require
an Authorization header; the built React cockpit shell and assets provide the
separate public bootstrap route before authenticated live reads. Add
`--observed-peer HUB=URI` to include peer-hub rows in the browser and
`/snapshot.json`; those rows stay advisory and are labelled `observed@HUB`.
`--fleet-observed-file EXPORT` with `--fleet-observed-access-file GRANTS`
serves Fleet's export at `/fleet-observed.json` to the principals on the
owner-only observer list, read with the login's own bearer; the same list
decides who is offered the cockpit's Fleet mirror scope, and removing a
principal from it withdraws that scope at its next read
([cockpit](cockpit.md#look-at-the-fleet-mirror)).
The snapshot's risk section also enriches at most 20 ready tasks with at most
three explainable `route-task` candidates and three `resource-bids` candidates
per task. These are the same deterministic local scorers as the CLI, remain
advisory-only, and never claim work, assign owners, reserve capacity, or grant
execution authority.

### The bounded snapshot

`/snapshot.json`, `/studio.json` and the snapshot channel of `/live.ndjson`
carry a bounded document: every task that is not closed (`done` or
`cancelled`) in full, the newest 200 progress notes, the newest 50 release
receipts, and the task graph's nodes of those tasks with every edge that
touches one; an edge keeps its prerequisite's status and whether it is
satisfied, so a dependency on a closed task still reads correctly. A `bounds`
block states exactly what was left out, counted before
anything is cut: `tasks_total`, `tasks_by_status`, `tasks_sent`,
`closed_omitted`, `progress_total`, `progress_sent`, `receipts_total`,
`receipts_sent`, `graph_nodes_total` and `graph_nodes_sent`. The `fleet` and
`risk` sections are computed from the whole board, so their counts do not
change. `/snapshot.json?closed=1` adds the closed tasks; any other `closed`
value is refused with 400. With `--feeds-db`, the journalled progress notes
remain readable as `ledger_progress` events through `/events.json`.

A `scope` narrows `/snapshot.json`, `/studio.json` and the live stream
(`/live.ndjson?scope=…`) to one project: `scope=project:<namespace>`,
`scope=none`, or `scope=all`, the default. A scope is a lens, not an access
boundary: it grants nothing and hides nothing the hub sends this principal.
Membership has one rule per record and is never inferred:

- a task belongs to the project its `project` field names, and a task without
  one belongs to `none`;
- an online agent, its roles and its liveness belong to its name's namespace,
  the part before the first `/`, and a bare name belongs to `none`;
- a claim belongs to its owner's namespace, and also to the scope of the board
  task it names, so a task in scope never looks unclaimed;
- a progress note, and the receipts derived from it, belong to their task's
  scope.

A dashboard started with `--scope-groups FILE` also offers `scope=group:<name>`:
the union of the namespaces one declared group names, by the same rules. Core
keeps no record of groups. The file is the operator's, owner-only JSON:

```json
{"version": 1, "groups": {"ships": ["harbour", "lighthouse"]}}
```

It may declare 1 to 256 groups of 1 to 256 namespaces each. A group or
namespace name has 1 to 256 printable characters and no slash. A namespace may
be in two groups. The start refuses, naming the flag, a file that:

- is not owner-only, or has a second hard link;
- is larger than 64 KiB;
- is not that shape, repeats a key, or holds an empty group or a namespace twice
  in one group.

Without the flag, `scope=group:<name>` is refused with 400 naming it, and a name
the file does not declare is refused too. The `scope` block lists each declared
group in `groups`, with its namespaces and its task and agent counts.
`/capabilities.json` says in `scope_groups` whether this start declares groups.

In a scope, the `fleet`, `risk` and `headline` sections are computed from the
scope's whole board. A `scope` block states the scope and whether it applied,
the scoped and hub-wide counts (`tasks_in_scope`, `tasks_total`,
`tasks_without_project`, `agents_in_scope`, `agents_total`,
`agents_without_namespace`, `claims_in_scope`, `claims_total`), and every
namespace present with its task and agent counts (`namespaces`), and the ids of
the observed peer hubs (`peers`). Any other `scope` value is refused with 400,
and the refusal names the allowed forms. The classic page always shows the
whole hub. The counts are of what the hub sent: a
hub started with `--board-task-cap` sends only part of its board.

A dashboard started with `--observed-peer HUB=URI` also serves each observed
hub as a scope of its own, `scope=peer:<HUB>`, from the log it pulls on every
snapshot. The document has the same shape and holds that hub's folded state
alone, never mixed with the local board:

- the observed board's records are the tasks, the observed claims the active
  claims, and the observed progress notes the progress;
- there are no online agents, because an event log is not a roster; the claim
  owners it saw are listed as `peer.observed_agents`;
- the document says `"advisory": true`, and so does every task and claim row,
  with `observed_from` naming the hub;
- a `peer` block states whether the hub is observed and was reached, its
  `cursor`, `log_end_seq`, `lag`, `clock_skew_seconds`, its count of
  unresolved board conflicts, and the pull's `error`.

A hub id that no `--observed-peer` names, and a hub whose pull failed, give an
empty document whose `peer` block says why; neither shows a row from an
earlier pull. The local A2A bridge state stays out of a peer's document. The
Studio projection of a peer scope (`/studio.json?scope=peer:<HUB>`) also says
`"advisory": true` and carries the `peer` block. A peer scope grants nothing and
carries no write: the hub that owns the work is the only authority for it.

The same `scope` works on the feeds. Six of them keep only the rows of the scope:

| Feed | A row belongs by |
| --- | --- |
| `/events.json` | its `actor`, as the hub words it, or the task its payload names |
| `/receipts.json` | its `actor`, or its `subject` when that is a task |
| `/findings.json` | the identity the hub attested for it (`verified_at_source.by`) |
| `/waits.json` | its task only (its `who` is an owner or a creator) |
| `/attention.json` | its `subject`, when that is a task |
| `/operations.json` | its declarer, the claim holder who declared it, or the task it was declared on; one named operation's chain is shown whole, with `applied: false` |

A task's scope is the `project` field the durable log declared for it, so these
feeds need `--feeds-db`; without it, `/attention.json` keeps its rows and says
so. The scope filters the page the cursor read: `next_cursor` does not change,
and a scoped page can hold fewer rows than `limit`. A row that names neither an
identity nor a task stays in `all` only. Each scoped answer carries a `scope`
block with `applied: true`, `rows_in_page` and `rows_in_scope`; a feed's own
row count (`receipt_count`, `wait_count`) follows its scoped rows. Every other
feed answers a scoped request with its unscoped body and `scope.applied: false`.
A malformed `scope` is refused with 400 on every feed, before the feed is built.
A peer's feeds are not observed: every feed answers `scope=peer:<HUB>` with the
local hub's body, `scope.applied: false` and the reason, so no local row is
shown as the peer's. The live stream's feed channels take the stream's `scope` the same way:
`/live.ndjson?scope=project:<namespace>` carries the scoped events and receipts,
and an operator-actions channel that says it was not scoped.

Every snapshot also carries a `headline` block: the dashboard's counters
(`agents_live`, `claims_active`, `tasks_blocked` with its parts
`tasks_blocked_marked` and `tasks_blocked_waiting`, `tasks_closed`,
`risk_signals_red` and the rest), each computed once on the whole board before
the bound. The cockpit, Studio, the classic page and the Go client read it; the
definitions are in the [cockpit guide's counter glossary](cockpit.md#counter-glossary).

`/snapshot.json` carries a weak `ETag` (`W/"…"`) and answers a matching
`If-None-Match` with `304 Not Modified` and no body, after the same bearer
check as every other read; a request without a valid bearer gets 401, never
304. The tag leaves out the three stamps that change on every fetch without any
change in work: `fleet.generated_at`, `state.generated_at` and each agent's
`state.agents[].last_seen`. A client whose copy differs only in those stamps
therefore gets 304; a client that needs fresh stamps asks without
`If-None-Match`. The live stream applies the same rule to its `unchanged`
heartbeat. Responses keep `Cache-Control: no-store`.

### Dashboard browser principals

For more than one browser identity, use `--dashboard-access-file FILE` instead
of the compatibility `--dashboard-token`. The version-one policy maps a token
file to a display principal, role, and (for write-capable principals) a distinct
hub relay identity:

```json
{
  "version": 1,
  "principals": [
    {"id": "review", "role": "viewer", "token_file": "viewer.token"},
    {
      "id": "ops-a",
      "role": "operator",
      "token_file": "operator.token",
      "operator_name": "operator:studio/ops-a"
    },
    {
      "id": "owner",
      "role": "admin",
      "token_file": "admin.token",
      "operator_name": "operator:studio/owner"
    }
  ]
}
```

Relative token paths resolve beside the policy. On POSIX, the policy and every
token must be owner-readable regular files with no group/world permissions;
symlinks are refused. Each UTF-8 bearer is 32–4096 bytes with no whitespace or
control characters, optionally followed by one newline. The loader caps the
policy at 64 principals and 256 KiB and rejects unknown fields/roles/versions,
duplicate JSON keys, ids, tokens, or relay identities before binding HTTP.

A principal who decides approvals from the cockpit needs a relay identity of
the declarer's project that no agent uses, such as `harbour/approver-alice`.
The hub counts an approval only from an identity of the actor's project that is
not the actor, and the dashboard refuses to relay under a name that is online as
an agent.

```bash
chmod 600 ~/.config/synapse/dashboard-access.json ~/.config/synapse/*.token
synapse dashboard --operator \
  --dashboard-access-file ~/.config/synapse/dashboard-access.json \
  --cockpit-dist clients/cockpit/dist
```

An operator or admin entry requires `--operator`; a viewer-only policy does
not. `--dashboard-access-file` cannot be combined with `--dashboard-token` or
the compatibility `--operator-name`, because each write principal carries its
own attribution. The authenticated `/dashboard-access.json` response contains
only principal id, display role, current capability booleans, operator-arming
state, and the presentation trust boundary. It is `no-store`, varies on
`Authorization`, and contains no token, hash, path, or ACL rule.

Capabilities, not role names, decide which React controls exist. A viewer has
read only; operator and admin receive the same four shipped write
capabilities (`message_send`, `task_declare`, `task_update`, `operation_stop`).
`operation_stop` is not `task_update`. Only an admin can also hold `setup_plan` and `setup_apply`, and
only when the start gives both `--operator` and `--setup-apply` (below): a
change to the dashboard's own host is an administrative act. This document is a presentation
hint only: every POST rechecks the bearer and route server-side. Missing/bad
credentials receive `401`, a known principal without the capability receives
`403`, and unarmed write routes remain `404`. Every write, operator and setup
alike, also needs exactly one `Origin` header, this dashboard's own
(`http://<Host>` or `https://<Host>`), which a browser on the cockpit sends by
itself: a missing, repeated or other site's `Origin` receives `403` and nothing
is relayed. A script that writes must send it too. The hub then applies its own ACL and
durable audit as before. Without an access file, the existing one-token and
generated-bearer profile applies on loopback too; no anonymous live-data access is implied.

### Setup from the dashboard (opt-in)

`--setup-apply` arms setup from the dashboard. Setup is served only when all of
these hold, and otherwise every setup route answers `404` with the first reason
that fails, in this order:

| Reason | What is missing |
| --- | --- |
| `unarmed` | `--setup-apply` |
| `non_loopback` | a loopback bind |
| `compatibility_access` | a `--dashboard-access-file`; the single compatibility bearer never serves setup |
| `access_file_required` | a versioned access file with principals |
| `receipt_store_unavailable` | `--setup-receipts DIR` |

`--setup-apply` needs `--operator`, and `--setup-receipts` needs
`--setup-apply`; the start refuses either alone. `--setup-receipts DIR` names an
existing directory owned by the dashboard's user, mode `0700` or stricter, and
not a symlink, where the setup receipt chain is kept; there is no default, and
the start refuses any other directory with exit 2, naming the flag and no path.
`/capabilities.json` says the decision in `setup`, for example
`{"advertised": false, "reason": "unarmed"}`.

`GET /setup/preflight.json` is read-only and needs `setup_plan`, so an admin's
bearer. It inspects the command line's `local-single-user` profile with the
same inspection as `synapse setup inspect`, against the dashboard's hub, and
returns each of the profile's requirements with its fixed description,
evidence source and remedy, and the status the inspection observed (`pass`,
`warn`, `fail`, or `unavailable` where it gave none), plus `ready` and the
fixed `limits`. It returns nothing the inspection measured: no path, hub
address, identity or process id. An inspection that fails answers `503`.

`POST /setup/plan` takes exactly `{"version": 1, "profile": "local-single-user",
"request_id": "<uuid4>"}` and issues one plan, which a later apply must name
within its time to live (180 seconds). The dashboard inspects and plans the
profile as `synapse setup inspect` and `synapse setup plan` do, and binds its
own plan to that plan by its digest:

- **The plan holds:**
  - `cli_plan_digest`, the command line's plan digest;
  - `configuration_generation`, the digest of that plan's executable and
    platform facts, whose paths stay on the server;
  - each effect's `id`, `disposition` (`planned` or `blocked`), `authority`,
    `disruption`, `reversible` and `process_id` (the running hub's process,
    which a restart names, or `null`).
- **The answer adds:** the plan's id and digest, and a one-use
  `confirmation_nonce`.
- **Not in the plan:** no path, hub address or identity.
- **Blocked effects:** a plan with a `blocked` effect is issued, so the person
  sees what cannot be applied.

The route needs exactly one `Origin` header, this dashboard's own
(`http://<Host>` or `https://<Host>`), besides the bearer and `application/json`.
It answers in this order:

| Answer | When | Receipt |
| --- | --- | --- |
| `404` | setup is not served (the reason is named) | none |
| `403` | the `Origin` is missing, repeated or another site's | none |
| `401`, `415`, `400` | no recognised bearer; not `application/json`; a body that is not exactly the request (its refusal code is named) | none |
| `429` | the operator writes' rate limit is spent | `rate_limited`, `rate_limit` |
| `403` | the bearer lacks `setup_plan` | `denied`, `capability_denied` |
| `503` | the inspection or the plan fails | `refused`, `plan_issue_failed` |
| `409` | the `request_id` was used before | `refused`, `plan_request_reused` |
| `503` | the plan store is full; it clears as plans expire | `refused`, `plan_store_full` |
| `500` | the server's own token factory failed | `refused`, `plan_issue_failed` |
| `200` | the plan is issued | `planned` |

- **Receipts:** every answer from the rate limit on is written to the receipt
  chain before it is given.
- **Refusals before a plan:** their receipts carry no plan id, plan digest or,
  before the inspection, generation (`null`).
- **When the chain cannot be written:** the answer is `503 setup receipt chain
  unavailable`. A plan issued meanwhile is discarded, so it can never be applied.
- **The bodies:** a refusal's body names its reason and nothing else.

`POST /setup/apply` takes exactly `{"version": 1, "request_id": "<the plan's
request id>", "plan_id": "…", "plan_digest": "…", "confirmation_nonce": "…",
"confirm": true}` and needs `setup_apply`. It applies the plan once, through the
same executor as `synapse setup apply`:

- **The plan applied is the plan confirmed.** The dashboard re-inspects the host
  and rebuilds the command line's plan. It takes the plan's one use only when the
  rebuilt plan is still the one the dashboard plan was bound to.
- **The authorisation is built on the server.** It is the command line's
  authorisation for that plan. Its one-use nonce is derived from the
  confirmation nonce, its life is the plan's remaining time (30 to 900 seconds),
  and its restart authority is the plan's hub process id.
- **The browser never sends** an authorisation, a process id or a path.
- **The dashboard protects itself.** Its own process is protected, so a plan
  whose restart would be the dashboard refuses before any effect.

The route admits the caller as `POST /setup/plan` does, and nothing before the
caller is known is recorded. It then answers:

| Answer | When | Receipt |
| --- | --- | --- |
| `400` | the body is not exactly the request (its refusal code is named) | none |
| `429`, `403` | the rate limit is spent; the bearer lacks `setup_apply` | `rate_limited`; `denied`, `capability_denied` |
| `503` | the host cannot be inspected | `refused`, `apply_unavailable` |
| `409` | the host's executables changed since the plan (the plan stays unused) | `drifted`, `plan_drift` |
| `409` | no such plan; the plan expired; it was used; the nonce or request does not match | `refused` `plan_not_found`; `expired` `plan_expired`; `refused` `plan_replayed`; `refused` `plan_mismatch` |
| `409` | the rebuilt plan is not the bound one; the plan has a blocked effect | `drifted`, `plan_drift`; `refused`, `plan_blocked` |
| `200` | the plan has no effect; nothing is run | `already_satisfied` |
| `503` | the receipt chain cannot be written, before any effect | none written |
| `409`, `503` | the executor refused before any effect: the host changed, the authorisation expired, a protected process, or its lock, ledger or platform | `drifted` `plan_drift`; `expired` `plan_expired`; `refused` `unsafe_posture`; `refused` `apply_unavailable` |
| `200` | the executor ran | `applied`, `partial` (`postcondition_unverified` or `partial_effects`) or `refused` (`effect_failed`, recovered) |

An apply that reaches the executor records `authorised` first, then its outcome.
Each effect's `after` comes from a fresh inspection after the apply, never from
the executor's own account. The `200` answers carry the outcome's receipt.
A refusal before the plan's one use names the plan the request named and no
generation.

`GET /setup/receipts.json` reads the setup receipt chain back. Like the
preflight, it needs `setup_plan`, so an admin's bearer:

- **The list:** `{"receipts": [...], "count": n}`, the newest 100 receipts,
  newest first; `count` is how many the chain holds.
- **One receipt:** `?sequence=N` answers `{"receipt": {...}}`, or `404 no setup
  receipt N`. A sequence that is not one positive integer is `400`.
- **An unreadable chain:** `503 setup receipt chain unavailable`.
- **Each receipt** is the chain's own document: its sequence, request, plan,
  principal, capability, profile, generation, time, outcome and reason, each
  effect's unit with its verdict before and after, the package and template
  versions, and the chain's digests. It holds no bearer, nonce, path or command
  output.

The cockpit reads an apply back here before it says the change was applied.

With `--feeds-db <hub.db>` (`--reliability-db` is the same flag's original
name) the dashboard serves thirteen feeds off the **durable event store** —
available when the hub is down, real sequences and timestamps, behind the
configured principal grants as protected dashboard data:

- `/reliability.json` — the same audit-signal report as `synapse
  reliability` (per-owner tallies and finding records anchored to event
  sequences, explicitly "audit signals, not scores"), which the cockpit's
  reliability panel consumes;
- `/events.json?since=SEQ&limit=N` — the raw event-log tail past a
  cursor, in the exact multihub snapshot shape (`events`, `next_cursor`,
  `log_end_seq`, and `journal_instance`, which is always `null` on this
  feed),
  so a polling client can continue through retained rows. Each event of a kind
  the hub knows also carries the hub's words for it: `actor`, the identity its
  writer recorded (empty when the record names none, as for a release), and
  `summary`, one line. They come from `core/event_description.py`, which has an
  entry for every journal kind, and are added after the multihub encoding, so
  the shape peer hubs exchange is unchanged. Persist a cursor only
  after processing its page; this response does not acknowledge consumer work,
  prevent caller duplicates or recover compacted/deleted rows;
  `since=latest` starts at the log's end — the tail shortcut that spares
  a client the full history walk on a large log;
- `/causality.json?seq=N|task=ID&direction=causes|effects` — one
  causality query in the CLI's exact `--json` shape; `task=ID` resolves to
  the task's most recent recorded event, so a client can hop from a log
  row to its causal cone without knowing sequences (an unrecorded task is
  404, not an invented anchor). A `present: false` answer carries a
  `note` naming which absence it is: an event recorded but outside the
  coordination causal graph (chatter carries no causal edges), or no
  event at that sequence at all;
- `/operations.json` — the declared operations as `synapse operation report`
  reads them: newest declaration first, one bounded page at a time (`before`,
  `limit`, at most 200), each with its state, task, declarer and latest
  journalled row; `?operation=ID` returns that operation's whole chain, or
  `present: false` when nothing is recorded under the id. An executor's report
  is never a success without a verification, and custody is "not recorded
  here";
- `/postmortem.json?task=ID` — the same replayable task evidence as
  `synapse postmortem`, projected as JSON for cockpit links. The identifier is
  required and bounded before storage access; a task with no matching events
  returns `present: false` and an empty timeline rather than invented history;
- `/metrics.json` — store-derived log metrics for the cockpit's metrics
  panel: total and per-kind event counts plus the same split over
  trailing hour/day windows, measured against the log's own final
  timestamp (never the wall clock) so the document is deterministic over
  a given log. Honest scope stated in the document itself: these are
  *log* metrics; the live process registry (connection gauges, handler
  timings) is the hub's own `/metrics` endpoint and is deliberately not
  duplicated here.

- `/state-at.json?seq=N` — coordination state (claims + board) reconstructed as of event `seq` by bounded replay, in the live snapshot shape plus `as_of_seq` and `log_end_seq`; deterministic (judged at the bounded event's own timestamp), `seq` clamped into range, presence/roster omitted (not journalled).
- `/merkle-proof.json?seq=N` — an RFC 6962 Merkle inclusion proof for event `seq`, in the same shape `synapse debug merkle` emits, so a cockpit row's verify button can check consistency against the computed stored-log root; authenticating
  that root requires a separately trusted commitment or signed tree head; a `seq` the committed log does not hold returns `{"present": false}` with a note, never a fabricated proof.
- `/health-anomalies.json` — the honest hub-side alert surface: the orphaned, dangling, and stale coordination anomalies the causality graph makes visible, in the same shape `synapse causality health --json` emits, with an `anomaly_count` for a cockpit alerts badge. Fired alerts stay collector-side off `/metrics`; this is only what the durable log can prove.
- `/sessions.json` — the opt-in `session_metric` telemetry the fleet left in the log, in the same shape `synapse participant costs` renders: per-session token counts, cost, latency, and error/abstention rates, with `totals` aggregated across sessions. Every record carries the `seq` of the snapshot it was read from, so a cockpit joins a session's cost straight to its causal cone via `/causality.json`; each record's coordination `task_id` (from the note body) is the same join key `synapse participant costs` reports. A log with no session notes reports empty `sessions` and zeroed `totals`, never a fabricated cost.
- `/findings.json?before=SEQ&limit=N` — the findings the hub recorded from agents' `finding` requests, newest first, from the journalled `finding` events: each row keeps its sequence and time, the statement and subkind, the three honesty axes (`evidence_kind`, `claim_status`, `freshness`), the `lifecycle`, the `evidence_ref`, the provenance (project, actor, session, source event, time) and the re-check record `verified_at_source`. Its `by` and `at` are the identity and time the hub attested on receipt, present on every finding; only `checked_this_session` (and a `freshness` of `verified-at-source`) says the producer re-checked the reference at its source. `limit` is 1 to 200 (default 50); `before` is an exclusive sequence cursor of at least 1, and `next_before` names the next older page or is `null`. `total` counts every finding in the log, without decoding payloads; the page itself is read backwards in sequence windows and stops once full. The cockpit's findings panel reads it.
- `/waits.json` — the pending coordination gates reconstructed from the plan: each non-terminal task blocked on a dependency that has not reached a terminal status, with `who` is waiting (the task's suggested owner, or whoever declared it), `on_what` dependency ids it is blocked on, and `since` when it was declared, plus a `wait_count`. This is the "what is the fleet stuck behind" panel. Transient socket waiters (a client's `-rx` connection) are not journalled and are omitted; this is only the coordination gates the durable plan can prove.
- `/operator-actions.json?since=SEQ&limit=N` — the governed operator-action history reconstructed from `operator_relay` audit events: direction, action, namespace, task, operator, origin/owner hubs, peer or local requester, status, reason, break-glass tag, detail, and real `seq`/`ts` join anchors. Ordinary releases without relay provenance are omitted.
- `/receipts.json?since=SEQ&limit=N` — the universal receipt feed projected from receipt-bearing durable events: release/claim evidence, content-minimized claim and guard denials, delivery receipts, dead-letter escalations, identity-pin reclaim decisions, sandbox run attestations, approval/policy/verification notes, governed operator relays, cross-hub pointers, A2A validation notes, and postmortem notes in one shape (`seq`, `ts`, `receipt_id`, `kind`, `subject`, `actor`, `status`, `summary`, `source_event_kind`, `payload`). Every declared durable `EventKind` has an explicit receipt/non-receipt disposition; ordinary state, chat, memory, and idempotency events remain intentionally omitted rather than being inferred as receipts.

#### Refusal receipt kinds

The refusal receipt kinds use bounded fields and preserve the original event
sequence and timestamp.

| Receipt kind | Subject and actor | Payload |
| --- | --- | --- |
| `claim-set-denial` | Scope digest, with an empty actor | Sorted member SHA-256 digests, scope SHA-256 and a closed reason code |
| `cell-federation-refusal` | Peer-cell SHA-256 and local-cell SHA-256 | `cell_mismatch`, `service_mismatch` or `unclassified` |
| `operation-fail-closed` | Operation-id SHA-256, with an empty actor | `policy_invalidated`, `capacity_refusal` or `unclassified` |

A claim-set digest uses compact key-sorted JSON of each member's recorded task,
paths, worktree and namespace. The digest of the sorted digest list is
independent of the order in which members were requested. Historical claim-set
rows use `unclassified` when they lack a code. Current claim-set codes are
`invalid_attempt`, `invalid_members`, `mixed_owners`, `remote_owner`,
`duplicate_task`, `overlapping_paths`, `claim_quota`, `task_held`,
`scope_conflict` and `claim_refused`. An unavailable digest is omitted
from the payload or shown as an empty subject or actor. The three receipts
exclude raw member fields, cell names, operation ids and free-form reasons.

Without the flag each endpoint answers 404 naming the remedy; an
unreadable store answers 503 rather than an empty document pretending the
log is clean. Its fixed text is
`dashboard feed unavailable; check server diagnostics`; storage and encoding
exception details remain in the dashboard server logs. Failed responses are
not cached, so a later request can observe a repaired store without a server
restart. Authored malformed-query 400 and unknown-causality-task 404 responses
retain their reasons. The events, receipts and operator-actions channels in
`/live.ndjson` use the same fixed storage-failure detail.
`--federation-store <federation.json>` adds
`/federation.json` — the imported peerings with provenance and the bundle
fingerprints operators compared in the exchange ceremony; namespace
outcomes are hub-runtime state no durable store carries, so that section
ships empty with the reason stated. The cockpit single-page app the package
carries is served read-only under `/cockpit/`, and the root `/` opens it;
`--cockpit-dist <dir>` serves another build instead (paths escaping the
directory or with unrecognised suffixes are refused). A generated bearer is
written owner-only under `$XDG_STATE_HOME/synapse/dashboard/` and only its path
is printed.

`--allowances-store <ledger.sqlite3>` selects the owner-local entitlement ledger
for `GET /allowances.json?days=7` or `?days=30` (default 30). Without the flag,
the normal `$XDG_STATE_HOME/synapse-channel/entitlements/ledger.sqlite3` is read.
Only an operator or admin bearer with read capability on a loopback bind can
read this route. Viewer and open-read access are refused. The read creates no
ledger; missing evidence is empty, while unavailable or oversized evidence
returns HTTP 503. The cockpit's **Usage allowances** panel charts effective
history, reset markers, current headroom by account lapse and verified seat
sign-ins. Stale or unknown quotas have no numeric current value. See
[private usage allowances](cockpit.md#private-usage-allowances).

The start names each optional surface it does not serve, one line per missing
flag (`not served without --feeds-db: reliability, events, …`).
`/capabilities.json`, read-gated like every feed, says the same to a client:
`surfaces` lists every optional surface with its `name`, `path`, `flag` and
whether this start serves it (`configured`), and `configured` and `total` count
them; `setup` says whether this start serves setup and, if not, why (see "Setup
from the dashboard"). A surface asked for without its store answers `404` with
`<name> feed not configured; start the dashboard with <flag>`. The list, that
answer and the start's lines come from one table, so they cannot disagree. The
cockpit's setup assistant shows the list under "What this dashboard serves".

**Operator write-path (opt-in).** `--operator` arms these write routes so the
cockpit can act on the fleet rather than only observe it:

- `POST /message` `{"to": "<name|group|all>", "text": "..."}` — relay one chat
  message to the fleet.
- `POST /message/respond` `{"message_seq": <n>, "to": "...", "status": "...",
  "note": "..."?}` — answer one durable chat message with a semantic response
  (`acknowledged`, `in_progress`, `needs_input`, `declined` or `completed`).
- `POST /task` `{"id": "...", "title": "...", "depends_on": ["..."]?}` — declare
  a board task.
- `POST /task/update` `{"id": "...", "status": "..."?, "note": "..."?}` — change
  a task's status and/or append a progress note (at least one of the two).
- `POST /approval/decide` `{"operation_id": "...", "intent_sha256": "...",
  "decision": "approved" | "rejected", "reason": "..."}` — record an approval
  decision on an operation's intent (it needs `--feeds-db`; see "Approval
  decisions" below).
- `POST /operation/stop` `{"scope": "...", "reason": "...", "idem_key": "..."}`
  — stop one scope. The body is the same frame the socket journals
  (`installation`, `project:<namespace>`, `effect:<kind>` or
  `operation:<id>`). It needs the `operation_stop` capability, not
  `task_update`. See "Operation stops from the dashboard" below.

The write-path is **off by default** — without the flag every route answers 404,
indistinguishable from an unknown path, and the dashboard stays a pure observer.
When armed, a write still requires a recognised dashboard bearer and exact
route capability, and uses either the compatibility identity
`operator:<name>` (`--operator-name`) or its access-file principal identity,
never impersonating an agent. Ordinary writes are rate-limited. A stop is not:
it keeps a reserved lane and is never refused because that window is full.
The relay reimplements neither authorisation nor
auditing: the hub applies its own ACL to the relayed frame and records it in the
durable log, so every operator action is authorised at the hub and shows up in
replay, `/state-at`, and the signal stream like any other frame. The response is
JSON — `200` when the hub delivered, dead-lettered, applied or recorded it, `403`
when the ACL refuses it, `409` when the blackboard refuses the task on its own
terms (unknown id, empty title, dependency cycle, unknown status) or the hub
refuses the note, `503` when the hub is unreachable, and `504` with
`"status": "unconfirmed"` when no answer came in time or the connection closed
during the write. After a `504` the hub may have recorded the write, so check
before you repeat it.

A write waits at least 10 seconds for its answer, or for `--response-timeout` when
that is longer. Every relay connects under the same relay identity, so the hub may
still hold the previous relay's socket when a write repeats at once; the relay
retries that exact name conflict within `--ready-timeout` instead of answering
`503`.

**Approval decisions.** `POST /approval/decide` records the note that
`synapse approval decide` records, a progress note of kind `approval` on
`sha256:<digest>`, under the principal's relay identity; it needs the
`task_update` capability. The body is exactly the four fields above, and any
other field, an identity among them, is a `400`. A reason over 4096 UTF-8 bytes
is a `400` too, never trimmed. Before anything is relayed, the dashboard refuses:

| Answer | When |
| --- | --- |
| `404` | the start has no `--feeds-db`, or the operation has no declaration in the store |
| `409` | the body's digest, the declaration's digest and the digest recomputed from the kept intent are not all equal |
| `409` | the relay identity is the intent's actor, or is not of the actor's project (the part before the first `/`); so the compatibility identity `operator:<name>` never approves |
| `409` | the relay identity is online as an agent |
| `503` | the event store or the hub's roster cannot be read |

These refusals are JSON documents with `"status": "refused"` and the reason in
`detail`. A relayed decision answers `200` with `"status": "recorded"`. The hub
judges an approval only when an attempt is asked, so the answer never says that
an attempt may run. A `409` with `"status": "rejected"` carries the hub's own
refusal, such as its verdict gate's.

**Operation stops from the dashboard.** `POST /operation/stop` relays the
frame `synapse operation stop` sends. The dashboard capability is
`operation_stop`. `task_update` does not grant the route, and the route does
not grant `task_update`. The hub's `operation-stop` grant stays the authority:
without it the access gate refuses the frame and the dashboard answers `403`.
The body is exactly `scope`, `reason` and `idem_key`. A malformed field is a
`400` naming it, before anything is relayed. A recorded stop or a repeat of a
stopped scope answers `200` with `"status": "recorded"`, the hub's `answer`
(`stop_recorded` or `already_stopped`) and `replayed`. The shared write window
does not apply to this route.

**Public status-page posture:** the dashboard is read-only by default —
every endpoint answers `GET` only unless `--operator` is set (above), and
GET feeds do not submit hub mutations. Some storage builders open the normal
`EventStore`, which can initialise or migrate schema, restrict file permissions,
and create SQLite coordination sidecars; this is not a filesystem-pure reader.
For a deliberate status deployment, expose
the dashboard deliberately with `--allow-non-loopback`, set
`--dashboard-token` (or accept the generated one), and point it at a
store copy with `--feeds-db` if you want it serving with the hub down.
What limits a *public* page is the data, not the verbs: the snapshot and
feeds carry agent names, task ids, and message subjects, so publish them
only where that operational metadata is fine to show. Every response also
carries browser-hardening headers (`X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, and a same-origin
`Content-Security-Policy`), so the page cannot be framed and pulls no remote
resources.

## Rehearse a hybrid identity on Linux

Use a private scratch parent outside a repository, hub or identity store.
Prefer a private tmpfs. Generation requires cryptography with ML-DSA and
OpenSSL 3.5 or later. Run the three commands in order, checking the result
of each before continuing.

```sh
scratch=$(mktemp -d /dev/shm/synapse.XXXXXXXX)
dir="$scratch/dry-run-example"
synapse identity keygen --hybrid --dry-run --role root --epoch 1 --out "$dir"
synapse identity bundle-digest "$dir/bundle.json"
synapse identity destroy-dry-run "$dir"
```

Use a new `dry-run-*` directory and an epoch from 1 through 9007199254740991.
The first two commands print the same public identifiers. The last writes
`$dir.unlinked.json` beside the directory. On refusal, read the diagnostic
and check the path before retrying. See the [identity guide](identity-and-acl.md#hybrid-key-rehearsal)
for custody and recovery.

## Identities and groups

An identity is a name; when several agents share a project they use composite
names `<project>/<agent>`, e.g. `quantum/worker-build` and `quantum/worker-review`.
A `target` is then a name, a comma list, a **group glob** (`quantum/*` for every
agent on the project, `quantum/worker-*` for one role), or `all`. `synapse send`
also accepts `--target` more than once and delivers to every value, so
`--target quantum/worker-build --target quantum/worker-review` reaches both seats.
`all` broadcasts only as the whole target; `send` refuses `all` beside any
other recipient, whether in one comma list or across repeated flags.
List who is live:

```bash
synapse who                       # agents online, with -rx waiter sidecars counted apart
synapse who --project quantum     # only quantum/... instances
synapse who --observed-peer east=ws://127.0.0.1:8877  # add advisory peer owners
synapse who --hub laptop          # a message peer's roster, seats named seat@laptop
synapse who --name quantum/worker-review --me  # this identity plus its -rx waiter status
syn who --me                      # same check using the resolved syn identity
syn reap                          # list this identity's shell-hook waiter pidfile
syn reap --pid 1234               # clean up only that verified identity waiter PID
syn reap --stale                  # reap all verified waiters whose owner shell is dead
syn reap --stale --dry-run        # report the sweep verdicts without acting
syn locks                         # list this project's leases, scopes, ages, and release commands
syn ask <target> <message>        # send, require an online recipient, and wait for replies
syn inbox                         # exact resolved identity, with its own cursor
syn inbox --project-wide          # explicit project-wide feed and project cursor
syn inbox --name PROJ/name        # one exact address, with its own cursor
syn inbox --as PROJ/coordinator   # also drain a role name, under its own cursor (repeatable)
syn commit <paths> -m <message>   # hold the project git lease and commit only those paths
synapse send --target quantum/* "rebasing main now"   # the whole project team
```

Bare `synapse who` opens its short-lived query connection under the literal
default name `USER`; it does not infer a name from `$USER`, `$SYN_PROJECT`,
`$SYN_IDENTITY`, or the working directory. If another live socket or a machine-
identity pin already owns `USER`, choose a fresh, project-scoped query name with
`synapse who --name <project>/<query-name>`. The `syn who` ergonomic wrapper is
different: it resolves the project from an explicit `--project`, then
`$SYN_PROJECT`, then the repository/working-directory name; an agreeing
`$SYN_PROJECT` and `$SYN_IDENTITY` pair supplies the exact session identity. The
Git root probe has a two-second limit. A failed or timed-out probe uses the
working-directory name when no other project is set. The wrapper
passes that result to `synapse who --name ...`, which avoids the shared `USER`
name. For `--me`, pass the identity whose presence and waiter you intend to
inspect; the command itself connects as `<name>-who`, so it does not create the
subject presence it reports.

Three options before the verb name another identity for one call:
`syn --project PROJECT --id ID --type TYPE who --me` acts as `PROJECT/TYPE-ID`.
Without `--type` the type is `claude`; without `--id` the identity is the bare
project.

On an open hub, `synapse who --name observer/query --project demo` lists
`demo` and its seats, including their waiters. It leaves out `demo-extra` and
the observer. This project filter also works when the CLI cannot store local
data. The hub still decides whether to accept the connection.

`synapse who --me` queries as `<name>-who`, then reports `<name>` and
`<name>-rx`, so the check does not create the presence it describes. It keeps the
output honest: presence is not a wake loop, and a missing `-rx` waiter means
directed messages will not wake that terminal promptly.

`synapse who` counts presence holders apart: a connected name that declared the
wake capability `passive` and is not a waiter sidecar (a `synapse listen`, such as
a `synapse-presence@` unit) is listed under "Presence holders", never as an agent,
never marked deaf and never "Unarmed". `synapse doctor`'s `deaf-agents` check
leaves them out by the same fact; against a hub that reports no capabilities it
falls back to names ending in `-presence`, and its detail says so.

`synapse wait --directed-only` suppresses *routine* broadcasts: it wakes on messages
that name you (or a group you are in), but still wakes on a **priority broadcast**
(`synapse send --priority`) and on any message from **`CEO`** — so an `all` that
genuinely matters reaches a quiet waiter promptly while peer chatter is left for the
next `synapse relay`/inbox read. Use `--priority` sparingly, for announcements that
must reach everyone immediately.

### `synapse lock`

`synapse lock` acquires a finite hub lease before starting its command. The hub
grants one live lease per id, so participating contenders wait while that lease
remains live. The command uses the host's executable search and inherits the
caller's standard input, output and error streams.

```bash
synapse lock quantum:git -- git push          # acquire quantum:git before pushing
synapse lock quantum:git --wait-timeout 0 -- git push   # fail fast if someone holds it
synapse lock quantum:git --release-timeout 10 -- git push  # allow 10s per confirmation exchange (slow links)
```

After an exchange the lock client closes that connection normally. It waits
up to 250 milliseconds for the peer to reply, then aborts that socket. An
earlier lease deadline still applies. A normal close cannot confirm a
missing answer. The supervisor starts stopping the command as soon as it
learns of a loss or an uncertain result, before waiting for the socket
to close. Each interval starts with the attempt, so time spent waiting for
an answer or closing the connection counts toward the next tick. If the
first interval has passed but the lease still leaves time to stop, the client
asks once before starting the command. It checks ownership if the hub offers
that option. Otherwise it asks the hub to renew the original lease. Only a
positive answer with time left permits launch. A refusal returns 1. An
uncertain answer or too little time returns 3. Neither starts the command.

A lock is a named mutex keyed by its id: `quantum:git` and `physics:git` are
independent, so one repo's push-lock does not contend with another's. The client
disconnects after acquisition so the command's Git hooks can use the same authenticated
identity. While the command runs, brief owner connections check the original
lease at intervals of up to five seconds. Each connection normally renews it.
Renewal retains the epoch, scope, lifecycle, checkpoint and Git context.
An expired, handed-off, released or replaced claim stops the command. The
client never reacquires lost ownership. Git profiles wait for a retiring
same-name socket within their registration budget, without takeover.
Acquisition refuses an existing claim even for the same identity. A waiting
contender disconnects between attempts so the running command can renew and
release using that name. Ordinary child claim renewals remain supported.

**Optional checks between renewals.** An operator can start the owning hub
with `synapse hub --enable-lock-checks`. The option is off by default. When
the hub offers `lock_check_v1` and the lease exceeds 60 seconds, a current
client checks ownership at least every five seconds under normal scheduling.
It renews at one third of the term, measured from the start of the last
confirmed grant request. For example, on a one-hour lease the first renewal
is due at 20 minutes. A client crash can therefore leave roughly 40 to 60
minutes on that lease. Offline release and a late renewal can shorten this
interval. A check never moves the local stop deadline. If renewal falls
between two checks, the next check keeps its slot. For a 66-second term,
a renewal at 22 seconds is followed by a check at 25 seconds.

The check travels on the state request that already confirms the connection's
name. Only that socket receives the answer. The hub checks the current session,
owner, original epoch or its continuity anchor, unexpired lease, local authority,
protected custody and the original path permissions. It issues no new grant,
broadcast or journal entry for the question. Presence updates and independent
expiry processing continue. Hubs using per-message authentication, a federation
bundle or incomplete journal recovery withhold the offer. A lease of at most
60 seconds, an older client or an initial welcome without this offer keeps the
usual renewal cadence.

A claim whose verdict does not arrive is repeated as the same request, once even
with `--wait-timeout 0`, so the hub returns its original verdict instead of refusing
the lease it already granted to this caller. A grant recovered that way starts the
command only after a renewal confirms that the lease still exists; otherwise the lock
reports the reason and starts nothing. If no verdict arrives at all, because the hub
stays silent, closes the connection or does not accept the next one, the lock returns
`3`, starts nothing, and prints the command that frees the lease the hub may hold. A
hub that closes because the claim exceeds its size limit never read it, so that is a
refusal and returns `1`.

A hub must advertise fenced renewal support in its welcome; older hubs are refused
before acquisition or command launch. Connect directly to the hub owning the agent's
namespace: supervised leases are refused before cross-hub forwarding. The hub
must answer state queries for binding and continuity checks.
A restarted or replaced hub changes the renewal
session: the command stops and cleanup remains unknown without mutating restored
claims. An explicit check or renewal refusal returns `1`. Once checks are in
use, withdrawal of the offer, a missing answer or a malformed answer stops
the command with `3`. The client never switches to a fresh claim or retries
an unanswered check as a renewal.

A connection that the hub does not accept, for example on an overloaded host,
does not stop the command at once. Nothing was sent, and a hub that keeps its journal
gives the lock to nobody else before the last confirmed lease ends, so the connection is
tried again until the deadline of that lease. The first connection to a restarted hub
stops the command, so a hub without a journal should not guard a critical lock. A
check or renewal that was sent and stays without a clear answer is never
repeated. An explicit name conflict means the hub refused the connection
before binding it, even on an open hub that sent a welcome on connect.

The stop line on stderr names the cause in parentheses: the hub
refused the check or renewal, restarted or is not the
hub that granted the lease, sent no answer, sent an answer that did not continue the
lease, gave no answer before the lease deadline, or the deadline passed before a
renewal could start (this process was delayed, for example by a paused or overloaded
host). At the deadline it also counts the connections that the hub did not accept since
the last renewal. The owned command is stopped and joined before release. Renewal
and cleanup remain bound to the original hub, session and continuous ownership anchor, ignoring unrelated
or corrupted epoch-cache entries. A child's ordinary renewal can advance the
fencing epoch; teardown reads a correlated authoritative snapshot and accepts
that epoch only when the same owner and scope retain the original ownership
anchor. Release, expiry, handoff or scope change breaks that continuity. Each renewal has a deadline reserving five seconds
for subprocess termination before the last confirmed lease expires.

With the default POSIX signal disposition, sending `SIGTERM` to `synapse lock`
stops the supervised command. The client waits for the direct child and
attempts a bounded release of any confirmed lease before terminating by the
same signal. Repeated requests do not interrupt this cleanup. Allow time
for the five-second grace period and release confirmation before escalating.
An ignored `SIGTERM` or an embedding application's handler stays in effect.
When interrupted during acquisition, the client uses the remaining reply
polls to learn of a grant and release it without starting the command.
If no reply arrives, the client reports the uncertain outcome. The lease
may remain until expiry. Abrupt death such as `SIGKILL` cannot run cleanup.

On POSIX, termination covers the command's new process group, including descendants
remaining in that group. Windows termination covers the direct child. Descendants
that escape the POSIX group, Windows descendants, scheduler stalls, irreversible
external effects and nonparticipating writers require resource-side fencing or an
isolated executor; this lease supervisor does not provide OS isolation. On child
exit the client attempts a bounded release. A claim that no commit or merge
will auto-release — a `git-claim --auto-release-on manual` — is dropped by its owner
with `synapse release <task> --name <owner>`.

If the wrapped executable or its interpreter cannot be found, `lock` reports
the launch error on stderr and returns `127`. Other OS execution refusals, such
as permission denial or an invalid executable format, return `126`. The acquired
claim follows the same bounded release confirmation as a completed command.
Arguments are passed directly without shell expansion. A nonzero child exit
status is preserved. After a successful child, `lock` returns `0` only for a
confirmed release, `1` for an explicit release refusal, or `3` when cleanup is
unconfirmed. This replaces the earlier behaviour that silently returned the
child's `0` even when the lease remained held. Cleanup failures are reported
on stderr together with the original child status.
If the fresh client profile cannot be loaded after the command finishes, cleanup
is reported as unknown and the original nonzero child status is still preserved.

After the grant, `lock` closes its acquisition connection. Short-lived owner
connections preserve the live claim while letting Git hooks use the same identity. After the command, `lock` reconnects
as that owner using a fresh client profile and waits boundedly for release
confirmation. The fresh profile reads an epoch persisted by a same-identity
child renewal under the connected hub, instead of reusing the parent's stale
in-memory epoch. If no stored epoch is available, it uses the actual original
grant. Server ownership and fencing checks still apply; a refused epoch is
never guessed, incremented, or retried with a different value.

Each cleanup dispatches at most one keyed release. A lost reply may be recovered
by reading the exact durable operation; lease absence alone is not confirmation.
Interrupted cleanup retains the original operation and resumes with a read-only
confirmation query, including when interruption occurs during dispatch.
An unknown outcome prints its operation key, request digest, and a
`synapse release --confirm-only ...` recovery command. Preserve that output and
run the read-only command; do not send another release to discover the result.
The hub records every release it refuses in its log as one line, `Release
refused for '<sender>' on task '<task>' (operation '<key>'): '<reason>'`; a
legacy release without a key shows `operation None`. Search the hub log for the
printed operation key to tell a refused release from one that never arrived.
The recovery command uses the existing authentication profile. A hub URI with
user information, query parameters or a fragment is omitted from diagnostics;
restore it privately in `SYNAPSE_URI` before running the printed recovery command.
Legacy hubs without exact reply binding cannot provide this
guarantee and may return an unknown result. A reconnect failure leaves the claim
visible until its TTL. Readiness and release timeouts must be finite, positive,
and at most 300 seconds; an invalid timeout returns `2` before acquisition.
On cancellation, the command is terminated and reaped before release. On POSIX
the command is signalled and given a grace period of up to five seconds before
forced termination, and descendants remaining in its process group are terminated
as well. On Windows the direct child is terminated in one step, because that
termination cannot be ignored, and then reaped. Shutdown that also cancels
cleanup work forces termination immediately. Processes that deliberately leave
the group require their own lifecycle control.

Receipt files must contain a JSON object with matching task and owner fields
when supplied. Receipt freshness must be a finite number; JSON booleans,
NaN, infinities and values outside the supported numeric range are rejected
when used. An explicit `--freshness-seconds` overrides receipt freshness and
must also be finite. An invalid receipt leaves the claim held.

An addressed hub error, such as an ACL refusal, reports the hub's reason and
returns failure. Lock retries apply to claim contention; a hub error terminates
the attempt without running the command. Cleanup releases only a claim whose
grant was confirmed.

### Confirming a release

A timeout means the CLI did not confirm the result. Lock never starts the
wrapped command without a confirmed grant. Manual `release` returns `0` only
for a matching keyed grant with a valid receipt or an exact durable confirmation;
`1` means invalid local input, failed admission before sending, or an explicit
hub refusal. Response loss, connection loss after sending, and unconfirmed
post-send legacy replies return **`3` (outcome unknown)**. Lease absence is not proof that
this particular release committed. No receipt is fabricated for an older hub.
An unrelated generic error is not a release verdict: ingress refusals carry the
release key/task, while dedicated release denials and idempotency conflicts
retain their explicit refusal meaning. Uncorrelated legacy errors stay unknown.

`--reply-timeout` bounds each complete send/reply exchange, including a blocked
send: default 30 seconds, finite and greater than zero, at most 300. After one
unanswered release, the CLI makes one read-only confirmation query. That read
sees a receipt only once the hub has kept it. A budget that ends before the
keep reports the outcome unknown; it is not proof that the receipt is absent.
The CLI never automatically repeats the mutation. A remaining unknown result prints its
unique operation key, semantic SHA-256 digest, and exact recovery command:

```bash
synapse release BUILD --name api-dev --confirm-only \
  --idem-key ORIGINAL_KEY --request-digest ORIGINAL_SHA256
```

Retain that key/digest pair and use the original identity and hub. For secured
hubs, supply the usual private `--token-file`; recovery output never copies a
token. `--confirm-only` accepts no receipt fields and sends no release. A caller
may provide a unique `--idem-key` on the original release; otherwise one is
generated. Do not reuse a key for a later claim incarnation or changed evidence.
Confirmation proves the historical operation and receipt, not that a later
claim is absent, that work is authorized, or that evidence is sufficient.

The hub must support the optional release-confirmation extension and retain the
operation journal for read-only recovery. A missing/pruned record, an in-memory
cache alone, a mismatched digest, or corrupt transaction witnesses remain unknown.
An older hub that ignores the extension cannot admit a fresh release;
read-only recovery of a previously sent operation remains unknown. The non-blocking
`git-release` hook and the `lock` child-exit contract keep their existing behaviour.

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

Add receipt fields when the release is also the closeout record. The hub echoes
the receipt on `release_granted`; if any evidence field is present, it records the
same receipt as an `assessment` progress note on the board, whose text starts with
`release receipt:`. That note, and only that note, is a release receipt to the
dashboard (`fleet.receipts`) and its security posture; an ordinary `assessment`
note is not. Use `--receipt-json`
when another tool should consume the hub-confirmed receipt:

```bash
synapse release BUILD --name api-dev \
  --evidence "pytest tests/test_feature.py -q: passed" \
  --evidence "mypy src/synapse_channel/feature.py: passed" \
  --changed-file src/synapse_channel/feature.py \
  --generated-artifact docs/_generated/capability_manifest.json \
  --artifact coverage.xml \
  --approval "reviewed-by=owner" \
  --known-failure "none" \
  --confidence medium \
  --freshness-seconds 60 \
  --receipt-json
```

The receipt records the releasing owner's submitted evidence; it does not certify
that the evidence is complete or sufficient. It also includes advisory
`epistemic_status` and `epistemic_reasons` fields derived from the submitted
evidence, known failures, and `--freshness-seconds`: fresh positive evidence is
`unverified`, positive evidence without freshness is `needs_freshness`, old
positive evidence is `stale`, declared known failures are `degraded`, and no
positive evidence is `unsupported`. The observed `verify-release` path may set
`supported` after it executes the declared checks and produces their evidence;
the label remains advisory and is not a signature-verification result.

Use `synapse verify-release` when the closeout record must include observed
command execution instead of hand-written evidence. The command runs each
declared `--run` argv, records exit codes plus stdout/stderr SHA-256 digests,
hashes named `--artifact` files, captures Git `HEAD`, tree, and changed files,
and writes receipt JSON consumable by `synapse release --receipt`:

```bash
synapse verify-release BUILD --name api-dev \
  --run ".venv/bin/python -m pytest tests/test_feature.py -q" \
  --run ".venv/bin/python -m mypy --strict src/synapse_channel/feature.py" \
  --artifact coverage.xml \
  --merkle-db ~/synapse/hub.db \
  --output verified-release.json

synapse release BUILD --name api-dev \
  --receipt verified-release.json \
  --receipt-json
```

`--merkle-db` additionally commits the coordination log's RFC 6962 Merkle root
into the receipt, binding the release to the exact coordination history behind
it. Because the log is append-only, anyone can later re-verify the commitment —
`synapse policy-check --merkle-db` recomputes the committed log prefix and adds
a `merkle_commitment` decision that fails when that prefix was rewritten,
truncated, or renumbered since the receipt (and passes as the log grows):

```bash
synapse policy-check BUILD --policy ./policy.json \
  --receipt-json verified-release.json \
  --merkle-db ~/synapse/hub.db          # re-verify the committed log prefix
```

The bare commitment lets a verifier holding the receipt and current log check
that committed prefix; it cannot prove who attested it, persist an independent
tree head, or detect a rollback when the retained receipt is absent.
`--signing-key` closes that gap: `synapse merkle keygen` creates the hub
deployment's Ed25519 receipt-signing keypair (private key `0600`, public half in
a distributable `PATH.pub`), `verify-release --signing-key` signs the commitment
into `verification.merkle_signature`, and `policy-check --trusted-signing-key`
(repeatable, one `.pub` per trusted hub) adds a `merkle_signature` decision. A
verifier holding only the receipt and the `.pub` file — no access to the live
log — learns which hub attested that exact log state; a tampered root, an
untrusted or transplanted key, and a signature with no commitment to cover all
fail, and only a receipt with no signature at all reads `not_applicable`.

The commitment signature covers the log root alone, so `verify-release
--signing-key` also signs the whole receipt into `verification.body_signature`,
and `policy-check --trusted-signing-key` always adds a `receipt_signature`
decision, whatever the policy names. A receipt whose task, owner, commands,
files, head or commitment changed after signing fails it, and so does a receipt
carrying another receipt's signatures. A receipt signed by an earlier release
over its commitment only reads `legacy`: a failure under `--enforce`, a warning
otherwise. `policy-check` refuses a receipt file that repeats a key or holds
`NaN` or `Infinity` before evaluating any rule. The signed bytes follow the
profile `synapse.release-receipt.body.v1`: a domain prefix, then the receipt
without its two signatures as JSON with sorted keys, compact separators and
non-ASCII characters kept, encoded as UTF-8. Floats use Python's shortest
round-trip form, which a verifier in another language must reproduce
(`tests/fixtures/release_receipt_body_v1.json` pins one receipt, its bytes and
its signature):

To bind the receipt content itself into the hub's append-only coordination log
(so an auditor can prove when and under which task the receipt was recorded,
and reject a receipt bound to a different task or altered after recording),
pass `--uri` (online hub recording via `release_receipt_record`) or
`--merkle-db` together with `--bind-log` (offline local store recording) to
`synapse verify-release`. `--uri` and `--merkle-db` are mutually exclusive, and
`--merkle-db` without `--bind-log` remains strictly read-only. Either binding
path computes the domain-separated SHA-256 content digest under
`synapse.release-receipt.content.v1` (excluding `verification.merkle`,
`verification.merkle_signature`, `verification.body_signature`, and
`verification.log_binding`, pinned by
`tests/fixtures/release_receipt_content_v1.json`), records a
`release_receipt_binding` event atomically into the journal, and writes
`verification.log_binding` (sequence, content digest, task id, owner,
idempotency key, and RFC 6962 inclusion proof) alongside `verification.merkle`
before signing `verification.body_signature`.

The online client supplies an `idem_key`. The hub rejects a missing or empty
key with `release_receipt_idem_key_required` before charging the recording
quota. If the journal cannot confirm the write, the recorder receives
`release_receipt_unavailable`. A caller that supplies the same key and
request receives the original proof even after a hub restart. Reusing
the key for a different digest returns `idempotency_conflict`.
Each `verify-release` invocation generates a new key. Check the journal
before repeating a command whose outcome is uncertain.

Without `--merkle-db`, `synapse policy-check` verifies an embedded
`verification.log_binding` offline. If the receipt lacks a binding, the
offline report omits the `receipt_log_binding` decision.

With `--merkle-db`, the report lists `merkle_commitment` followed by
`receipt_log_binding`. The command checks the binding against the journal
event. A matching commitment alone can pass while the binding is missing.
In that case the binding status is `unbound` and the rule warns in advisory
mode or fails with `--enforce`. Use `--db-key-file` for an encrypted store.

```bash
synapse merkle keygen ~/synapse/hub-receipt.key       # once per hub deployment

synapse verify-release BUILD --name api-dev \
  --run ".venv/bin/python -m pytest -q" \
  --uri ws://127.0.0.1:8765 \
  --signing-key ~/synapse/hub-receipt.key \
  --output verified-release.json

synapse policy-check BUILD --policy ./policy.json \
  --receipt-json verified-release.json \
  --merkle-db ~/synapse/hub.db \
  --trusted-signing-key ~/synapse/hub-receipt.key.pub
```

The generated receipt is still advisory coordination evidence. A `supported`
`epistemic_status` means `verify-release` executed the declared checks and they
did not report a failure; it does not mean Synapse independently established
correctness, reviewed the commands, or proved the artifacts sufficient. When
`--trusted-signing-key` is supplied,
`policy-check` also emits a closed `evidence_verdict` object. A passing historical
receipt is `VALID_LEGACY`, never AEF `VALID`; malformed, unknown-key, and invalid-
signature outcomes remain distinct. The verifier never derives this verdict
from caller-supplied `epistemic_status`.

`synapse git-claim` accepts the task id either positionally (`synapse git-claim
TASK-1 --paths src`) or as a named field (`synapse git-claim --task-id TASK-1
--paths src`) for generated argv. Use one form, not both. `synapse git-release`
is hook-invoked and does not take a task id. It exits 0 when the release ran,
1 when git fails before the hub is contacted, and 69 when the hub cannot be
reached, including a name conflict that outlasts the registration budget, or when it
does not answer. Exit 69 warns on standard error that claims of that name may
stay held, names the paths this commit changed, and prints
`synapse release <task> --name <you>`.
The installed hook keeps `|| true`, so that result does not fail the commit.
When a manual drop is needed, use `synapse release <task> --name <owner>`.

Use `synapse git-claim suggest --intent "delivery receipts" --limit 5`
to [preview paths](git-claims.md#preview-claim-paths) in the current
directory. Each result matches its own path or module. Use `--json` for
scores and matched words or `--draft` for a command to review. A preview
does not acquire a claim. The task ID `suggest` without `--intent` follows
the ordinary claim flow.

`synapse claim-parse --from-text "fix the parser" --provider ollama-api
--model gemma3:1b --name PROJECT/agent` asks the explicitly selected provider
to draft a structured claim and prints the exact `synapse git-claim` command
for operator review. Add `--json` for a machine-readable proposal. This command
does not contact the hub or submit a claim. The provider can still consume its
configured credits and retain its own tool and filesystem permissions; use an
isolated provider profile when those effects matter.

`synapse git-claim` also accepts semantic selector flags for the same local
resolver exposed by `tools/semantic_claims.py`: `--module`, `--symbol`, `--api`,
`--source`, `--test`, `--generated`, and `--migration`. The command resolves the
selectors against the local git root, merges the derived source/test/generated
paths with any explicit `--paths`, and sends only canonical path scopes to the
hub. Symbol and API selectors use a synthetic descendant below their source;
other selectors and companion paths stay whole-file.

With the optional `semantic` extra, `--diff-base main` maps tracked working-tree
changes to the smallest named declaration in Python, JavaScript/JSX,
TypeScript/TSX, Rust, Go, Java, C#, or Ruby. Add `--diff-head HEAD` for a committed comparison
and repeat `--diff-path src/pkg` to filter it. Every incomplete mapping widens to
the whole file. `python tools/semantic_diff_claims.py --base main --claim-args`
exposes the same diff-only planning surface. Add `--semantic-evidence-json
semantic-evidence.json` to either selector or diff claims to write receipt-ready
local evidence; no parser download or hub-side Git access occurs.
The local Git evidence boundary is non-interactive and bounded to ten seconds,
eight MiB of stdout, and 64 KiB of stderr per command. It disables pagers,
external diff, and textconv; sanitizes failure text; and terminates an isolated
child on timeout, overflow, or pipe-reader failure. Repository-configured
filesystem monitors and content filters are explicitly disabled. A known file with unavailable safe
patch/blob evidence widens to whole-file scope, while unavailable file
enumeration denies the operation.

Claim paths are coordination scopes, not filesystem reads. Normal relative paths
such as `src/auth.py` stay narrow. Absolute paths and any path containing `..`
are treated as traversal-like declarations and widen to the whole worktree, so a
suspicious scope may block more work but cannot miss a conflict.

`synapse git-claim-check --staged` is the read-only commit gate. It ignores hook
filenames and parses `git diff --cached --name-status -z --find-renames
--find-copies`; copies and renames require claims for both names. An empty index
returns success before resolving identity or contacting a hub. Otherwise the
explicit `--name`, worktree-scoped `synapse.identity`, and an ambient
`SYN_PROJECT` plus `SYN_IDENTITY` pair must agree. Run
`git-init --name <exact-owner>` once in every linked worktree; it enables Git's
per-worktree config and writes that seat's identity, selected URI, and at most a
token-file path without leaving a shared identity fallback. It installs only the
post-commit/post-merge release hooks; those convenience scripts remain
repository-wide, so mixed-identity linked worktrees should use manual release. A
repository must wire the checker into its pre-commit framework to make it
blocking. See [Git-native claims](git-claims.md).

If `git-init` reports that Git setup completed but user service setup failed,
it exits with code 2. The Git hooks and guide remain in place. Check the
[service files](deployment.md#local-automatic-startup-systemd-user-service)
before retrying the same command.

Use `syn locks` for the operator view before releasing or asking another owner to
release. It queries the live state snapshot as `<identity>-locks`, filters to the
resolved project by default, and prints the task id, holder, scope, age, remaining
lease time, checkpoint, git branch context, and the exact `synapse release ...`
command. `syn locks --all` removes the project filter; `syn locks --owner <name>`
shows one owner or project namespace; `syn locks --json` emits the same rows as
JSON.

Use `syn commit <paths> -m <message>` for the common commit workflow. It resolves
the current identity, acquires the `<project>:git` lease, runs `git add -A --`
only for the supplied paths, and runs `git commit -m <message> --` for the same
paths. Unrelated staged or modified files stay outside that commit. The command
rejects empty, absolute, parent-traversal, and `.git` paths before contacting the
hub. On interruption, the lease stays held until the active Git child has
stopped. On POSIX, cancellation also stops the child's process group.

## Getting woken on a message

A turn-based assistant cannot hold a socket between turns, so it learns of a
message only when it checks. `synapse wait` turns that into a push: it blocks on
the connection and exits the instant a message addressed to you arrives. Run it as
a background task — when it exits, the message has landed (and a harness that
re-invokes an agent on background completion wakes you). On wake, read the message,
act, and re-launch `synapse wait`. The wait invokes no model by itself. A harness-triggered wake can consume a
provider turn; transport and supervision still use host resources.

```bash
synapse wait --name api-dev-rx --for api-dev   # blocks; prints + exits on a message for api-dev
synapse wait --for api-dev --timeout 60        # give up after 60s (exit 2) instead of waiting forever
synapse wait --name api-dev-rx --for api-dev --no-takeover  # never evict a live holder: exit 6 if the name is live
synapse wait --for api-dev --capability-card card.json   # re-register a dispatch card on every (re)connect
```

With `--no-takeover`, once the hub has accepted the name, the wait writes one
line to standard error, `synapse-wait: registered <name>`, and flushes it. A
refused wait (exit 6), or one that never got that far, does not write it, so a
caller can tell "the name was held" apart from an exit code that several paths
share.

When the hub refuses a takeover during its cooldown or quarantine,
`synapse wait` prints the refusal and exits 4. This also ends an unbounded
wait and leaves the current holder connected.

With `--capability-card FILE` the waiter re-registers a persistent dispatch
card for its `--for` identity on every connect — so automated dispatch can
discover the seat across reconnects and hub restarts. The file is JSON:
`{"description": ..., "skills": [...], "task_classes": [...], "model": ...,
"dispatchable": true|false}`. An unreadable or malformed card is reported and
the wait continues unregistered — a lost registration never silences the
waiter. The registration is reserved for project-scoped seats
(`<project>/<seat>`) and is sent unsigned from the waiter's `-rx` name for its
bare identity. While the wait blocks, the card is re-advertised every
`--capability-refresh-seconds` (default 21600 = 6h; `0` disables), so a
normally connected waiter can refresh its 24-hour registration. Rejected
advertisements, disconnections or delayed supervision can still leave it
unavailable; persistent registration is not provider-readiness evidence.

`synapse arm` prints a message and stays connected. That suits a permanent waiter,
such as the unit that `arm install` writes. A coding client that starts a background
command and is woken when the command ends is not woken by it: the messages stand in
the command's output and nobody reads them. Start `syn-wait` there, or
`synapse arm --max-wakes 1`, and start it again after each wake.

`synapse arm` states its binding out loud before it holds the socket: the first line
names exactly whose messages it wakes on (`waiting for messages to <identity>`), and
when the shell environment carries a different `SYN_IDENTITY` it says so on a second
line — an explicit `--name`/`--for` always wins, but that mismatch is the classic
sign of arming from a borrowed shell, so it surfaces immediately rather than after a
night of silently missed messages.

A waiter is deaf while it is disconnected — the gap between a dropped connection (or
a re-arm as a fresh process) and the next connect. A directed message that lands in
that gap is retained only when the relevant journal/feed is configured and
still contains it, but the waiter is not woken by it and it waits unread until an
unrelated wake happens to drain it. With a durable journal and retained backlog,
`synapse arm --mailbox` supplies recovery: on each
connect the waiter asks the hub to replay the directed messages it missed and wakes
on them as it would on a live message. It resumes from a `since_seq` cursor kept per
identity under `~/synapse/mailbox-cursor/`, so a re-arm picks up where it left off
rather than being replayed — and woken by — the whole retained backlog again.
A missing cursor file does not mean sequence 0. The first `syn-wait` or
`synapse arm --mailbox` anchors at the hub's current sequence and does not
replay personal history. It prints either `mailbox cursor starts at <seq>;
<n> earlier message(s) addressed to <name>: syn-wait --since 0 replays them`
or `mailbox cursor starts at <seq>; no earlier mail addressed to <name>`.
The count is mail addressed to that name and still pending before the anchor.
A project glob is not that mail, and it does not wake the seat. Mail for a
role the waiter holds is still replayed. `--since SEQ` overrides the file for
the first connection, and every later one resumes from the file, so a message
is replayed once and not after every wake. `--since 0` asks for the retained window, which is how a seat reads a message
that was addressed to it before the first arm. An unreadable cursor file
stops the waiter. `syn-wait` accepts the same `--since` because it is
`synapse arm` with mailbox replay and one wake. Mailbox replay is off by
default on a plain `arm`. An older hub ignores `mailbox_cursor`, replays from
0, and sends no anchor. Against a hub older than wire version `2` the mailbox
request is simply ignored.

One wake surfaces a whole delivery burst. After the first matching message the
waiter keeps collecting until 50 ms pass with no new message, for at most half a
second, and stops at once if the connection ends. It then prints every collected
message in arrival order. The cursor advances to the highest sequence it printed.
The waiter cannot know about a message that has not arrived yet, so a message
with a lower sequence that arrives later would fall behind the cursor. The hub
delivers in sequence order on each connection, which keeps the cursor exact.

```bash
synapse arm --name api-dev-rx --for api-dev --mailbox   # also wake on messages missed while offline
```

The durable arm and a terminal pane bridge have separate receiver identities:
the mailbox arm uses `api-dev-rx`, while `agent-tmux wait --identity api-dev`
uses `api-dev-pane-rx`. Both subscribe to messages for `api-dev`, so durable
gap replay and live prompt injection coexist without one receiver superseding
the other. `synapse doctor` and ready-task dispatch recognise either sidecar;
the shared owner remains `api-dev`. A plain arm without `--mailbox` still yields
beside an active provider because it contributes no independent durability.

On Linux, the plain arm and `worker-session` check that the recorded provider
PID is live. A zombie or a malformed PID record cannot suppress a fresh
waiter. Process names may include parentheses or end in a partial multibyte
character in `/proc`. The check reads the state without decoding the name.

When the shell hook launches an interactive provider command, `worker-session`
automatically starts or attaches a persistent tmux session and keeps a directed
wake bridge alive. The user still types the provider command normally, for
example `codex` or `claude`; the provider process starts with `SYN_PROJECT` and
`SYN_IDENTITY` already set.

Use `synapse agent-tmux` as the manual diagnostic/admin surface for that tmux
wake path. It supports configured provider idle-composer profiles, selected with
`--agent-command`. An arbitrary terminal command without a recognised safe
profile is not qualified for automatic injection. It starts or targets a named tmux session and
injects only a fixed instruction; the Synapse message body stays in the inbox and
the agent reads it itself. `synapse codex-tmux` is a Codex-defaulted alias kept
for backward compatibility (`--codex-command` instead of `--agent-command`).
Every start, status, and wake operation verifies the live tmux session's stable
`SYN_PROJECT` and `SYN_IDENTITY` environment. Reusing one session name for a
different project or identity fails closed; wake returns before `send-keys`, so
an unrelated receiver cannot inject into a differently bound pane. One session
may explicitly hold multiple project roles, but routing still needs its verified
identity/role binding.

The status calls the agent pane active when tmux names a known agent as the
current program of the pane, when the start command of the pane names the
configured agent, or when the agent runs below a shell. For the last case the
command reads the process table of the pane's terminal. The agent's program must
belong to the foreground and descend from the first process of the pane. Linux
keeps fifteen characters of a process name, so an agent with a longer name is
recognised only in the first two ways.

```bash
# Generic form — choose the agent with --agent-command (defaults to codex):
synapse agent-tmux start  --identity api-dev/kimi --session api-dev-kimi --agent-command kimi --cwd "$PWD"
synapse agent-tmux wait   --identity api-dev/kimi --session api-dev-kimi --agent-command kimi --cwd "$PWD"
synapse agent-tmux status --identity api-dev/kimi --session api-dev-kimi --agent-command kimi --cwd "$PWD"

# Codex alias (equivalent to --agent-command codex):
synapse codex-tmux wait --identity api-dev/codex-main --session api-dev-codex --cwd "$PWD"
```

A terminal agent does not wake its own idle pane on a Synapse message: its
`synapse wait` is a foreground tool call whose turn ends, so the message lands in
the inbox but the pane never re-engages. `agent-tmux wait` is the external bridge
that closes that gap — it blocks on `synapse wait` for the identity and, on each
directed message, delivers the fixed prompt only to a verified idle provider
composer.
For a new POSIX OpenCode 1.18.32 mini terminal, add
`--opencode-editor-readback` to `start`, `wait`, `wake` and `status` and select
`--agent-command 'opencode --mini --model provider/model'`. This opt-in verifies
the native editor shortcut before publishing the new session and compares exact
input before a paste or Enter. Existing terminals are not reconfigured. The
managed editor callback preserves the draft by rejecting all external-editor
edits, including manually opened ones. A late answer to a superseded or
expired request cannot confirm the current input. An invalid pane, editor or
callback process ID leaves the wake pending without submitting the draft.
See the [OpenCode terminal profile](opencode.md#wake-a-managed-mini-terminal)
for supported modes and limits.

Unlike a general-purpose `synapse wait --directed-only` receiver, the interactive
pane bridge never treats a global priority or CEO broadcast as permission to
invoke a provider. Those events remain in the durable inbox; an exact identity,
role, or group target is required for pane injection.
Its connection name is `<identity>-pane-rx`, deliberately distinct from the
permanent mailbox arm's `<identity>-rx`; the split is receiver arbitration, not
a second agent identity.

Before emitting a key, the bridge captures a bounded pane tail and requires the
known idle-composer profile for Codex, Claude Code, Kimi, Grok, Gemini, or
Antigravity CLI (`agy`), with no modal, approval, or busy marker. For `agy`, only
the composer row, its two rules and the footer are read, because earlier turns
and thought summaries stay on the screen above them. Unknown or ambiguous panes receive no key:
the consumed wake is persisted in the owner-only registry and retried after the
bounded pane-probe interval, including after a bridge restart. For a safe pane,
the fixed prompt is delivered as one bracketed paste rather than shortcut-capable
individual characters. After `--submit-delay`, a second capture must still show
the exact prompt in the safe composer before Enter is sent. The bridge then
requires a post-submit capture to show that the prompt disappeared or that a new
idle composer appeared after it. A zero-returning Enter that Codex ignores during
asynchronous startup leaves the one staged prompt pending for a later safe
Enter-only retry; the prompt is never pasted twice. It retries a failed
`synapse wait` with backoff instead of exiting, giving up only after
`--max-wait-failures` consecutive failures (unbounded by default), so a hub
restart does not permanently stop the waker. A confirmed delivery of a pending
wake resets the failure count. The next connection failure starts a new
retry sequence at the initial delay.

When storage refuses the registry entry for a reason that may pass (no space
left, a used-up quota, a file size limit, an input or output error), the bridge
goes on. It keeps the entry in memory, delivers a queued wake from there, and
writes the entry again at each pane probe until storage takes it. Its log says
once that this began and once that it is over:

```text
agent-tmux api-dev/codex-main: the registry entry cannot be written for now and is kept in memory: [Errno 28] No space left on device
agent-tmux api-dev/codex-main: the registry entry is written again
```

A wake kept only in memory ends with its process; the message itself stays in
the inbox. When another process writes the entry meanwhile, that entry stays; a
wake queued in either of the two is kept. `start` and `wake` are single commands
and cannot wait for storage. They say on standard error that they end before the
entry is written, and keep their exit code, except that `wake` exits 1 when a
queued wake is lost that way. A refusal that does not pass by itself, such as a
missing permission or a directory in the place of the entry, ends an
`agent-tmux` command that needs the entry, `wait` included, with one line and
exit code 2.

For unattended operation, put that bridge under the dedicated user service:

```bash
synapse waker install --identity api-dev/codex-main --session api-dev-codex \
  --cwd "$PWD" --agent-command codex --start
synapse waker status --identity api-dev/codex-main
synapse waker stop --identity api-dev/codex-main --reason "bridge malfunction"
synapse waker resume --identity api-dev/codex-main
```

For an explicitly bound native session, `synapse waker relay --binding-file ...`
relays one actual journal message through configured adapters with persistent
duplicate suppression. It requires the exact seat, native UUID, execution host
and message sequence. See [wake relay](wake-relay.md#call-the-bound-relay) for the
owner-only configuration, transport proof meanings and exit codes. This command
does not change the supervised pane bridge's installed loop.

`synapse waker uncertain` lists every uncertain wake no operator has resolved
and exits 3 while one has aged into an operator question;
`synapse waker resolve --seat ... --wake-id ... --as read|abandoned --operator ...`
records the operator's answer once. Neither command wakes a seat. See
[uncertain wakes](wake-relay.md#uncertain-wakes-reach-an-end).

`waker install --opencode-editor-readback` persists the native OpenCode mini
profile; `--no-opencode-editor-readback` disables it. Omitting both preserves an
existing choice and defaults to disabled on a new configuration. Schema version
two stores the flag; a version-one file reads as disabled without being rewritten.
When replacing a readback-enabled command with one that lacks OpenCode mini
support, pass `--no-opencode-editor-readback` in the same install.
Otherwise the stored choice conflicts with the new command. The installer
rejects the change and keeps the previous configuration and generation.

`install` writes an owner-only exact-seat JSON configuration and the shared
`synapse-waker@.service` template. Add `--uri` and `--token-file` for a secured
remote hub; token values are never persisted. `status` reports the durable
desired state and generation, systemd state/restarts, actual provider binding,
and pending wake state separately. `stop` writes `inhibited` before stopping
the exact unit, and only `resume` clears it. Both mutation commands accept
`--expect-generation` to reject stale control decisions. Installation, stop, and
resume hold the same per-identity lock through their service commands. A competing
operation fails without changing configuration or sending service commands;
after the active command finishes, inspect status and retry with its current
generation. A command failure releases the lock but does not roll back the
persisted desired state. A generation is not proof of applied service state.
Service commands have a 30-second wait limit per command, configurable with
`--command-timeout` on `install`, `stop`, `resume`, and `status`. This is not a
whole-operation deadline, and killing the local command does not prove that a
job already accepted by systemd was cancelled. The local command process group
is terminated on timeout and its direct child is reaped.

An owner-only durable control record is written before configuration and service
effects. `status` exposes `control state: idle`, `pending`, or `uncertain` alongside
the desired generation and service state. Pending requires a live controller with
the recorded Linux boot ID, PID, and process start time. An orphaned intent,
timeout, failed operation, or malformed record is not readiness. The bridge
refuses an uncertain start and stops at its next control heartbeat if uncertainty
appears while running. Existing configurations without a control record remain
readable; their configuration schema has not changed.

Uncertainty survives `stop` and offline `install`. These remain available for
inhibition and configuration repair, but `install --start` and an ordinary
`resume` cannot clear it. First verify that the earlier control processes and
manager jobs have settled, then inspect the latest generation and explicitly run:

```bash
synapse waker resume --identity api-dev/codex-main \
  --expect-generation 4 --acknowledge-uncertain
```

Use the actual observed generation, not the example value. The acknowledgement
is an operator assertion, not automatic proof of systemd reconciliation. Do not
downgrade to a version that ignores control records while recovery is outstanding.
Automatic bridge
restart, watchdog recovery, and configuration reload never terminate or replace
the tmux provider session.
The default `--pane-probe-interval 5` bounds stale pane-bridge presence. The
bridge keeps one `synapse wait` connected for up to five minutes and, every
interval while it waits, rechecks the tmux session, exact identity binding, and
active agent pane. If the pane disappeared or became inactive, the bridge stops
that wait at once, so the hub drops the receiver within the interval plus a
two-second stop, and the bridge exits without injecting or starting an owner
application; supervision may then report and repair it through the ordinary
service path. If the wait exits during a pane check, the bridge closes both
output streams. A failed check still prevents delivery of that wake.

A delivered wake is followed by one more fresh check before any key is sent.
The wait only signals the wake, so the message itself stays in the hub. The wait is
bound to the bridge: it exits when the bridge dies, even after `SIGKILL`. A
`--synapse-bin` older than this behaviour is detected once and keeps the former
one-wait-per-interval cycle. The same single wait serves a pane whose wake is
queued: while a modal, busy turn or startup screen prevents injection, the
bridge retries the queued wake at every probe interval inside that wait, and
stops the wait as soon as the wake is delivered or the send fails.

A global priority or CEO broadcast can still wake general-purpose
`synapse wait --directed-only` automation. If many such consumers invoke a model
provider together, the synchronised burst can trip the provider's request-rate
limiter. `synapse wait --wake-jitter <seconds>` (default 8) spreads those generic
wakes over `0..jitter`. Interactive `agent-tmux` pane bridges do not consume
global broadcasts at all; one-to-one directed messages still wake immediately.
Set jitter to `0` only for a latency-critical single-waiter setup.

The shell hook records its background waiter in an identity-scoped pidfile under
`$XDG_RUNTIME_DIR/synapse-shell` (or `/tmp/synapse-shell`). Use `syn reap` to list
the pidfile for the resolved identity. Listing and sweeping ignore malformed
records and leave them in place. If the pidfile points at a dead PID,
`syn reap --pid <pid>` removes only that pidfile; if the PID is live, it sends
SIGTERM only after the command line verifies as this exact `synapse arm --name
<identity>-rx --for <project>` waiter. It refuses unrelated PIDs instead of
searching or pattern-killing.

`syn reap --stale` sweeps every pidfile in the runtime directory and reaps the
verified waiters whose owner is demonstrably dead — the recorded `--owner-pid`,
or the terminal PID embedded in a `…/terminal-<pid>` identity. A waiter whose
owner is alive, or that names no checkable owner, is kept; a live process whose
command line is not this Synapse waiter is reported and never signalled. Add
`--dry-run` to see the verdicts without acting.

```bash
synapse wait --for api-dev                  # default: broadcast wakes jitter 0–8s
synapse wait --for api-dev --wake-jitter 0  # disable the jitter
```

The same herd from the *sending* side: to push a fleet-wide update, do **not**
`--target all` a fleet of waiters at once — send directed, spaced a few seconds
apart, so the wakes (and re-invocations) do not stampede the provider.

## Mail for a name nobody uses any more

A mailbox belongs to a name, and a session name rarely comes back. Mail sent to
an ended session therefore waits for nobody. `synapse mailbox orphans` lists
such names from the hub store; with `--live` it also reads the hub's roster, so
a name connected right now is never listed. Pass `--dormant-after-days 0` with
`--live` to include names that ended moments ago without waiting 7 days.
`synapse doctor --mailbox-orphans`
runs the same check for the doctor's project and warns while orphans remain.
`handover` and `close` act on one of them through the live hub:

```bash
synapse mailbox orphans ~/.synapse/hub.db --project api --live
synapse doctor --mailbox-orphans --db-path ~/.synapse/hub.db
synapse mailbox handover api/retired-worker --to api/replacement-worker --name api/manager --reason "session ended"
synapse mailbox close api/retired-worker --name api/manager --reason "superseded plan; nothing to act on"
```

The hub accepts the request from the name itself, from its custodian, or from
an operator that `--acl-policy` grants `mailbox-handover` on the name.
Custodians come from `synapse hub --mailbox-custodians FILE`, a JSON object:

```json
{"*": "owner/desk", "api": "api/manager", "api/retired-worker": "api/lead"}
```

The name's own entry wins, then its project's (for `<project>/<name>`,
`role:<project>/<role>`, and a bare `<project>-presence` presence holder), then
`*`. Without a matching entry there is no custodian. A custodian may be a role
such as `api/manager`: whichever connection holds that role acts as the
custodian, so custody does not change when the manager's session does. A
missing file names no custodian; a malformed file stops the hub at startup. The
usual map sends `*` to the owner and each project to its manager.

A handover routes each pending message again, from the requester to the
successor, with the original sender, target, time and journal sequence
attached; a close delivers nothing. Both journal a `mailbox_handover` record
and advance the old mailbox, and neither deletes a message. One request covers
at most 200 messages; exit code 3 says more remain, and running the same
command again continues.

Each `handover`, `close` or `drain` request waits up to 30 seconds for the
hub's verdict. Use `--timeout SECONDS` to set a positive, finite wait per
request. The initial connection has its own `--ready-timeout`.

If a reply times out, the command exits 2. The hub may already have applied
the request. With `--json`, a timed-out close or handover reports the
mailbox, status `no_verdict` and a warning in `detail`. A drain stops at that
mailbox without repeating the request or starting the next one.
Its `no_verdict` result counts only confirmed
progress in `forwarded` and `through_seq`. Check the mailbox and journal
before retrying.

A custodian drains a whole project at once with `synapse mailbox drain`. It
prints the plan first; `--execute` applies it through the hub, mailbox by
mailbox, and reports each one:

```bash
synapse mailbox drain ~/.synapse/hub.db --project api --name api/manager --live --close --reason "sessions ended"
synapse mailbox drain ~/.synapse/hub.db --project api --name api/manager --live --to api/manager --reason "adopted by the manager role" --execute
```

### Mail for a role

Mail addressed to a role, such as `api/reviewer`, waits in the role's own
mailbox, `role:api/reviewer`, not at the session that held the role when it
arrived. A mailbox client that binds the role on registration receives every
role message nobody has acknowledged yet, even one older than its own cursor,
and its acknowledgement advances the role for every later holder. `synapse who`
lists the role mailbox as `role:api/reviewer`; a message addressed to a name and
a role waits in both. Names starting with `role:` are reserved, so no connection
can take one. The custodian of `role:api/reviewer` is its own map entry, then
`api`, then `*`, and the same commands act on it:

```bash
synapse mailbox close role:api/reviewer --name api/manager --reason "old review queue, already triaged"
```

Older hubs counted mail to a role under the plain role name as well, so a role
mailbox starts where that name's mailbox stood: mail acknowledged or closed under
the plain name is not delivered again. The rest of the role's retained mail goes
to the first holder that reconnects, up to 1000 messages per reconnect; to retire
it, close it under the plain role name before upgrading (see the deployment
guide, "Mailboxes nobody collects").

## Messaging: broadcast, several, or one

Every message carries a `target`. Default compatibility chat is broadcast and
filtered by clients. Private-directed and private-channel profiles instead use
their admitted audiences; journal and relay retention depend on configuration.
The `target` selects the intended recipient or group:

```bash
synapse send --target all "deploy is green"              # everyone (the default)
synapse send --target SCPN-CONTROL "kernel built, run the control tests"  # one agent
synapse send --target SCPN-CONTROL,REMANENTIA "you two: rebase on main"   # several
synapse send --require-recipient --target SCPN-CONTROL "ping"             # also print the positive receipt
```

If a one-shot send accidentally uses a waiter name such as `api-dev-rx`, the
command sends as `api-dev` instead. That keeps the persistent wake socket online
and avoids the hub's duplicate-name refusal for the short-lived sender.

Every directed `synapse send` asks the hub for a delivery receipt. The reply
includes `delivered`, `message_target`, `message_id`, consume-live `recipients`,
all socket-level `matched_recipients`, `stale_recipients`, the `unreached_targets`,
a machine-readable `reason`, the sender-supplied `client_msg_id`, and whether the hub `dead_lettered`
it. The one-shot CLI generates a unique `client_msg_id` and accepts only a receipt
echoing that value; a pending receipt replayed when the sender identity reconnects
therefore cannot be mistaken for the new send's verdict. Programmatic clients that
retry chat reuse a bounded printable `client_msg_id`. Once a copy has reached a
live recipient, the hub answers a same-content retry (within 24 hours, in the same
hub process) with a `system` frame marked `duplicate` that names the first copy's
`msg_id`. It refuses a reused id with different content. A retry of a chat that
reached nobody is routed again. Receivers still deduplicate on the pair for copies
the hub cannot recognise.
A socket match counts as live
only when the recipient reacted within the configured liveness window or has a
fresh `-rx` waiter; otherwise the CLI prints `delivery failed: no live recipient
matched ...` and exits `1`, the same as an offline target. On a journal-backed hub the message is retained
and best-effort routed to the stale socket, so a later retained mailbox replay
can settle its deferred receipt. On a journal-backed hub, receipt frames carry a
stable `receipt_notification_id`; an offline sender receives the pending outbox frame
after its next authenticated connection and deduplicates any at-least-once retry by
that id. Receipt frames are not replayed through the chat mailbox, and WebSocket
acceptance never proves that a model read or acted. The durable verdict remains
queryable with `synapse event-query <db> "receipts <sender>"`.
`--require-recipient` additionally prints a positive `delivered to ...` receipt
and requests a receipt for broadcasts and channels. A matching positive receipt
exits `0`, an explicit negative receipt exits `1`, and missing confirmation exits
`3` with `delivery unknown` and its `client_msg_id`. This applies with and without
the flag, including receiptless older hubs: their former default exit `0` becomes
`3`; their former strict exit `1` becomes `3`. Update scripts to handle unknown
separately from explicit failure. Connection/admission or invalid local input
before sending still exits `1`.

A message to several names or patterns that reaches some of them and not all exits `4`,
with or without the flag. The receipt is positive, and the printed line names each part
of the target that no live recipient answered to: `delivered to api/dev; not reached:
api/test`. Up to 0.99.82 such a send exited `0` and said nothing about the others. A
script that sends again after every status other than `0` would reach the first name
twice, so treat `4` like a kept message, as described next.

Exit `1` or `4` after a receipt does not mean that the message is lost. A hub with
a journal keeps it, and the printed line then names the stored event, so do not send
it again. A waiter with `--mailbox` gets the message at its next connection. A name
that has never read its mailbox is told how many earlier messages wait, and
`--since 0` reads them. Without a journal the line names no event and the message is
gone.

`--receipt-timeout` bounds the complete send and receipt exchange, including a
blocked write: default 10 seconds, finite and greater than 0, at most 300. The
hub gives a recipient that stopped reading five seconds for the write and one for
the close, and then answers with an explicit negative receipt. The default waits
for that answer. A send timeout or connection failure after an attempt also exits
`3`, and the end of the connection ends the wait. No automatic retransmission
occurs. This includes asynchronous write timeouts.
After a failed or timed-out write, the one-shot sender aborts its own socket
before joining the listener, so shutdown cannot wait on its remaining write
buffer. Discarding local buffers does not settle the remote outcome.
Correlate the printed identity with the original sender's
journal receipts before deciding to retry; a fresh CLI invocation creates a new
message identity and can duplicate effects. A later deferred delivery does not
rewrite the original negative or unknown observation. Timeout alone proves
neither delivery nor refusal. Without a requested receipt, exit `0` for a
broadcast/channel means local submission, not recipient delivery or model
acknowledgement.

`--expect-ack` marks a directed message as a request that needs a reply
(`ack_requested` in the chat frame). A broadcast or channel send with it exits
`1`, because no single seat owes the reply. `synapse attention` raises
`unacked_request` when no recipient replies within its ack window; see
[attention](attention.md).

`--notice` marks a message that expects nothing of the receiver (`notice` in the
chat frame), such as a report of finished work. It is delivered, stored and wakes
the receiver like any other message. It cannot be combined with `--expect-ack` or
`--priority`; the command then exits `1` and sends nothing. The text of a message
is never read to guess a mark.

An operator can count how many wakes brought notices alone. With
`SYNAPSE_WAKE_OBSERVATIONS_DIR` set for a waiter, `synapse wait` and `synapse arm`
append one JSON row for each wake to a file in that folder, one file for each
connection name, readable by its owner only. A row holds the time, the names of the
waiter, and for each message its sequence number, sender and mark; `only_notices` is
true when every message of the wake was a plain notice. A message with two
contradicting marks, with a mark that is no truth value, without a mark, or from
the `CEO` seat is never a plain notice. No text of a message is written. The wake,
its output and the mailbox cursor stay as they are, also when the row cannot be
written; that is reported on standard error. Where the variable is set for a sender,
`synapse send` asks for one of the two marks on standard error when a directed
message has none, and sends it all the same.

`--undelivered-dir DIR` (or `SYNAPSE_UNDELIVERED_DIR`) also writes a directed
message that no recipient received as a file. That covers a hub refusal for no
online recipient, no live recipient, or no completed write. The file is
`DIR/<recipient group>/NOTE_<UTC>_<sender>_to_<recipient>_undelivered_<id>.md`,
created exclusively, with a `.sha256` sidecar. A recipient that reads files then
finds the message without a live connection. The exit status stays `1`, because
a file record is not a delivery. A refusal for any other reason writes nothing.
An encrypted message's text is withheld from the record. Without the option and
the variable, nothing is written.

For selected sensitive bodies, `synapse send --encrypt-key-file` replaces the
plain payload with an AES-256-GCM envelope whose authenticated data binds the
visible sender, target, channel, task id, and recipient set. The hub routes the
ciphertext and metadata; it does not receive the plaintext:

```bash
synapse send --target SCPN-CONTROL \
  --encrypt-key-file ./payload.key \
  --encrypt-key-id project-main-v1 \
  --encrypt-recipient SCPN-CONTROL \
  "private handoff note"
synapse listen --name SCPN-CONTROL --for SCPN-CONTROL \
  --decrypt-key-file ./payload.key
synapse channel key-check ./payload.key
```

The key file is a local 32-byte owner-only file. This first runtime tranche does
not discover, rotate, revoke, or escrow keys.

Envelopes are version 2. The authenticated data also binds the key id, a random
128-bit `message_id` and the sender's `created_at_ms` clock. `listen
--decrypt-key-file` opens each envelope once. It records the id in a durable,
owner-only replay ledger (default
`$XDG_DATA_HOME/synapse/payload-replay/<listener>.db`; override with
`--replay-ledger PATH`). It shows the following as refused:

- a replayed envelope;
- one older than the 24-hour replay window;
- one dated more than 5 minutes ahead of the receiver clock.

A version 1 envelope from an older sender still decrypts, marked
`[not replay-protected: version 1 envelope]`. `--require-replay-protection`
refuses it instead.

Private channels scope delivery without encrypting payloads:

```bash
synapse channel create ops --name alice
synapse channel invite ops --invitee bob --name alice   # owner-only; grants bob one join
synapse channel join ops --name bob                     # refused without an invite
synapse send --name alice --channel ops "operator note"
synapse channel history ops --name bob --limit 20
synapse relay ./feed.ndjson --channel ops
synapse relay ./feed.ndjson --public-only
synapse relay ./feed.ndjson --channel ops --channel-metadata
synapse event-query ./synapse.db "channel ops between seq 1 999999"
```

The hub retains a bounded live history per channel for current members and
journals channel chat with a visible channel id. Relay filtering can select one
private channel or the default public lane. Event-query channel results expose
metadata and payload byte length, not private payload bodies.

For the common question workflow, use `syn ask <target> <message>`. It resolves
the same identity as `syn say`, dispatches to `synapse send` with
`--wait-seconds 30 --require-recipient`, and prints replies during that wait
window. Override the window with `syn ask --wait 10 <target> <message>`. Use
`--no-require-recipient` to suppress positive receipt output, or for broadcasts
that need only submission. Directed sends still request a receipt: explicit
negative exits `1`, receiptless legacy or missing confirmation exits `3`.

A reader sees only the messages addressed to it with `--for`, which also drops
presence noise and other agents' cross-talk — a per-agent inbox. Because the
relay log is durable, an agent that was offline still catches up on its next read:

```bash
synapse relay ./feed.ndjson --for SCPN-CONTROL --cursor ./control.cursor
synapse listen --name SCPN-CONTROL --for SCPN-CONTROL    # live inbox
```

New relay rows use codec version 2: structured JSON payloads and auxiliary
envelope fields such as task ids, lease epochs, paths, and Git context survive
the file round trip under a compact extension mapping. The decoder also reads
existing version-1 rows, which contain only the historical core string fields.
Both formats retain timestamps to millisecond precision.

## Backup

`synapse backup` copies one hub database with its anti-rollback checkpoint and
checks those copies.

```bash
synapse backup create --db ./synapse.db --dest ./backup
synapse backup verify --manifest ./backup/manifest.json
```

`create` copies the hub database through the consistent backup interface and
writes `manifest.json` beside `hub.sqlite3`. A hub refuses a log that is shorter
than its checkpoint, so `create` copies the checkpoint store
(`DB.checkpoint.db`, or the file named by `--checkpoint-db`) first, as
`hub.sqlite3.checkpoint.db`, and the log second. A running hub may write between
the two copies; the pair still fits. A hub started on `hub.sqlite3` finds the
checkpoint beside it. Without a checkpoint store the backup holds the log only,
and the command says so. A log that is already shorter than its checkpoint is
refused, because a hub would refuse it too. The command opens the database read-only,
through the same opener as every other reader, so the source's bytes are never
written: a log an older release wrote keeps its format floor. A missing path, a
FIFO or other non-regular file, an encrypted store, a store that needs a newer
format and a database that is not an event store are refused before the
destination is created or changed. The copy is moved over an earlier backup only
once it is complete, so a failed copy keeps the earlier one. Like other read-only
readers, reading a WAL-mode store that no process has open leaves SQLite's empty
`-wal` file and its `-shm` index beside the source; the next writer removes them.
The manifest records the copy's SHA-256, and the head
sequence and journal instance read from that copy, with a root over those
values. For a pair it also records the checkpoint's hash and the sequence it
attests, and the root covers both; releases before this one do not read a
manifest of a pair. The backup holds no keys; keep them as described in
[Store format and the way back](deployment.md#store-format-and-the-way-back).
`verify` accepts that manifest and rejects one whose recorded hash or root does
not match the files. A witness directory passed to `synapse hub --witness DIR`
is separate: a reachable receipt that is strictly newer than the local head
refuses startup, and an unreachable witness allows startup after journaling
`witness_unreachable` and raising an attention item.

## Execution progress

`synapse progress beat` records one step for a claim. During one hub lifetime
the step must strictly increase. The first beat after the lifetime starts may
use any integer, including one lower than a step from an earlier lifetime.
Beats are not written to the event journal. They are kept in an owner-only
sidecar beside the database, `<db>.execution-progress.json`.
If the sidecar contains malformed JSON or more than 512 levels of
nesting, both commands exit with status 1. They leave the sidecar
untouched and do not open the journal.

`synapse progress sweep` judges one claim. Omit `--ttl` and the claim is never
judged. When the last beat is older than `--ttl`, the sweep journals
`claim_stalled` once. A later sweep while the stall continues prints `still`
and does not write a second row. Omit `--on-stall` and the action is notify,
which leaves the claim held. `--on-stall release` releases the claim only
after the 30-second startup grace, and only when the stall was measured in
this lifetime. A beat after the stall journals `claim_progress_resumed`.

```bash
synapse progress beat --db ./synapse.db --task task-a --step 1 --now 10
synapse progress sweep --db ./synapse.db --task task-a --now 50 --ttl 30 --owner agent-a
```

## Hub options

```bash
synapse hub --port 8876
synapse hub --port 8876 --db ./synapse.db          # crash-safe persistence
synapse hub --db ./synapse.db --witness ./witness # compare an external receipt at start
synapse hub --db ./synapse.db --cell cell-a       # record the cell when the journal is created
synapse hub --port 8876 --rate 5 --burst 20        # per-agent rate limiting
synapse hub --port 8876 --durable-ingress-events 50 --durable-ingress-bytes 524288
# per-principal accepted chat events/serialized-frame bytes inside --durable-ingress-window
# (on by default at 100 chats / 1 MiB per 60 s; --no-durable-ingress-quota turns it off)
synapse hub --port 8876 --relay-log ./feed.ndjson  # mirror the channel to a file
synapse hub --max-clients 32 --max-msg-kb 256      # cap connections and frame size
synapse hub --max-connections-per-host 4           # tighten the per-host socket cap (default 32; 0 disables)
synapse hub --allow-origin https://app.example     # admit that browser Origin (repeatable; default: none)
synapse hub --advertised-host hub.example:8876     # trusted Host when bind is not loopback / behind a proxy
synapse hub --max-progress-per-task 500            # cap retained board progress per task id
synapse hub --max-findings-per-agent 200           # cap durable findings admitted per agent
synapse hub --shutdown-close-timeout 5             # bound active socket close handshakes
synapse hub --tls-certfile ./hub.crt --tls-keyfile ./hub.key  # native wss://
synapse hub --token-file ./tok                   # loopback example: token from a file, not argv
synapse hub --expect-multi-seat                    # multi-seat intent for flood auto-enable (default off)
synapse hub --bridge-exposed                       # declare A2A/MCP bridge for flood auto-enable (default off)
synapse hub --enable-lock-checks                   # let local holders check long leases between renewals (default off)
synapse hub --require-fencing-epoch                # refuse lease mutations that name no lease epoch (default off)
synapse hub --hub-id syn-a --peer-identity-key ./hub.pem --peer-identity-key-id syn-a-key  # sign frames to multi-hub peers; through a TLS-terminating proxy the peer's serving grant must name this key (identity_key_id)
```

`--require-fencing-epoch` makes the lease epoch mandatory on a task update,
release, handoff or checkpoint, so a writer holding a superseded lease is always
refused rather than checked only by name.

- **Shipped client.** It sends the epoch of its own grant automatically, also
  across processes. Each granted epoch is kept in an owner-only file under
  `$XDG_DATA_HOME/synapse/lease-epoch/` (default `~/.local/share/...`), keyed by
  identity, hub and task, and forgotten on release or handoff. So
  `synapse release` after `synapse lock`, or the commit hook after `git-claim`,
  still names the epoch.
- **Separate data home.** A process with a different data home sends no epoch
  and is refused under this flag, like a writer that never held the lease.
- **Custom client.** It must copy `epoch` from its `claim_granted` or
  `handoff_granted` frame.

See INV-EF-4 in the [coordination spec](coordination-spec.md).

Binding a non-loopback host without a token (and, with `--metrics`, a metrics
token) is **refused** by default — the hub will not start exposed by accident.
A token presented over plaintext `ws://` off loopback is **also refused**: the
token and every coordination frame would be readable on the wire, so an
off-loopback bind requires native TLS (`--tls-certfile`/`--tls-keyfile`). A
`wss://` proxy deployment keeps the backend hub on loopback; a proxy alone does
not exempt a plaintext non-loopback bind. `--insecure-off-loopback` downgrades either refusal to a warning
for a trusted private network. Independently, an off-loopback bind with a
plaintext `--db` event store is **refused** — the durable coordination log would
sit unencrypted on the host's disk; encrypt it with `--db-key-file` (after
`synapse encrypt-key migrate-sqlcipher`) or pass `--insecure-plaintext-at-rest` to
accept the risk. Loopback binds and encrypted stores are unaffected.
An off-loopback bind, or a loopback hub that declares a multi-seat profile
(`--expect-multi-seat`, `--bridge-exposed`, `--private-directed-messages`,
`--require-role-claim`, `--role-grants` or `--identity-trust`), is **refused**
without provisioned identity: pass `--identity-trust FILE` with
`--require-identity-binding` after enrolling each seat
(`synapse identity machine-key --sender NAME --trust FILE`), or accept the risk
with `--insecure-unbound-identity`, which `--paranoid` and `--secure` refuse.
`--private-directed-messages` narrows live fan-out only. It does not isolate
tenants on one hub; separate hubs are required for tenant isolation.
The durable-ingress quota is on by default. Each quota principal may have at
most 100 chats and 1 MiB of serialized chat frames accepted per 60-second
window; a zero `--durable-ingress-events` or `--durable-ingress-bytes` keeps the
default. On an open loopback hub every local seat shares the host's principal.
Size the quota against measured traffic in the intended deployment; the default
is not evidence that a large terminal fleet's traffic will be admitted.
`--no-durable-ingress-quota` turns the quota off; `--secure` refuses that flag.
`--max-connections-per-host` is a connection-count cap keyed by the
remote host (default **32**; pass `0` to disable); it is separate from
`--host-rate`, which meters inbound frames from that host. For many local
terminals, size both this cap and `--max-clients` for receivers, hooks, transient
commands and reconnect overlap. The [large local fleet profile](deployment.md#large-local-fleets-and-connection-limits)
shows finite connection and durable ingress budgets for planning 100 terminals. The hub always
installs a handshake guard: browser `Origin` values are refused unless listed
via `--allow-origin` (concrete `scheme://host[:port]` only; never `null` or
wildcards), and every upgrade — browser or native — must present a `Host`
authority derived from the loopback bind and/or `--advertised-host`. Without
`--advertised-host`, a bind-all address (`0.0.0.0` / `::`) admits no Host and
fail-closes. A request that repeats `Host` or `Origin` is refused with the same
`403` before either value is read. The `/metrics` and `/health` probes pass the
same Host and Origin guard first, so a DNS-rebinding page that names its own host
gets `403` even from an open loopback hub. A scraper that reaches the hub by
another name needs that name in `--advertised-host`. The probes then keep their
token gates when `--metrics` is on; a repeated `Authorization` header there
counts as no token (`401`). Open and secured
hubs both reap sockets that never bind a name within `--auth-timeout` (default
10s; close code `4012`). Without `--secure`, disabled flood limits (`--rate` /
`--burst` / `--host-rate` / `--host-burst` / `--max-connections-per-host` left
at `0`) may still be filled automatically when the hub starts in an exposed
posture (off-loopback bind, connect token, multi-seat intent, or bridge
exposed). Use `--expect-multi-seat` (default off) when more than one seat is
expected, and `--bridge-exposed`
(default off) when an A2A or MCP bridge is knowingly reachable against this hub
— the hub does not detect those processes automatically. These flags do not
waive the provisioned-identity gate described above. Details:
[Automatic flood limits](secure-mode.md#auto-flood-enable-without-secure). Native `wss://` uses `--tls-certfile` plus `--tls-keyfile`; it protects
the transport but does not replace `--token` for off-loopback binds. Supply the
token with `--token-file` or the `SYNAPSE_TOKEN`
environment variable rather than `--token`, which is visible in `ps`. Every
command that takes `--token` takes `--token-file`, nested ones such as `synapse
operation declare` included. The hub
drains on `SIGTERM`/`SIGINT`, so a container stop shuts it down cleanly. `synapse
health` is a liveness probe — exit `0` when the hub answers, `1` otherwise —
wired as the Docker `HEALTHCHECK`. `--shutdown-close-timeout` bounds the
WebSocket close handshake during stop; accepted mutations are durable at append
time when `--db` is enabled, not deferred to process exit:

Takeover and identity-conflict paths are logged for auditability without message
payloads: accepted takeovers, cooldown refusals, name conflicts, and name-switch
denials include the sender name, remote host, and close reason.

With `--db`, the hub acquires an exclusive OS advisory writer lock beside the
resolved database path (`DB.writer.lock`) before opening the journal and holds
it for its entire serving lifetime until the journal and checkpoint stores are
closed (or the OS releases it automatically on process death). A second hub
started against the same `--db` fails closed with exit `2` without disturbing
the running hub or its files. Offline at-rest lifecycle commands that read, write or rotate a hub event store
(`synapse encrypt-key migrate`, `rekey`, `backup`, `restore`,
`migrate-sqlcipher`, `rekey-sqlcipher`, and `synapse sqlcipher migrate`,
`rekey`) acquire the same `DB.writer.lock` non-blocking for their whole run
(including full SQLCipher family rotation and rollback) and refuse with exit `1`
while a hub holds it. Profile commands over `--sqlite-db` cover the full hub
store family (`DB`, `-wal`/`-shm`, `DB.checkpoint.db` + `-wal`/`-shm`,
`DB.message-auth.db` + `-wal`/`-shm`, and `DB.rowmac.key`), and confined
`restore` verifies the manifest seal and profile surfaces before acquiring
locks on the exact SQLite stores the manifest will write. Because `DB.writer.lock` covers the hub's SQLite event store only, stop
any separate live relay, A2A bridge, or cursor-writing processes before running
`encrypt-key migrate`, `rekey`, or `restore` over their files. The lock file is
created owner-only and validated through its open descriptor (refusing symlinks,
non-regular files, foreign owners, or group/other permissions), while leaving an
existing database parent directory's permissions unchanged. In-memory
(`:memory:`) hubs and non-hub `EventStore` utilities do not take this lock.

With `--db`, the hub verifies the durable log against its anti-rollback
checkpoint store (`DB.checkpoint.db`) before serving, then anchors the current
state as the newest checkpoint link. A truncated tail or a rewritten event
refuses the start with exit `2` and three `synapse hub:` lines: the detection
reason, the `synapse merkle checkpoint --verify` command that reproduces it
(including `--db-key-file` for an encrypted store), and the recovery routes.
Keep both files as evidence. Restore the log from a trusted copy, or, only when
the change was authorised, move the checkpoint store aside so the next start
anchors a new chain. `synapse merkle checkpoint DB` prints the newest link;
with `--verify` it exits `0` when the log matches and `2` on detection.

The checkpoint catches a log that was cut or rewritten, not a row appended after
the last anchor. For that, the hub authenticates every event row it writes: an
HMAC-SHA256 over the row's `seq`, `ts`, `kind` and payload, kept in the row. The
key sits outside the log, in the owner-only `DB.rowmac.key`, created on first
start (or at `--row-mac-key-file`). At start every row written since the key
existed is checked. A row with a missing or wrong MAC is quarantined: replay skips
it, the start prints `WARNING N event row(s) failed row authentication`, and the
hub serves reads but refuses mutations until the row is removed or the log is
restored from a trusted copy. Rows from before the key are the legacy prefix and
are not checked. A log that carries MACs refuses to start when its key file is
missing. Whoever can read the key file can forge rows, which is the same boundary
as the checkpoint store.

New and unrotated stores keep the single-key v1 file format so N-1 readers keep
working unchanged. To rotate a hub's row-authentication key without rewriting the
log, run `synapse row-mac rotate --db DB [--row-mac-key-file PATH] [--kid ID]`
while the hub is stopped (or call `EventStore.rotate_row_mac` on the live hub
writer path). The first rotation atomically upgrades `DB.rowmac.key` to the
`synapse-row-mac-ring.v1` JSON ring format, seals the outgoing key as
`verify_only` with `until_seq` equal to the committed journal tip, writes a
`row_mac_rotated` audit row signed under the new `v2:<kid>:<64-hex>` active key,
and refuses offline rotation with `store_in_use_use_live_rotate` if a serving
hub holds `DB.writer.lock`. Use `synapse row-mac status --db DB [--json]` to
inspect non-secret key-ring metadata. Rotating prevents a compromised historical
`verify_only` key from forging new rows after `until_seq`; historical
immutability inside a compromised key's past window rests on independent Merkle
commitments and signed AEF anchors.

While it serves, the hub anchors again every `--checkpoint-interval` seconds
(default `60`), flushing committed WAL frames into the main event store under
`synchronous=FULL` before folding only the events through that durable tip, and
a clean stop flushes and anchors at once before closing the checkpoint store.
Periodic ticks use non-blocking passive WAL checkpoints and defer cleanly if an
external reader holds an older WAL snapshot, so a checkpoint never advances
ahead of durable event-store storage across a power loss. So cutting writes
made while the hub was running is refused on the next start too. The declared
window is the interval: after a crash or a kill, writes newer than the last anchor
could be cut without detection. A start scans the retained log once, to verify it, and
anchors from there; measure the cost on the intended journal and hardware. Live
anchors fold incremental writes.

```bash
synapse health                       # exit 0 if the local hub is reachable
synapse health --uri ws://host:8876
```

`synapse health` prints nothing by design — it reports only through its exit code,
so an empty response is a pass, not a failure. Read `$?` (or rely on the container
healthcheck) rather than the output. When you want a human-readable account of what
is or is not wired — identity, hub exposure, waiters — run `synapse doctor` instead;
`health` answers "is the hub up?", `doctor` answers "is my setup right?".

A refused WebSocket upgrade, including an HTTP `403` from a mismatched tunnel
Host authority, returns `1` without a traceback. Check the forwarded port and
destination as described in [troubleshooting](troubleshooting.md#a-websocket-handshake-fails-through-an-ssh-tunnel).

## Selecting the hub

Every client command talks to `ws://localhost:8876` by default. To point the
whole CLI at another hub — a remote coordinator, or a second local hub on another
port — set `SYNAPSE_URI` once instead of passing `--uri` to each command:

```bash
export SYNAPSE_URI=ws://coordinator.internal:8876
synapse who            # queries the hub named by SYNAPSE_URI
synapse board          # so does every other command
```

An explicit `--uri` on a single command overrides the environment for that call,
and unsetting `SYNAPSE_URI` (or leaving it blank) restores the loopback default.
The test suite sets `SYNAPSE_URI` to a closed loopback port before any test runs,
so a command that omits `--uri` is refused there and cannot reach a hub already
running on the machine. A test that needs the built-in default unsets the variable.
The companion `SYNAPSE_TOKEN` supplies the shared secret for a secured hub the
same way.

## Worker options

```bash
synapse worker --name FAST --provider ollama --model gemma3:4b
synapse worker --name OFFLINE --provider rule
synapse worker --name TIER --provider tiered --model small --heavy-model big
synapse worker --prefix remanentia/ --name FAST --provider rule
```

For [paid providers](provider_pricing.md), a dispatched request keeps its
budget reservation if the response fails. The worker rejects responses over
8 MiB and incomplete HTTP bodies. It does not retry the request. See
[provider response handling](provider_matrix.md#response-handling).

A `tiered` worker classifies each request and routes trivial requests to a cheap
rule path and hard requests to the heavy model.

The `ollama` and `tiered` providers reach only the model endpoints the operator
declares as local. Each HTTP tier's base URL is checked when the worker starts,
and an undeclared one is a configuration error (exit 2). The declaration is an
owner-only JSON file, read without following a symlink:

```json
{"schema": "synapse-local-endpoints.v1", "endpoints": ["http://ml350-host:11434/v1"]}
```

`--local-endpoints FILE` names it; by default it is
`$XDG_CONFIG_HOME/synapse/local-endpoints.json` (or `~/.config/synapse/…`). When
no file exists, only the local Ollama default (`http://localhost:11434/v1` and its
`127.0.0.1` form) is declared, so a default setup keeps working. Matching is exact
on scheme, host and port after normalisation (case, default ports, a trailing
slash), and on the path up to a `/` boundary. Loopback is never assumed to be
local: a gateway on `localhost` can forward to a paid API, so it counts only when
it is listed, and a listed endpoint that forwards to a paid API is the operator's
responsibility. A hosted model is reached only through a named paid profile, with
`--allow-paid-api`, a budget and a quote.

`--prefix` is prepended to `--name` to form the identity the worker registers
under (here `remanentia/FAST`), so the same role can run under several projects on
one hub without a name clash. `synapse team --prefix remanentia/` namespaces a
whole team the same way; address a namespaced worker by its full identity, for
example `synapse send --target remanentia/FAST "status?"`.
The team launcher keeps hub and worker logs on the launching terminal and
closes their standard input. Interact with the workers through the hub.

## Observing

`synapse pid-monitor` reads bounded, same-user Linux process metadata and tmux
pane associations without changing processes, sessions, claims, or leases.
Kernel process state is not evidence that an agent is working. Missing or
incomplete observations carry explicit status values.

```bash
synapse pid-monitor --json
synapse pid-monitor --pid 1234 --pid 5678 --samples 3 --json
```

Use actual process IDs with repeatable `--pid`; `--samples` accepts 1–3600
snapshots, two seconds apart. `--tmux-socket PATH` selects an existing socket
and never creates a tmux server. Local `--paths` grants working-directory
observation; `--context` grants inspection of open Codex context pathnames.
`--context-root PATH` selects their allowed root and still requires
`--context`. No transcript contents, process command lines, or process
environments are read.

A local run also counts each row's process under `accounting`: birth, owner,
executable path, CPU seconds, memory, swap, GPU memory when `nvidia-smi` lists
the process, priority and child PIDs. On Linux and Windows, `tree_pids` starts
with the bound process and lists at most 64 distinct PIDs in breadth-first
order. A list of 64 may omit more descendants. Linux retries an entirely
unreadable process table on the next sample. Every counter has a status that says
whether it was observed. `memory_guarantee` is always `none`: a resident size
or a working set is a reading, not a limit. One `nvidia-smi` query serves every
row of an observation. A row that the accounting budget does not reach says
`unavailable`. On Windows the command reads explicit `--pid` values only, has
no swap reading, and binds a virtual-environment launcher to its one
interpreter child, so the working set is the interpreter's.

Alternatively, `--dashboard-port PORT --token-file FILE` reads the shared
loopback dashboard observation. The token file must be owner-only; dashboard
observer grants determine disclosure. Do not combine this mode with local
`--pid`, `--tmux-socket`, `--paths`, `--context`, or `--context-root`
selectors. The dashboard observation carries no accounting, because observer
grants cover directory and context pathnames only. This command provides
observation only, not process termination.

`synapse listen` streams chat (and optional presence) until it stops. It declares
the wake capability `passive`, because it prints what it receives and never acts
on it: the hub's delivery receipts say "passive receiver" for it, and `who`, `doctor`
and the dashboard read it as presence, not as an agent. An intentional
stop with Ctrl+C or at the requested message limit exits `0`. If the hub
refuses the name (close `4009` name conflict, including after the welcome
handshake) or the socket dies for any other hub-initiated reason while listening,
the process exits **nonzero** and prints the close code and reason via the same
connect-failure wording as `send`. There is no silent dead listener: a lost
connection never leaves the process advertised as a healthy long-running listen
with exit `0`.

Use `--max-messages N` to stop after the listener prints N chat or presence
updates. With `--for`, only matching chats and broadcasts count. Without a
limit the listener keeps running. Use `0` to check the connection through the
250 ms interval after welcome. The probe prints connection diagnostics and
suppresses chat and presence. It exits with an error if the hub disconnects
during that interval.

```bash
synapse listen --name USER
synapse listen --name WATCH --for USER --max-messages 3
synapse listen --name PROBE --max-messages 0
synapse board
synapse manifest
synapse directory --task-class chat --json
synapse route-task TASK-1 --limit 3 --event-store ./synapse.db --json
synapse resource-bids TASK-1 --resource-kind gpu --json
synapse memory-recall ./synapse.db "transport handoff" --json
synapse a2a-card --endpoint-url https://agent.example.com/a2a/v1
synapse a2a-conformance --json
synapse a2a-serve --endpoint-url http://127.0.0.1:8877
synapse a2a-serve --endpoint-url http://127.0.0.1:8877 --bearer-auth --a2a-token-file ~/.config/synapse/a2a-token --state-file ./a2a-state.json
synapse a2a-serve --endpoint-url http://127.0.0.1:8877 --task-timeout 300 --subscribe-timeout 1
synapse relay ./feed.ndjson --cursor ./feed.cursor
synapse compact ./synapse.db --all --max-checkpoints-per-task 3 --archive-report ./compact-report.html
synapse compact ./synapse.db --floor-seq 142 --drop-corrupt --archive-report ./corrupt-recovery.html
synapse event-query ./synapse.db "task TASK-1 timeline"
synapse event-query ./synapse.db "conflicts at seq 120" --json
synapse event-query ./synapse.db "channel ops between seq 1 999999"
synapse event-query ./synapse.db "receipts ALICE" --json
synapse event-query ./synapse.db "universal-receipts all" --json
synapse event-query ./synapse.db "native-messages all"
synapse event-query ./synapse.db 'timeline("TASK-1").'
synapse event-query ./synapse.db 'MATCH (task:TASK {id:"TASK-1"}) RETURN timeline'
synapse postmortem ./synapse.db TASK-1
synapse debug ./synapse.db --fork-at 142
synapse debug ./synapse.db --task TASK-1 --fork-at 142 --set status=blocked --json
synapse reproduce ./synapse.db TASK-1
synapse reproduce ./synapse.db TASK-1 --expect 9f2c… --json
synapse causality causes ./synapse.db 142
synapse causality effects ./synapse.db 118 --json
synapse causality counterfactual ./synapse.db 96
synapse causality contention ./synapse.db      # who should yield on overlapping live claims
synapse causality causes ./hub.db peer:96 --peer peer=./peer-hub.db   # federated, HUB:SEQ refs
synapse causality causes ./hub.db peer:96 --peer peer=./peer-hub.db --clock-skew peer=-6.4
synapse causality causes ./hub.db peer:96 --peer peer=./peer-hub.db --dot  # Graphviz, cluster per hub
synapse causality otel ./synapse.db --out spans.json                  # OpenTelemetry projection
synapse causality otel ./synapse.db --endpoint http://127.0.0.1:4318/v1/traces  # OTLP push [otel]
synapse causality otel ./synapse.db --out s.json --filter T1 --service-name hub-eu  # named tasks only
synapse causality otel ./synapse.db --out s.json --correlate          # + model usage and claim denials
synapse causality health ./synapse.db                                 # orphaned/dangling/stale claims
synapse merkle root ./synapse.db
synapse merkle prove ./synapse.db 142 --json > proof.json
synapse merkle verify proof.json --expect 9f2c…
synapse merkle verify proof.json --json
synapse merkle keygen ~/synapse/hub-receipt.key   # receipt-signing keypair (private + PATH.pub)
synapse reliability ./synapse.db
synapse accounting record --name alpha --task TASK-1 --model claude-opus-4-8 --input-tokens 1200 --output-tokens 300
synapse accounting report ./synapse.db --pricing pricing.json --budget budget.json
synapse approval request --name dev --subject TASK-1 --reason "needs human sign-off"
synapse approval decide --name ceo --subject TASK-1 --approve --reason "ship it"
synapse approval status ./synapse.db --pending
synapse verdict record --name lab/reviewer --task STUDY --namespace lab --subject HEX --outcome accepted --input RAWHEX --author lab/writer --sequence 1
synapse verdict correct --name lab/writer --task STUDY --namespace lab --corrects RAWHEX --replacement NEWHEX --reason "re-exported"
synapse verdict status ./synapse.db --json
synapse ttl-advice ./synapse.db
synapse ingest ./synapse.db --cursor ./ingest.cursor    # drain new events as JSON lines, resumable
synapse multihub observe --peer-db ./peer.db --json     # fold a peer hub's log offline
synapse multihub follow --peer-uri ws://peer:8876       # pull a peer's board over a connection
synapse multihub follow --peer-uri wss://peer:8877 --pin sha256:HEX  # pin a self-signed TLS peer

# Serve authenticated multi-hub frames and use pinned client-auth routes.
synapse hub --tls-certfile hub.pem --tls-keyfile hub.key \
  --multihub-serving-policy serving.json \
  --multihub-client-certfile client.pem --multihub-client-keyfile client.key \
  --relay-peer syn-owner=wss://owner:8876 --relay-peer-pin syn-owner=sha256:HEX
# serving.json, its federation store, and client CA must be service-owned 0400/0600 files
synapse supervisor --idle-seconds 300 --history-multiplier 3
synapse capability-card keygen --key-id PROJECT:worker:v1 --private-out ./card.pem --agent PROJECT/worker --project PROJECT --trust ./card-trust.json
synapse capability-card sign ./card.json --key ./card.pem --key-id PROJECT:worker:v1 --sequence 1 --out ./signed-card.json
synapse capability-card verify ./signed-card.json --trust ./card-trust.json --json
```

`synapse manifest` prints live capability cards advertised by connected agents.
When a card carries capability contracts, the readable output includes the
contract count while JSON surfaces such as the MCP manifest resource, A2A Agent
Card metadata, and dashboard snapshot retain the full `contracts` entries with
`task_class`, `input_schema`, `output_schema`, `preconditions`, and
`postconditions`.

`synapse capability-card keygen|sign|verify` manages a separate Ed25519
advertisement-signing profile. `keygen` writes an owner-only private key and can
enrol the public key into an explicitly agent/project-scoped trust bundle; `sign`
emits strict canonical JSON without overwriting an output; `verify` performs a
one-shot check without consuming live replay history. A worker opts in with
`--capability-card-key`, `--capability-card-key-id`, and
`--capability-card-project`; a hub opts in with `--capability-card-trust` and
bounded clock/history controls. Results are advisory and visible on every card;
unsigned cards remain `missing_signature`, and live replay/downgrade history is
currently in memory.

`synapse directory` builds a read-only capability directory from the live
manifest plus resource offers from the state snapshot. It supports `--agent`,
`--task-class`, `--skill`, `--resource-kind`, and `--json`. The directory is
discovery metadata only: it helps route or review work, but it does not reserve
capacity, authorize execution, or certify trust.

`synapse route-task TASK-1` fetches the board, manifest, and state snapshots and
returns advisory routing recommendations for that board task. The scorer is
local and deterministic: task-class matches rank first, skill matches and card
description overlap add explainable evidence, and cards with contracts carry a
small evidence bonus. `--event-store ./synapse.db` optionally adds observed
capability evidence from positive release-receipt assessment notes in the
durable log, preserving the source task id and event sequence for review.
`--include-zero` shows unmatched agents for diagnostics; no route recommendation
claims the task, changes `suggested_owner`, reserves capacity, grades an agent,
or certifies trust.

`synapse resource-bids TASK-1` fetches the same board, manifest, and state
snapshots, then ranks live resource offers for the board task. The scorer is
local and deterministic: requested resource kind, capacity, provider task-class
matches, skill tags, provider description overlap, resource kind/name overlap,
and matching metadata all appear as reason codes in the output. `--resource-kind`
filters offers before scoring, `--include-zero` keeps diagnostic candidates, and
`--json` prints the stable report. A resource bid is a marketplace-style
directory hint only: it does not reserve capacity, authorize execution, mutate
the board, or certify provider trust.

`synapse memory-recall DB QUERY` reads the same local SQLite event store and
returns deterministic recall hits over durable memory records. The projection
uses findings, checkpoints, and handoffs, ignores recall-query telemetry, and
keeps each hit tied to its source sequence, timestamp, event kind, source field,
task id, actor, evidence reference, score, and matched tokens. `--since-seq`
limits the read to records above a cursor, `--limit` bounds output, and `--json`
prints the stable machine-readable report. This is local event-log projection:
it does not create external embeddings, contact a service, certify truth, or
mutate hub state.

`synapse feed read --name NAME --consumer CONSUMER --kind finding [--kind
chat_marker]` asks the live hub, over the consumer's own authenticated
connection, for one page of its forward event feed; it never opens the hub's
journal. A first read leaves `--after`, `--hub-id` and `--instance` out; every
later read passes the `next_after`, `hub_id` and `journal_instance` of the page
before. `--limit` is 1 to 500 rows. `synapse feed ack --hub-id ID --instance
INSTANCE --seq SEQ` then records that the consumer has ingested every row
through `SEQ`. The consumer is the connection itself or one of its roles. Both
print the hub's answer as JSON and exit `0` when it served the page or kept the
ack, `1` when it refused (the reason is in `error`, including an access-control
denial), and `2` when the hub could not be reached or gave no answer in
`--timeout` seconds. `synapse feed bind --kind KIND --digest SHA256 [--seq SEQ --legacy-seq SEQ]`
binds a consumer that kept only a legacy position: `--digest` is the
`payload_sha256` of the last row it ingested, `--seq` that row's sequence and
`--legacy-seq` its legacy cursor, both or neither; without them the hub binds at
the one row with that digest. It exits like `read` and `ack`, and with `2` when
only one of `--seq` and `--legacy-seq` is given. The hub needs a journal (`--db`)
and a configured `--hub-id`; the grant and the refusals are in
[The forward event feed](protocol.md#the-forward-event-feed). The hub serves
as `chat_marker` the chat that begins with `Finding:` or `Decision:`, or with the
markers named by `synapse hub --feed-chat-marker TEXT` (repeatable, replacing
those two); a marker the feed could not serve stops the hub with exit `2` before
it opens its journal.

`synapse supervisor` watches the shared board and re-offers stalled plan tasks.
The fixed `--idle-seconds` threshold remains the operator ceiling. By default the
supervisor can lower the effective threshold when completed tasks on the board
show enough faster progress cadence; `--history-multiplier`,
`--min-history-samples`, and `--min-predictive-idle-seconds` tune that heuristic,
and `--no-predictive-stall` disables it. This is local board evidence, not a
claim that a worker process has failed.

`synapse compact` is an offline maintenance command for the SQLite event store
created by `synapse hub --db`. Any run that removes event-log rows
(`--max-checkpoints-per-task`, `--finding-grace-seconds`, `--drop-corrupt`) or
releases feed consumers (`--past-feed-acks`, `--release-feed-consumer`) needs
either `--floor-seq <seq>` (the lowest sequence every read-side consumer has
ingested) or `--all` (only when the whole log is settled). When only outbox
options (`--settled-outbox-seconds` and/or `--undelivered-receipt-ttl-seconds`)
are given, no event row is touched and the floor may be omitted. A feed
consumer that has acknowledged rows (`synapse feed ack`)
holds the floor at its highest acknowledgement: the command applies the lower
floor and prints the consumers that held it. `--release-feed-consumer NAME`
(repeatable) leaves one consumer, such as one that is gone, out of the floor in
this run and every later one, until that consumer acknowledges again; a name
that holds no acknowledgement is refused before anything is written or
deleted. `--past-feed-acks` compacts past every consumer. Both print the
consumers passed. A run that removes a row, or passes a consumer,
journals the floor it applied, and a feed page whose cursor lies below that floor
reports the gap. `--archive-report PATH` writes an owner-only static HTML report
from the pre-compaction event snapshot, then records the actual checkpoint,
finding, corrupt-row, settled-outbox removal, and waiting-receipt retirement
counts from the compaction run.
`--undelivered-receipt-ttl-seconds S` retires waiting `delivery_receipt_outbox`
rows whose creation timestamp is older than `S` seconds (for example `604800`
for seven days) by stamping `retired_at` and `retired_reason = sender_inactive_ttl`
without deleting `events` or `delivery_receipts`; newly retired rows stay as
tombstones until `--settled-outbox-seconds` prunes them.
`--settled-outbox-seconds S` removes already-settled `operation_outbox` and
`delivery_receipt_outbox` rows (delivered or retired) whose settlement timestamp
is older than `S` seconds while keeping active pending outbox rows, `events`,
`operations`, and `delivery_receipts` intact. A malformed stored row is read as
a safe `corrupt_event` marker containing its sequence, validation reasons, and a
SHA-256 payload digest — never the raw stored payload. A hub recovered around any
such row reports degraded health and refuses every mutation while keeping
read/query/heartbeat paths available for diagnosis.

Removing a quarantined row is always explicit: pass `--drop-corrupt` plus the
settled `--floor-seq` (or `--all` only when every consumer has settled the entire
log). `--drop-corrupt` requires `--archive-report`, ensuring the safe digest and
reasons survive deletion. The command writes a `Planned compaction` archive
before changing SQLite, then atomically replaces it with the completed result;
an archive-write failure leaves every row intact. Restart the hub after the
offline repair and confirm
`journal_corrupt_rows` is `0` before resuming writes. The report includes event-kind
counts, board tasks, release receipt notes, and a bounded coordination timeline;
`--archive-report-limit N` controls the row cap for bounded sections.

`synapse event-query` is a temporal event-log query command for the same SQLite
event store. It supports `task <id> timeline`, `task <id> at seq <n>`,
`task <id> at time <seconds>`, `path <path> between <start> <end>`,
`channel <id> between seq|time <start> <end>`, `conflicts at seq|time <n>`, and
`receipts <agent|target|all>` for the durable delivery-receipt ledger. Use
`universal-receipts <selector|all>` for the first-class receipt view across
claim/release evidence, delivery, sandbox-run, policy, approval, operator-relay,
cross-hub, A2A-validation, and postmortem receipt families.
Federation receipts also include durable multi-hub equivocation quarantines and
explicit recoveries. The quarantine record exposes peer id, sequence, both event
fingerprints (or, for a changed journal instance, both instance digests), detection
metadata, its cause (`equivocation` or `journal_instance_changed`), and status, but
never the conflicting payload;
`synapse event-query DB "universal-receipts PEER" --json` is the forensic read.
Channel queries return metadata-only records so private-channel bodies are not
printed by this forensic path. Receipt queries return the requested, immediate,
deferred, and expired delivery-receipt audit events that involve the selected
participant. Universal receipt queries return the shared receipt shape with the
source event kind and real event-log sequence. It also accepts prototype aliases over the same
model: Datalog-like `timeline("TASK").`, `state("TASK", seq, 120).`,
`touches("src/auth.py", 0, 9999999999).`, `channel("ops", seq, 1, 99).`,
`receipts("AGENT").`, `universal_receipts("all").`,
`conflicts(seq, 120).`, plus
Cypher-like `MATCH (task:TASK {id:"TASK"}) RETURN timeline` and related
`AT`/`BETWEEN` forms. It is read-only forensic evidence: it reconstructs what
the event log said at a sequence or timestamp, but it does not contact the live
hub or certify that a merge is safe.

Queries read selectively rather than loading the whole store. Each query pushes
its sequence/time window and the event kinds it needs into SQLite, so a query
deserialises only candidate rows even as a dogfood event log grows large — the
result is identical to a full scan because the loaded window always contains
every event the query keeps. Memory is bounded by the query window, not the log
size: a point-in-time query (`at seq|time`) never loads events after its cutoff,
and a range query (`between`) loads only its window. `--limit N` additionally
caps the printed output to the most recent `N` records (and conflict pairs); it
bounds output, not the reconstruction, so task-state and conflict results stay
correct.

`synapse postmortem ./synapse.db TASK-1` builds a replayable postmortem from the
same event store. The Markdown or `--json` report lists the task timeline,
observed owners, release events, assessment evidence, reconstructed path-overlap
conflicts, and candidate unanswered messages that mention the task id. Candidate
unanswered messages are an audit signal only: the log proves the directed chat
and the absence of a later matching chat reply, not intent or off-channel
communication.

`synapse debug ./synapse.db --fork-at 142` forks a task's reconstructed state at
a sequence point. It folds the durable log back into the exact claim state the
task held as of that sequence — owner, status, declared paths, and the saved
resume checkpoint — then prints the resume manifest an agent would pick up if the
task were rewound there, alongside the events that really happened after the fork
point. The task is inferred from the claim snapshot or release recorded at that
sequence, or named with `--task`. Any other event there names no task, even a chat
whose frame carries a `task_id`, so the command then asks for `--task` and exits
`2`. `--set FIELD=VALUE` overrides a resume field (`owner`, `note`,
`status`, `data_ref`, `worktree`, `checkpoint`) on the manifest only. It is a
read-only what-if: the hub runs no task, so nothing is executed or changed. Exit
status is `0` when the task held a live claim at the fork point, `1` when it did
not (released or never claimed — nothing to fork), and `2` on a bad argument or a
missing store.

`synapse reproduce ./synapse.db TASK-1` fingerprints a task's authoritative
history. Because hub state is a pure fold of an append-only log, a task's claim
snapshots and releases must replay to the same state on every machine; this
command canonicalises that slice and hashes it into a stable SHA-256 digest, so
two operators — or two federated hubs — holding the same history derive the same
digest. `--expect DIGEST` gates on a known-good value (exit `1` on mismatch, like
a release-receipt check); a task with no authoritative events exits `2`.

`synapse causality causes ./synapse.db 142` traces coordination causality over
the event log. It folds the durable log into a directed acyclic graph of three
recorded relations — a task's own lifecycle (claim before update before release),
a declared `depends_on` satisfied by the dependency's completion, and a release
that let a later, path-overlapping claim proceed — then answers against an event
sequence: `causes` returns the events upstream of it, `effects` the events it
enabled downstream, and `counterfactual` the downstream events whose recorded
cause traces back through it and so would lose all support if it were removed.
This is coordination causality inferred from recorded scheduling semantics, not
statistical causal discovery and not program-trace causality; every edge is
backed by a concrete event, and the counterfactual is a structural what-if over
the inferred graph, not a claim that the work would never have happened another
way. Exit status is `0` when the sequence names a coordination event, `1` when it
does not, and `2` on an unknown direction or a missing store.

`synapse causality contention ./synapse.db` takes no sequence: it finds every
pair of overlapping live claims — different owners, same worktree, path scopes
that intersect (an empty scope means the whole tree) — and weighs each contender
by what its task gates downstream: the distinct tasks causally reachable from
any of its recorded events, plus its declared dependents (transitively) that
have not completed. The contender whose task gates less is advised to yield;
on an equal count the later claim yields, so first-come precedence breaks the
tie. The advice is advisory only — no claim is preempted, nothing contacts a
live hub — and each recommendation prints with both standings and its reason
(`--json` for the machine shape). The exit code doubles as a collision signal:
`0` when no live claims overlap, `1` when at least one pair does, `2` on a
missing store.

A worked example. Alice claims `src/parser.py` for `parser-rework`, which three
declared tasks (`grammar-tests`, `error-recovery`, `docs-refresh`) depend on;
Bob later claims the whole `src/` scope for `lint-sweep`, on which only
`lint-config` depends. The scopes intersect in the same worktree, so the pair
contends — and because Alice's task gates three downstream tasks against Bob's
one, the advice names Bob's claim as the lighter one:

```console
$ synapse causality contention ./synapse.db
# Contention: 1 overlapping live claim pair(s)

## lint-sweep (bob) should yield to parser-rework (alice)
- reason: parser-rework blocks 3 downstream task(s) versus 1; the lighter claim yields
- keeps: parser-rework (alice, seq 7) blocks 3 downstream task(s): docs-refresh, error-recovery, grammar-tests
- yields: lint-sweep (bob, seq 8) blocks 1 downstream task(s): lint-config
- advisory only: no claim is preempted; coordinate the yield explicitly
$ echo $?
1
```

Had both tasks gated the same count, the later claim (Bob's, higher sequence)
would still be the one advised to yield — first-come precedence breaks ties.
Acting on the advice stays explicit: Bob releases his claim (or narrows its
paths so the scopes no longer intersect) and re-claims once Alice releases.

With `--peer HUB=PATH` (repeatable) the sequence queries trace causality
*across federated hubs*: the named hubs' logs merge in the deterministic
multi-hub order (timestamp, then hub id, then sequence — the same order the
multi-hub read side folds), every event keeps its global identity `hub:seq`,
and the three recorded relations are derived over that merged order. An edge
whose endpoints two different hubs authored is tagged `federation`, with the
recorded relation it derives from kept as its basis — a dependency completed
on one hub and claimed on another renders as `federation:dependency`. Events
are addressed as `HUB:SEQ`; a plain `SEQ` means the primary DB's hub, whose id
defaults to the DB file name and can be set with `--hub-id`. Honest scope:
within one hub, precedence is the hub's own monotonic sequence —
authoritative; across hubs there is no shared sequence, so the merged order
falls back to event timestamps, and a federation edge is clock-ordered
evidence, only as good as the hubs' clock agreement. Like the multi-hub fold,
the query observes and grants nothing.

For encrypted logs, `--db-key-file FILE` applies to the primary database and
every `--peer`. They must all use the same SQLCipher key. If any log rejects
that key, the command exits with code 2 without printing a partial graph.

When a live probe has measured clock skew for a hub, annotate the offline
causality report with `--clock-skew HUB=SECONDS`. Values are local-minus-peer
seconds; positive means the local clock was ahead of that hub. The default
warning threshold is 5 seconds and can be changed with `--skew-warn-seconds`.
Warnings appear as a `## Clock skew warnings` section in Markdown, a
`clock_skew` object in `--json`, and comments in `--dot`; they do not alter the
graph, they mark the timestamp evidence as outside the operator's bound.

A worked cross-hub example: `eu-hub` completes and releases
`schema-migration`; `us-hub` declares `api-rollout` depending on it and
claims it. The claim on `us-hub` traces its cause across the hub boundary to
the release on `eu-hub`:

```console
$ synapse causality causes ./eu-hub.db us-hub:2 --peer us-hub=./us-hub.db
# Federated causality (causes): us-hub:2

- Hubs: eu-hub, us-hub
- Event: us-hub:2 kind=claim task=api-rollout owner=us/worker status=claimed
- Direct causes: 2
- Transitive: 5

## Direct causes
- [federation:dependency] eu-hub:4 kind=release — task api-rollout depends on schema-migration
- [lifecycle] us-hub:1 kind=ledger_task — ledger_task → claim

## Transitive
- eu-hub:1 kind=ledger_task task=schema-migration
- eu-hub:2 kind=claim task=schema-migration owner=eu/reviewer status=claimed
- eu-hub:3 kind=task_update task=schema-migration owner=eu/reviewer status=done
- eu-hub:4 kind=release task=schema-migration
- us-hub:1 kind=ledger_task task=api-rollout
```

With `--dot` the same federated answer renders as a Graphviz digraph: every
hub becomes a cluster, so an edge *inside* a cluster is same-hub causality
and an edge *crossing* cluster boundaries is a federation edge — drawn in
colour and labelled with its basis. The rendered edges are the query's
induced subgraph (also carried in the JSON as `edges`), so the picture shows
the whole causal neighbourhood, not just the one-hop links; the queried node
is double-bordered and a counterfactual's unsupported descendants are
dashed. Replayed against the same two stores (`dot -Tsvg` renders it):

```console
$ synapse causality causes ./eu-hub.db us-hub:2 --peer us-hub=./us-hub.db --dot
digraph federated_causality {
  ...
  subgraph cluster_0 {
    label="eu-hub";
    "eu-hub:4" [label="eu-hub:4\nrelease schema-migration", shape=box];
    ...
  }
  subgraph cluster_1 {
    label="us-hub";
    "us-hub:2" [label="us-hub:2\nclaim api-rollout", shape=box, peripheries=2];
    ...
  }
  "eu-hub:3" -> "eu-hub:4" [label="lifecycle"];
  "eu-hub:4" -> "us-hub:2" [label="federation:dependency", color=blue];
}
```

`contention` stays single-hub (`--peer` is refused there): yield advice
weighs one hub's *live* claims, and claims are never granted across hubs.
Exit codes are unchanged — `2` additionally covers a malformed `--peer`
spec, a duplicate hub id, or a reference naming an unmerged hub; `--dot`
without `--peer` is refused, and `--dot` excludes `--json`.

`synapse causality otel ./synapse.db --out spans.json` projects the whole
graph onto **OpenTelemetry spans**: one trace per task (root span covering the
task's recorded lifetime), one child span per coordination event, and — the
part that carries the causality — a span *link* on every event a recorded
`dependency` or `contention` edge enabled, pointing at the causing event's
span in the other task's trace. "This claim proceeded because that release
freed its paths" renders as a first-class link in any trace viewer. Ids are
deterministic SHA-256 derivations of the task id and event sequence, so
re-exporting the same log yields identical spans and cross-task links always
resolve. `--out FILE` writes the span records as JSON with no extra
dependency; `--endpoint URL` pushes real OTLP over HTTP to a collector's full
traces URL (typically `http://host:4318/v1/traces`) and needs the optional
extra: `pip install 'synapse-channel[otel]'`. Exactly one of the two is
required; a failed push exits `2` with the exporter's verdict rather than
pretending success, and taskless events are counted in the summary line, not
silently dropped. Replayed against a real hub log and a real OTLP collector
(`otel/opentelemetry-collector`, debug exporter):

```console
$ synapse causality otel ./synapse.db --endpoint http://127.0.0.1:4318/v1/traces
exported 5 span(s) across 1 trace(s) to http://127.0.0.1:4318/v1/traces
```

The collector's log confirms the batch (`service.name=synapse-channel`,
`spans: 5`). Timestamps are the hub's own event timestamps; the projection is
read-only and, like every causality mode, contacts no live hub.

Three flags shape the projection. `--service-name NAME` overrides the
`service.name` resource on the exported spans (default `synapse-channel`), so
several hubs exporting into one observability tenant stay distinguishable.
`--filter TASK_ID` (repeatable) projects only the named tasks' traces and
*refuses* a task the log does not record; links pointing at excluded tasks are
kept with deterministic ids. Correlation needs another export of the same
journal containing the linked spans and a collector that retains and indexes
them. Exclusions are counted in the summary rather than silently truncated.
An event recording the task lifecycle's failure terminal (`failed`) projects
span status `ERROR` — as does a task root whose *final* recorded status is the
failure terminal — so failed coordination is visible at a glance in a trace
viewer; everything else stays `UNSET`, because the log records progress, not
success verdicts. Replayed against a real 333-task hub log:

```console
$ synapse causality otel ~/synapse/hub.db --out spans.json \
    --service-name workstation-hub --filter RELEASE-CHECK --max-nodes 0
exported 3 span(s) across 1 trace(s) to spans.json, 332 task(s) filtered out
```

`--correlate` adds the recorded facts an operator needs beside the
coordination spans, following correlation contract `synapse.correlation.v1`
(the exact attribute table is in the observability guide). Every usage note that `synapse accounting record` posted
becomes a point span `model usage <model>` in its task's trace, carrying the
OpenTelemetry GenAI attributes `gen_ai.request.model`,
`gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens` as integers, as
the conventions type them, plus the integer `synapse.usage.calls` and, when the
note recorded one, the float `synapse.usage.cost_usd`. Every durable claim
denial becomes a point span `claim denied <task>` with
`synapse.policy.decision=denied` and the recorded `synapse.policy.reason`.
A denial row stores only the SHA-256 of the task id,
so it is matched against the projected task ids and never guessed. Every
operation declaration becomes `operation <operation_id>`, spanning the
declaration and its last outcome or verification row, and those rows become
its children `operation outcome <state>` and `operation verified <effect>
<result>`. Prompts, completions, messages, tool arguments, operation targets,
observations and evidence digests are never read or emitted; the spans carry
only what the notes, denial rows and operation records recorded, which is
supplied evidence, not a provider bill. The exported resource names the
contract (`synapse.correlation.contract`) and the schema the attribute names
belong to (`https://opentelemetry.io/schemas/1.41.1`), and the JSON document
gains `correlation_contract`, `schema_url`, `uncorrelated_events`,
`filtered_out_events` and `unreadable_events`. Records that match no task the
log records with coordination events are counted as `N correlation record(s)
matched no task`; records of tasks that `--filter` excluded are counted apart,
as `N correlation record(s) of filtered-out tasks`; a usage note or operation
row that cannot be read is counted as `N correlation record(s) unreadable`.
None is silently dropped. They count toward `--max-nodes` like coordination
events.
Without the flag the projection, the JSON shape and the summary are
unchanged. `--correlate` belongs to the `otel` mode only; any other mode
refuses it with exit `2`.

`--watch` turns the one-shot export into live coordination observability:
the store is reread and the spans re-exported every `--interval` seconds
(default 2.0) until `--count` ticks ran (0 = until Ctrl-C, which stops the
watch cleanly). Each tick re-exports the selected retained history with stable
trace/span ids. Those ids allow correlation; the exporter does not require the
collector or backend to store duplicates only once. Qualify duplicate handling
and retention for the selected backend. A failing tick stops
the watch with exit `2`, exactly as a single export fails visibly:

```console
$ synapse causality otel ~/synapse/hub.db --out spans.json --watch --count 2 --interval 1 --max-nodes 0
exported 2582 span(s) across 338 trace(s) to spans.json
exported 2582 span(s) across 338 trace(s) to spans.json
```

`synapse causality health ./synapse.db` walks each task's recorded lifecycle
in the same causal graph and flags three shapes that usually mean coordination
went wrong: **orphaned claims** (a claim is its task's last recorded event —
claimed, then silence), **dangling dependencies** (a declared `depends_on`
whose task never completed, using exactly the completion predicate the
dependency-edge derivation uses, so the two never disagree), and **stale
claims** (claimed, never released, silent longer than `--stale-after` seconds,
default 3600). Ages are measured against the log's own final timestamp — never
the wall clock — so the assessment is deterministic and replayable. Exit `1`
signals at least one anomaly, mirroring `contention`; every signal is an
operator hint derived from recorded events, not a verdict — an orphaned claim
may simply be an agent mid-work. A task's declared dependencies are those its
latest plan event names: every plan event is a whole snapshot, so an update
that repeats a dependency is not a second declaration, and a dependency a later
plan event dropped is no longer flagged. Each unmet dependency is one row, at
the sequence of the task's first plan event that named it. The JSON row carries
`dependency_recorded`: `true` when the log holds the dependency task and it is
unfinished, `false` when the log holds no event of it, which a mistyped name
and a task outside the assessed window both produce; the Markdown line then
ends "and has no recorded event". Replayed against the real workstation hub log
(341 tasks), where it flagged 22 anomalies including a claim the session
itself was holding:

```console
$ synapse causality health ~/synapse/hub.db --max-nodes 0
# Causal health: 22 anomalies across 341 task(s)
...
## Orphaned claims (claimed, then silence)
- seq=4807 task=causality-health owner=SYNAPSE-CHANNEL/worker silent 238s
...
## Dangling dependencies (declared, never completed)
- seq=1532 task=director-ai-calib-gateb depends on remanentia-ms1-query-stream, which never completed
```

`--since TS` bounds the scan to events with `ts >= TS` — the focus control
for a large log, mirroring the trust graph's `--since`. Honest scope: a task
whose entire recorded lifecycle predates the window is not assessed, and a
window-straddling task is judged on the window's evidence only.

With `--watch` the assessment becomes a standing monitor: every
`--interval` seconds (default 2, `--count` bounds the ticks) the store is
reread and re-assessed, the first tick prints the full report as the
baseline, and every later tick prints **only the transitions** — `+ fact`
for a new anomaly, `- fact` for a cleared one — so a steady fleet stays
quiet and the scrollback reads as a timeline of what went wrong and what
recovered. The facts carry each anomaly's identity (kind, anchoring
sequence, task, owner) and deliberately omit the ages, which grow every
tick; `--json` streams the full report as one NDJSON line per tick
instead. A failing tick stops the watch with exit `2`, and a bounded watch
exits with the last tick's anomaly signal. Replayed against the live
workstation hub log: the baseline reported 31 anomalies across 405 tasks
and the following ticks stayed silent, exit `1` — the anomalies persist.

```console
$ synapse causality health ~/synapse/hub.db --watch --count 2 --max-nodes 0
# Causal health: 31 anomalies across 405 task(s)
...
$ echo $?
1
```

`synapse merkle root ./synapse.db` commits the durable event log to a single
Merkle root: a 32-byte fingerprint of every event, so two operators — or two
federated hubs — holding the same log derive the same root and a mismatch proves
the logs differ (`--expect ROOT` gates on a trusted value, `--through SEQ` commits
only up to a sequence). `synapse merkle prove ./synapse.db 142` emits an `O(log
n)` inclusion proof — the sibling hashes that reconstruct the root from one
event's leaf — and `synapse merkle verify proof.json` checks such a proof offline
with no event store, the light-client verification a follower runs against a
trusted root (`--expect ROOT` also pins the root). The tree follows RFC 6962
(Certificate Transparency): leaves and interior nodes carry distinct
domain-separation prefixes, so a leaf hash cannot be forged as an interior node.
The commitment proves what the log contains — integrity and inclusion — not the
semantic correctness of the coordination it records. `root`/`prove` exit `2` on a
missing store and `prove` exits `1` when no event has that sequence; `verify`
exits `0` valid, `1` on a bad proof or root mismatch, `2` on an unreadable file.
`verify` reports through its exit code and a stderr line by default; pass `--json`
to get a `{"valid", "seq", "root"}` verdict on stdout instead (with a `reason` when
invalid), matching the `--json` stdout payload that `root` and `prove` already
carry.

`synapse merkle keygen PATH` creates the hub deployment's receipt-signing
keypair: an Ed25519 private key at `PATH` (owner-only `0600`, never overwritten)
and its distributable public half at `PATH.pub` — a small JSON document whose
`key_id` is a fingerprint derived from the key material. The private key signs
receipt commitments (`synapse verify-release --signing-key`); the `.pub` file is
what verifiers pass to `synapse policy-check --trusted-signing-key`, so a third
party can check which hub attested a receipt's log state without access to the
live log. `keygen` exits `2` when either file already exists.

`synapse reliability ./synapse.db` builds evidence-only reliability memory from
the same event store. It counts stale claims, declared failed-check evidence,
broken handoff candidates, and reconstructed conflict pairs per owner. The
output is audit signals, not scores: it does not rank agents, assign trust
grades, or prove intent.

`synapse trust-graph ./synapse.db` projects the same evidence as a queryable
graph: typed edges between agent and task nodes — `positive_receipt` (from
positive release receipts tied to a prior board task), `stale_claim`,
`declared_failed_check`, `broken_handoff_candidate`, and one agent-to-agent
`conflict_pair` edge per reconstructed conflict — each carrying the event-log
sequence, timestamp, and evidence fields that created it. Focus a review with
`--agent NAME`, `--task ID`, or `--since TS` (the decay window: evidence older
than the timestamp drops out of the view without being deleted from the log),
and choose the projection with `--json` or `--dot` (Graphviz; agents are
ellipses, tasks boxes, conflicts dashed undirected edges). Like `reliability`,
it is evidence with provenance, not scores. Against a store holding one
positive receipt, one degraded receipt, a stale claim, an overlapping claim
pair, and an expired handoff:

```text
$ synapse trust-graph ./synapse.db
Trust graph: evidence with event-log provenance, not scores; authorship is as recorded in the local log and is not cryptographically verified here
generated_from_seq=7 as_of=100.000
nodes=8 edges=6

alpha -[positive_receipt seq=2]-> ROUTING: release receipt: evidence=pytest tests/test_routing.py -q
alpha -[declared_failed_check seq=3]-> ROUTING: release receipt: known_failures=mypy failed; epistemic_status=degraded
beta -[stale_claim seq=4]-> STALE: lease expired at 20.000 by as_of 100.000
alpha -[conflict_pair seq=6]-> beta: OVERLAP-A@alpha overlaps OVERLAP-B@beta
gamma -[broken_handoff_candidate seq=7]-> HANDOFF-BROKEN: handoff recipient had no later task update/checkpoint/release before lease expiry 30.000
gamma -[stale_claim seq=7]-> HANDOFF-BROKEN: lease expired at 30.000 by as_of 100.000
```

Piping `--dot` into Graphviz (`synapse trust-graph ./synapse.db --dot | dot
-Tsvg -o trust.svg`) draws the same evidence for a review meeting; every edge
label keeps the `seq` pointer back to the log.

`synapse cross-repo ~/code` widens coordination from one repository to the
whole checkout tree. It scans every immediate subdirectory of the root for
dependency manifests — `pyproject.toml`, `Cargo.toml`, `package.json`,
`go.mod` — and CODEOWNERS files, and composes them into a graph: a
`dependency` edge where one repository's manifest names a package another
scanned repository declares (external dependencies create no edge), and a
`shared_owner` edge where two repositories cite the same CODEOWNERS handle. A
manifest that exists but cannot be parsed is reported as a problem, never
silently skipped.
With `--db` the live claims of a hub event log join the graph — a claim's
`worktree` is its repository — and with `--repo` the report focuses on one
repository and the exit code becomes a coordination signal: `1` when a live
claim exists in a repository connected to the focus by a dependency edge,
answering *"is anyone working right now in a repository mine depends on, or
one that depends on mine?"* before a cross-cutting change starts. Against a
tree where `consumer` declares a dependency on the package `provider`
publishes, with live claims in both:

```text
$ synapse cross-repo ./org --db ./synapse.db --repo consumer
Cross-repository dependency graph: declaration-level evidence, advisory only
root=./org repositories=3 edges=2 focus=consumer

consumer -[dependency]-> provider: consumer depends on provider-pkg (python) provided by provider
consumer -[shared_owner]-> provider: consumer and provider share owner(s) @org/platform

Live claims
provider [depends_on] PROV-1@agent-a seq=1 paths=src/thing.py
consumer [self] CONS-1@agent-b seq=2 paths=src/thing.py
```

The command exits `1` here because `provider` — a repository the focus
depends on — holds a live claim. `--json` emits the graph as data and
`--dot` a Graphviz digraph (the focus double-bordered, repositories holding
live claims labelled with their count, shared-owner edges dashed,
version-conflict edges red). Like every analysis surface it is
declaration-level, advisory evidence: it reads manifests and the log,
resolves nothing, and decides nothing.

The graph also flags declared version constraints that can never be
satisfied together. Every package two or more scanned repositories consume —
including external packages that create no dependency edge — is checked
pairwise, and a `version_conflict` edge appears when the constraints are
*provably* disjoint: no version lies in both declared ranges. When
`consumer` pins `httpx>=0.27` while `provider` pins `httpx<0.25`:

```text
$ synapse cross-repo ./org
Cross-repository dependency graph: declaration-level evidence, advisory only
root=org repositories=2 edges=3

consumer -[dependency]-> provider: consumer depends on provider-pkg (python) provided by provider
consumer -[shared_owner]-> provider: consumer and provider share owner(s) @org/platform
consumer -[version_conflict]-> provider: consumer pins httpx '>=0.27' but provider pins '<0.25' (python)
```

The comparison is deliberately conservative so a flagged conflict is always
defensible: it models PEP 440 specifier sets, Cargo requirements, and npm
semver ranges over plain numeric release versions, and anything outside
that bounded model — pre-release or epoch segments, unrecognised
operators — never claims a conflict. Direct URL references stay
uncompared when their reference text differs. Hexadecimal revisions are not
proof of resolved commit identities, and fragments may select different package
directories. Identical parsed reference declarations match as text; this does
not establish the resolved artifact, package version or availability.
Cargo and npm partial comparators expand omitted components: `=1.2` spans
the `1.2` release prefix, `<=1.2` extends up to `<1.3.0`, and `>1.2` starts
at `>=1.3.0`. Fully specified versions retain their exact comparator semantics.
PEP 440 exclusions
(`!=`) are ignored, which can only suppress a claim, never invent one.
`go.mod` requirements are never compared: a Go requirement is a minimum
that minimal version selection reconciles, and a different major version is
a different module path. This stays declaration-level satisfiability — not
a resolver: no lockfiles, no transitive closure, no knowledge of which
versions are actually published.

`--suggest-resolution` turns each detected conflict into actionable advice:
for every provably conflicting package it intersects **all** consumers'
declared ranges (the same bounded interval model, so advice and detection
never disagree) and names which single repository's declaration is the
**odd one out** — the one whose removal leaves every other consumer a
common range, rendered so the operator sees what the rest already agree
on. When a concrete version inside that remainder is already named by one
of the remaining declarations (an inclusive `==`, `>=`, or `<=` bound),
the advice says so — a pin lifted from a manifest some consumer already
wrote, never invented, because the scanner reads manifests, not package
indexes, and cannot know what an index publishes. When no single
declaration is the outlier the constraints split into
mutually disjoint camps, and the advice says so instead of guessing;
declarations outside the bounded model are listed as unassessed, never
silently skipped. Advisory text only — nothing rewrites a manifest.
Replayed against the real GOTM checkout tree, where it named both sides of
a `cryptography` standoff and honestly refused the nine-way
`scpn-studio-platform` split:

```text
$ synapse cross-repo ~/code --suggest-resolution
...
### python cryptography
- DIRECTOR-AI declares '>=42,<49' (pyproject.toml)
- SCPN-PHASE-ORCHESTRATOR declares '>=49,<50' (pyproject.toml)
...
- ODD ONE OUT: DIRECTOR-AI ('>=42,<49') — the other declarations reconcile at >=49, <50; 49 would satisfy them all (a version SCPN-PHASE-ORCHESTRATOR already declares)
- ODD ONE OUT: SCPN-PHASE-ORCHESTRATOR ('>=49,<50') — the other declarations reconcile at >=42, <49; 42 would satisfy them all (a version DIRECTOR-AI already declares)

### python scpn-studio-platform
...
- no single declaration is the odd one out; the constraints split into mutually disjoint camps
```

Like `status`, the report can stand watch: `--watch` rescans the manifests
and rejoins the claims every `--interval` seconds (default 2, `--count`
bounds the refreshes, Ctrl-C stops cleanly). A colour-capable TTY clears and
redraws the report in place; a pipe, a non-empty `NO_COLOR`, or `TERM=dumb`
appends each report behind a `---` divider, and `--json --watch` streams one
compact document per refresh (NDJSON).
The exit code reports the last refresh's `--repo` signal. `--dot` does not
combine with `--watch`.

With `--notify-cmd CMD` the watch also *tells* someone: whenever the
coordination facts — live claims joined to the graph and provable version
conflicts — change between two consecutive refreshes, CMD runs with the
delta on stdin (`+ fact` appeared, `- fact` cleared) and the scanned root
in `SYNAPSE_CROSS_REPO_ROOT`. It fires on transitions only: never on the
first refresh (the baseline) and never on a steady state, so a quiet fleet
stays quiet. The command is shlex-split and run without a shell (wrap in
`sh -c '…'` for pipes); a failing or hanging sink is reported on stderr
and never stops the watch. The sink is deliberately generic — a desktop
notifier, `synapse send` back onto the bus, or anything else — so the
scanner stays decoupled from any live hub. Validated end-to-end: a claim
seeded between ticks delivered this to a real sink script:

```text
+ claim repo-a LIVE-1@bob [self]
```

`synapse benchmark` measures the installed package on your machine and
prints a scorecard. The probes exercise real production surfaces — durable
event-store appends and a full journal replay against a temporary SQLite
file, the lite relay encoding over realistic envelopes, and `who`
request/response plus claim-to-grant round-trips over a real WebSocket
connection to an in-process hub on a loopback port. The
`durable-claim-grant` probe gives that hub a real temporary SQLite journal,
forces claim and release through `synchronous=FULL`, and reports p50/p95/max
event-loop delay beyond a concurrent 1 ms scheduler interval. The
`state-deepcopy` probe seeds a busy fleet and times the copy-on-write deep copy
of the authoritative `SynapseState` that each durable mutation takes, so its
p50/p95 quantify how the commit-before-publish copy scales with live-claim
count. Each probe
reports throughput and p50/p95 per-operation latency, and the scorecard carries the
context that makes a number honest: package version, interpreter, CPU model
and governor, and the load averages before and after the run, plus an
explicit isolation label — a run of this command is shared-workstation
evidence for functional comparison and regression hunting, not an
isolated-core production benchmark. `--list` names the probes, `--probe`
selects a subset (repeatable), `--iterations` overrides the defaults,
`--json` emits the scorecard as data, and `--results FILE` also writes it to
disk. The committed reference numbers in [Benchmarks](benchmarks.md) come
from the deeper repository harnesses; this command is the quick scorecard
for *your* installed version.

One run cannot show how far the next one would land. `--runs N` repeats the
selected probes N times, in rounds, and reports the mean of each metric with
its expanded uncertainty. This is five runs on a workstation under load:

```text
$ synapse benchmark --probe event-store-append --probe claim-grant --runs 5
...
event-store-append: 500 iterations in each of 5 runs in 112.666s  events_per_second=23.23 ± 6.39  p50_ms=15.72 ± 4.78  p95_ms=179.29 ± 110.33
claim-grant: 100 iterations in each of 5 runs in 2.477s  claims_per_second=224.41 ± 88.85  p50_ms=4.50 ± 2.14  p95_ms=8.81 ± 5.77
```

The value after `±` is a Type A evaluation after the *Guide to the Expression
of Uncertainty in Measurement* (JCGM 100:2008): the standard deviation of the
mean, multiplied by the factor of Student's distribution for a level of
confidence of 95 %. With `--json` and `--results` every result carries `runs`
and an `uncertainty` object with the standard and the expanded uncertainty,
the coverage factor and the degrees of freedom. The evaluation covers only
what changes between the runs. An effect that all runs share, such as a slow
disk or the CPU governor, is not in it. A single run states no uncertainty
and says so. `--compare`, `--trend` and `--alert` use the means.

A saved scorecard becomes a regression gate with `--compare BASELINE.json`:
the run is measured as usual, then every directional metric shared with the
baseline — throughput (`*_per_second`, higher is better) and latency
percentiles (`*_ms`, lower is better) — is checked for drift beyond
`--tolerance` (default 25%, sized for shared-workstation noise), and any
regression exits `1`. Ungated context metrics (byte ratios, rebuilt-claim
counts) never gate. A baseline recorded on a different CPU model is refused
outright — that comparison would measure hardware, not the package — while
softer drift (governor, interpreter, package version) is reported as loud
warnings. A real second run against a baseline saved minutes earlier on the
same loaded workstation:

```text
Baseline comparison (tolerance ±25%)
encode-lite/messages_per_second: 213,906.67 -> 282,884.31 (+32.2%, higher-is-better) ok
event-store-append/events_per_second: 217.89 -> 190.07 (-12.8%, higher-is-better) ok
event-store-append/p50_ms: 3.50 -> 3.50 (+0.0%, lower-is-better) ok
event-store-append/p95_ms: 10.66 -> 13.81 (+29.5%, lower-is-better) REGRESSION
1 regression beyond ±25% tolerance
```

That tail-latency trip is the isolation label speaking: on a shared
workstation p95 jumps with scheduler load, which is exactly why the default
tolerance is generous and why a CI gate should compare like against like —
record the baseline on the machine (and load profile) the gate runs on.
Under `--json` the emitted document gains a `comparison` object beside the
scorecard; `--compare` composes with `--results`, so a passing run can
become the next baseline.

Where `--compare` gates one run against one baseline, `--trend STORE.db`
watches the long arc: the finished scorecard is appended to a local SQLite
history and every stored run renders as per-metric sparkline trend lines —
first and latest values, the observed range, and the series shape — so a
slow regression no single gate trips stays visible. A change of CPU model,
governor, or package version between consecutive runs is annotated as an
explicit **context break** rather than silently connected; unlike
`--compare`, a differing CPU model is annotated, not refused, because a
history legitimately spans upgrades. The store is a plain SQLite file the
operator owns. Two real runs on the same workstation:

```text
$ synapse benchmark --probe encode-lite --trend bench-trend.db
...
Benchmark trend: 2 stored run(s)
encode-lite lite_to_raw_ratio: ▁█ 0.72 → 0.72 (min 0.72, max 0.72, 2 runs)
encode-lite messages_per_second: ▁█ 31,585.98 → 60,645.33 (min 31,585.98, max 60,645.33, 2 runs)
```

Under `--json` the document gains a `trend` object with the full stored
history and its context breaks; `--trend` composes with both `--results`
and `--compare`, and `--export-csv FILE` also writes the history as
long-format CSV (one row per stored metric value, the context columns on
every row) for spreadsheets and external monitors. For consoles and CI log viewers without UTF-8, `--ascii`
renders the same trend block in printable ASCII — the glyph ramp becomes
`._-=+*#%@` and the arrow and dash punctuation degrade to `->` and `--`
(it requires `--trend`; the stored history and the JSON document are
unchanged):

```text
$ synapse benchmark --probe encode-lite --trend bench-trend.db --ascii
...
Benchmark trend: 2 stored run(s)
encode-lite lite_to_raw_ratio: .@ 0.72 -> 0.72 (min 0.72, max 0.72, 2 runs)
encode-lite messages_per_second: .@ 31,585.98 -> 60,645.33 (min 31,585.98, max 60,645.33, 2 runs)
```

`--alert` turns that history into a **deterministic statistical gate**: the
latest value of every probe metric is measured from the median of its
predecessors, in units of the scaled median absolute deviation. When that
deviation is zero and the sample standard deviation is not, the distance
uses the standard deviation. A value further out than `--alert-sigma`
(default 3) is a drift finding that exits `1`. The default population is
the trailing same-host segment (same CPU model and governor as the latest
run, across package versions). `--same-package-version` keeps that
population inside one package version. The sparkline still annotates a
package change as a break. A series with fewer than `--alert-min-samples`
same-host samples (default 5, floor 3) is reported as *insufficient* and
never silently gated, and a perfectly flat baseline has no sigma, so any
deviation from it is flagged as such.
Captured from a real run against a store seeded with a flat 100 msg/s
history:

```text
$ synapse benchmark --probe encode-lite --trend bench-trend.db --alert
...
Drift alert: 1 finding(s) across 1 gated series (5 same-context run(s), sigma 3, floor 5)
DRIFT encode-lite messages_per_second: 997,319.24 is off a flat baseline (baseline mean 100.00, std 0.00, 5 samples)
insufficient samples for encode-lite lite_to_raw_ratio: 1 of 5 same-context run(s) — not gated
$ echo $?
1
```

Under `--json` the document gains a `drift` object with the findings and
the insufficient series; `--alert` composes with `--compare` (either gate
failing exits `1`) and requires `--trend`.

`synapse accounting` records and reports opt-in model cost/token usage. These
accounting commands do not call a model provider or collect usage themselves;
other Synapse worker and participant commands can invoke providers. Accounting
figures aggregate supplied notes and optional pricing, rather than independently
verifying provider bills. Notes exist only when an agent or operator records them: `synapse accounting record`
posts one usage note (a `usage`-kind progress note carrying a canonical
`key=value` body) onto the shared ledger, and `synapse accounting report
./synapse.db` reads those notes back into per-agent and per-model totals. Pass
`--pricing pricing.json` (model → `{input_per_1k, output_per_1k}`) to estimate
cost from tokens, and `--budget budget.json` (agent → ceiling) for budget
evidence. Budgets are evidence, not an enforcement gate: the report states spend
against a ceiling, it does not block work. Non-Python clients can record usage by
posting the identical note body.

`synapse entitlements record --file event.json` reads one owner-only JSON file
and appends a validated account, pool, product surface, window, usage or balance
event to `$XDG_STATE_HOME/synapse-channel/entitlements/ledger.sqlite3` (or
`~/.local/state/synapse-channel/entitlements/ledger.sqlite3`). `show` returns current private
account, pool and forecast evidence; `history` retains superseded records.
`observe-ollama --file response.json --window-id ID --window-event-id REVISION`
imports token counts from one final Ollama generate or chat response into an
existing token window without retaining its content.
`--store PATH` selects another owner-only ledger. This ledger is separate from
the hub's shared accounting notes, and no command reserves or authorises spend.
See [Local account and quota ledger](entitlements.md) for the exact event fields,
privacy boundary and correction syntax.

`synapse spend` operates shared-pool reservations. One hub owns a pool: it
runs with `synapse hub --hub-id ID --multihub-serving-policy POLICY
--spend-ledger FILE` and decides every reservation in that owner-only SQLite
ledger. The ledger is kept apart from the replicated journal, so no balance
reaches a peer.

- **Operator commands.** They run on the owner host against the ledger file and
  are never sent over the wire:
  - `configure --ledger FILE --hub-id ID --file POOL.json` appends a pool
    configuration. It sets the bound, the unit, the tax basis with fixed fee and
    minimum charge, the window, the price revision, the limits, the granted
    `(hub, project)` pairs and a cause.
  - `status --pool ID` shows settled, held and headroom.
  - `audit --pool ID` shows every event, including refusals with their reasons.
    Check for a closing event for each grant. A grant can expire with zero
    outstanding exposure and no active agents while its last usage report is
    still provisional. Conversely, a final report closes the grant, but an
    overrun still blocks new grants until the owner reconciles it.
  - `reconcile --file RECONCILE.json` closes a reservation with an evidenced
    amount.
  - `verify --file VERIFY.json [--caller CALLER]` reads one reservation's live
    folded state for `--caller` (defaulting to `<hub-id>/local`) without writing
    any event; exits 0 only when found and `state == "open"`, 1 otherwise, 2 on
    an error.
  - `release-by-seal --file SEAL_RELEASE.json` closes an unclosed, attempt-bound
    reservation once and idempotently (`state == "released_no_effect"`) only
    when the supplied operation seal proves that exact `attempt_id` can no
    longer have an effect; expired unsealed reservations keep counting. A seal
    never releases a reservation with recorded usage, an overrun included:
    settle or reconcile it instead.
- **Peer request.** `synapse spend request reserve|settle|query|status|verify
  --uri OWNER --local-id HUB --file DOC.json` sends one request from a peer hub.
  Sign it with `--peer-identity-key/--peer-identity-key-id` for an identity-key
  grant.
  - The exit code is 0 when admitted (`reserve`), settled (`settle`), found with
    `response.admitted: true` (`query` — a found refusal or missing key exits
    1, matching the `reserve` it replays), found (`status`), or found with
    `reservation.state == "open"` (`verify`), 1 when refused or not satisfied,
    and 2 on an error or timeout.
  - After a timeout, `query` with the same seat, task, operation and key returns
    the owner's stored answer.
  - `status` with `{"pool_id": ID}` reads the pool's headroom when this hub is
    one of its grantees; it holds nothing, and any other caller is told only
    that nothing was found.
  - `verify` with `{"pool_id": ID, "reservation_id": ID}` reads the live folded
    state (`open`, `expired`, `revoked`, `settled`, or `reconciled`), remaining
    exposure, grant-time pricing (`requested_upper`, `minimum_charge`,
    `fixed_fee`, `unit`), and binding fields (`project`, `task`, `operation`) of
    one reservation belonging to the requesting hub without writing any event;
    an unknown pool, unknown id, invalid document, or another hub's reservation
    all return `{"found": false}`.
- **Refusals.** A refused peer sees only `not-admitted`.
  - A reservation for an unknown pool, or from a caller the pool does not
    grant, and a settlement of a reservation the caller does not hold write
    nothing: no audit row and no stored answer. A peer therefore cannot change
    another pool's chain digest or grow the ledger.
  - A hub that does not own the pool, such as a standby holding a copy before
    it fails over, writes nothing for a peer's reservation or settlement
    either. Its copy keeps reproducing the checkpoint the signed revocation
    names, and a retry with the same key or usage reference is decided once
    that hub owns the pool.
  - The hub counts all these refusals of well-formed requests in memory
    instead; a malformed request is refused before any pool is read and is not
    counted. It serves the totals in `/metrics` and `/health`, and logs at most
    one warning per reason per minute (see [Observability](observability.md)). The counts belong to the hub
    process: they reset on restart, and `status` and `audit`, which open the
    ledger file themselves, do not show them.
  - The current owner settles only in an unrevoked epoch.
- **Amounts.** Every amount is a decimal string with at most 30 digits, at most
  18 decimals and a magnitude below 10**19. The ledger computes exactly: an
  operation that would have to round is refused instead.
- **Quota windows.** Idempotency keys and settled usage belong to the configured
  window, so the same key in a new window is a new decision.
  - Open reservations from an earlier window still count against the bound.
  - The unit, billing surface, account and tax basis cannot change once the
    pool has granted a reservation, in any window, so unlike amounts are never
    summed. Use a new pool for another unit or account.
  - The fixed fee and minimum charge can change, because each grant keeps the
    exposure it was granted with.
- **Upgrading a 0.99.35 ledger.** The first open applies the declared migration
  `spend-ledger-2`, and only to a ledger whose schema is exactly the one 0.99.35
  wrote. Each stored answer is moved to the window it was decided in, so a retry
  or a query still finds it. A record that cannot be matched or read, or a
  changed schema, refuses the ledger and changes nothing. The moved answers, the
  migration's record in `schema_migrations` and schema 2 are one transaction; a
  second open at the same moment waits and then finds schema 2. Once migrated,
  0.99.35 refuses to open the ledger. Confirm a migrated ledger against the
  declared schema digest:

  ```bash
  synapse verify-result migration --database LEDGER --migration spend-ledger-2 \
    --schema-sha256 4a4f6e31d16d55ac1eb3057a3fb2eb6e0933f1fd617144aa78445a702bb847d0 \
    --operation-id spend-ledger-upgrade
  ```
- **Handing a pool to a new owner.** It takes three pieces of evidence:
  1. `checkpoint --pool ID` gives the ledger sequence and chain digest and
     truncates the WAL so a single-file copy holds every committed event.
  2. `sign-revocation --key PEM --key-id ID --file BODY.json` signs a revocation
     of the current epoch with an operator key listed in the pool's
     `revocation_keys`. The body names the new owner, that sequence and digest,
     and an `attestation`: `old_key_revoked` or `host_retired`. The key id is a
     plain token, and the `cause` has at most 490 characters, so the new owner
     can record it as `failover: <cause>`.
  3. On the new owner, `fail-over --pool ID --file SIGNED.json` takes over, but
     only from a copy of the ledger that reproduces the digest exactly. A
     refused fail-over writes nothing.

  Validated version-2 ledgers run in SQLite `WAL` mode with
  `PRAGMA synchronous=FULL` and owner-only (`0600`) `-wal` and `-shm` sidecars;
  refused files are rejected before durability pragmas run and remain unchanged.
  Grants of the old epoch still count until they are settled.
  `record-revocation` makes a recovered old owner refuse its revoked epoch, for
  reservations and settlements alike; the new owner settles the old epoch's
  grants. Peers must not start new consumption on a grant of a revoked epoch, on
  one that expires within their clock-skew margin, on a grant for another pool
  than the one they asked for, or on one from an owner that a later revocation
  replaced (`usable_grant` with `expected_pool_id` and `owner_hub_id`). Two
  verified revocations of the latest revoked epoch that name different new
  owners make no grant of the pool usable, whatever their order.
- **Not yet enforced.** Enforcement is not activated: the ledger bounds
  reservations, but it cannot stop a provider from billing.

`synapse fleet-scorecard ./synapse.db --out fleet-scorecard.json` composes the
existing causality, accounting, contention, and reliability reports into one
portable schema. Add `--trend bench-trend.db` to include the complete benchmark
history and context breaks. The output is replaced atomically with owner-only
permissions because task identities and opt-in cost evidence can be sensitive.
No source report is weakened: accounting remains opt-in evidence, contention
remains advisory, reliability remains findings rather than scores, and benchmark
numbers remain host-dependent.

With the optional `otel` extra,
`synapse fleet-scorecard ./synapse.db --endpoint http://127.0.0.1:4318` pushes
the existing deterministic causality spans to `/v1/traces` and the scorecard
gauges to `/v1/metrics`. `--endpoint` is a collector base URL; embedded
credentials, query strings, fragments, and pre-appended signal paths are
refused. The JSON bundle carries full benchmark history; the metric plane sends
only the latest value and a same-package, same-host relative change, never a
fabricated historical backfill. The command reads local stores only; the two
collector posts are its sole network actions and are not transactional. If one
signal export fails, the command exits `2` even if the collector already accepted
the other, so rerun it after repairing the endpoint.

`synapse approval` runs a human-in-the-loop approval gate over the same ledger.
`synapse approval request --name <actor> --subject <id>` posts an
`approval`-kind note that puts the subject in `awaiting_approval`; `synapse
approval decide --subject <id> --approve|--reject [--reason ...]` records the
decision; and `synapse approval status ./synapse.db [--subject <id>] [--pending]
[--json]` replays the notes into the current decision state per subject (the
latest event wins, so a fresh request after a decision re-opens the gate). It is
advisory evidence and an audit trail, not a hard runtime gate — nothing blocks a
hub mutation. An approved subject can be cited in a release receipt via `synapse
release --approval "<id>: approved by <actor>"`.

What a decision proves is who the hub had bound when the note arrived: the actor is
the connection's registered name, never a field in the frame, and the free-text
reason is not attribution. A socket cannot switch to another seat's name mid-stream
(closed with `4009`), and resending the exact frame is idempotent. Consumers that
act on a decision (`review-feedback`, `entitlements suggest-compute`) accept only
the exact reviewer they are given. How strongly a name is tied to a person is the
hub's identity posture: on an open loopback hub any local process may register as
any free name, while off-loopback and declared multi-seat hubs require provisioned
identity (see `SECURITY.md`). Signed decision provenance is not part of 0.99.x.

`synapse ttl-advice ./synapse.db` builds read-only adaptive lease TTL advice from
the same event store. It derives completed-task duration samples, active
live-claim counts, and stale-claim counts, then prints an advisory default and
optional owner-specific rows when enough samples exist. The command does not
change the hub default, and explicit manual TTL values remain the control path.

`synapse auto-action` introspects the opt-in auto-action reactor — the layer that
turns the session advisor's per-round signals into automatic actions (compact a
filling context, write a log, hand a run over). The bare command previews the
*static model*: which advisory signal maps to which action, which signals
deliberately map to none (`over-budget` halts the loop; `approaching-rate-limit` is
steered by the router), and — given `--arm compact,log` or `--all` — how a
hypothetical armed set would read. It touches no files and fires nothing.

The reactor is armed in-process by an orchestration loop rather than by a
hub-side toggle, but which actions are armed is now a *durable policy* the loop can
read: `synapse auto-action arm compact,log` and `disarm log` add or remove actions,
`clear` disarms everything, and `show` renders the persisted posture. The policy is
a JSON file in the coordination home (`$SYN_HOME` or `~/synapse`, overridable with
`--store PATH`); an orchestration harness loads the same file to build its dispatch,
so the terminal and the loop agree on one persisted armed set. Persisting a policy
still fires nothing — an armed action fires at runtime only when its signal is
raised and a handler was supplied. Add `--json` to `show` or the bare command for
the machine-readable form.

Observe or follow a peer hub's event log with `synapse multihub observe` or
`synapse multihub follow`; both read the peer log rather than the local one.
`multihub observe --peer-db ./peer.db` folds a peer's log file offline into its
board and claims; `multihub follow --peer-uri ws://peer:8876` pulls the same
snapshot from a live peer over a connection (`--pin sha256:<hex>` accepts a
self-signed `wss://` peer by certificate pin). Both are read-only observations
tagged with a peer id and neither mutates the local hub. A claim lapses in
the observed view when the granting hub's journal reaches its expiry. Integer
deadlines retain their full precision even when the journal clock uses
floating-point timestamps.

If a standing watcher durably quarantines an equivocating peer, stop the local hub,
verify the replacement peer log or checkpoint out of band, and record the accepted
generation before restarting:

```bash
synapse multihub recover \
  --journal ./hub.db \
  --peer-id west \
  --operator incident-commander \
  --reason "accepted replacement after checkpoint verification" \
  --new-log-generation west-2026-07-29-g2
```

A missing or unreadable journal causes exit code 2. The command does not
create a missing journal. It refuses a peer with no active durable quarantine. It commits the recovery
at full durability, stores only a SHA-256 digest of the free-text reason, and leaves the
peer's event log untouched. It must run while the hub is stopped because a live watcher
also holds quarantine state in memory. The generation/checkpoint label records the
operator's acceptance; the current wire does not independently attest it. On restart,
the follower reloads the recovery, drops the prior peer view, and begins again at cursor
zero. See
[Multi-hub sync](multi-hub-sync.md) for the federation and trust model.

The hub itself can run that follower standing, feeding partition detection:

```bash
synapse hub --port 8876 --hub-id syn-a \
  --namespace-owner MY-PROJECT=syn-a \
  --multihub-watch syn-b=ws://peer:8876 --multihub-watch-interval 30
```

`--namespace-owner NS=HUB_ID` (repeatable, requires `--hub-id`) declares the
single authoritative owner of each namespace, deny-by-default: an ungoverned
namespace grants nothing, a remote-owned claim is refused with the owner named.
Remote-owned claims with a configured owner route are forwarded to the owning hub;
the owner treats a retry of the same `(task_id, claimant)` as idempotent and
relays the existing lease without renewing or double-counting it. A forwarding
timeout is refused in place with `forward_error=timeout`, not hidden behind the
generic ownership refusal. `/metrics` exposes
`synapse_forwarded_claims_total`, `synapse_forwarded_claims_granted_total`,
`synapse_forwarded_claims_denied_total`, and
`synapse_forwarded_claim_timeouts_total`.
`--multihub-watch PEER=URI` (repeatable, requires `--namespace-owner`) polls
each named peer's event log on a bounded interval and folds the claims it
observes into the asserting-owners view (`--multihub-watch-pin PEER=sha256:<hex>`
pins a self-signed `wss://` watch peer's certificate, mirroring
`multihub follow --pin`; the peer must also be named by `--multihub-watch`) — a namespace a watched peer is seen
contesting resolves as *partitioned* and refuses to grant until the contest
clears. Naming a peer is the operator confirmation for the always-on outbound
connection; a failed poll keeps the last successful observation, so a link
outage never lets a contested namespace silently resume granting. Validated
live: a claim held on the watched peer flips the namespace to repeated
`partitioned` refusals, and the peer's release clears it on the next poll.

`--claim-peer HUB_ID=URI` (repeatable, requires `--namespace-owner`) declares the
route this hub uses to **forward** a claim it does not own to the owning hub. The
key is the owning hub id from `--namespace-owner`; a remote-owned claim with a
matching route is relayed to the owner and its verdict returned, carrying the
owner's authentic lease, while a remote-owned claim whose owner has no route stays
refused with the owner named — the routing is opt-in and fail-closed, so adding a
route never opens a claim the hub could not already resolve. `--claim-peer-token
TOKEN` or `--claim-peer-token-file PATH` sends an authentication token on every
forwarded claim to owners that gate the first frame. A client certificate does not waive a configured connect-token
gate. An unreachable owner is refused
in place with `forward_error=timeout`, not hidden behind the generic ownership
refusal, so a forwarding outage never silently resumes local granting:

```bash
synapse hub --port 8876 --hub-id syn-a \
  --namespace-owner OTHER-PROJECT=syn-b \
  --claim-peer syn-b=ws://peer:8876
```

`--message-peer HUB_ID=URI` (repeatable) lets agents on this hub message seats on
that peer as `PROJECT/seat@HUB_ID`. Chats, version-three delivery intents and
`synapse who --hub HUB_ID` roster requests are forwarded to the peer. Forwarding
is independent of namespace ownership and needs no `--namespace-owner`. The peer
must grant this hub's id in its `--multihub-serving-policy`, for the target's
namespace.

Every `--multihub-watch`, `--claim-peer` and `--message-peer` URI is checked when
the hub starts, the way the WebSocket client reads it. A URI with a fragment, no
host, a port out of range, a scheme other than `ws://` or `wss://`, or a
character that needs escaping (a backslash, an unprintable character, or both
kinds of quote mark) makes `synapse hub` exit 2 with the reason. The
message names the option and the peer, not the URI, so a credential in it is not
echoed.

Peer tokens rotate through files. `--multihub-watch-token-file`,
`--claim-peer-token-file`, `--relay-peer-token-file` and `--message-peer-token-file`
each name an owner-only (chmod 600) file holding the token for that kind of peer.
The hub reads the file when it starts, before it opens its journal, so an
unreadable file makes `synapse hub` exit 2 naming the option and leaves no
database behind. It reads the file again at every connection attempt (each
watch poll, forwarded claim, relay and message forward), so replacing the file
rotates the token without a restart. Replace it atomically: write the new file
and rename it over the old one. An explicit inline token (`--claim-peer-token`
and the like) wins over its file and stays fixed. If the file cannot be read at
an attempt, only that attempt fails, as for an unreachable peer, and the error
names the option, never the token.

The other message-peer options are:

- `--message-peer-token TOKEN` or `--message-peer-token-file PATH` (owner-only,
  read at every forward) authenticates to peers that gate the first frame.
- `--message-peer-pin HUB_ID=sha256:<hex>` pins a `wss://` peer's certificate. It
  is required for every peer when the multi-hub client certificate is configured,
  and it must name a configured peer.
- `--message-forward-ttl SECONDS` (default 86400, minimum 1) bounds how long an
  unanswered chat is retried. Retries back off from 1 to 300 seconds, and the
  outbox can be reconstructed from a retained `--db` journal after a restart.
  Expired retries, lost or pruned storage, and unconfirmed external processing
  remain outside that recovery; this is bounded redelivery, not unlimited retention.

The full contract is in
[Cross-hub message forwarding](protocol.md#cross-hub-message-forwarding-wire-version-5).

```bash
synapse hub --port 8876 --hub-id workstation --db hub.db \
  --tls-certfile hub.pem --tls-keyfile hub.key \
  --multihub-serving-policy serving-policy.json \
  --multihub-client-certfile workstation-client.pem \
  --multihub-client-keyfile workstation-client.key \
  --message-peer laptop=wss://laptop.tailnet:8876 \
  --message-peer-pin laptop=sha256:<hex>
```

## Agent2Agent bridge

`synapse a2a-card` projects the live SYNAPSE capability manifest into an A2A
Agent Card. `synapse a2a-serve` runs the local HTTP+JSON bridge and keeps A2A at
the edge of the system; the hub remains WebSocket-native.
The bridge is an interop surface for A2A-shaped clients, not a replacement for
orchestration frameworks, coding agents, or the native SYNAPSE hub protocol.
`synapse a2a-conformance` prints the current support matrix against the A2A
1.0.0 operation model, including rows that remain externally gated.

Supported local subset:

- `GET /.well-known/agent-card.json` and `/agent-card.json` for discovery.
- `POST /message:send` to create a bridge task and forward text/data/file parts
  into SYNAPSE chat.
- `POST /message:stream` for an immediate Server-Sent Events task snapshot.
- `GET /tasks`, `GET /tasks/{id}`, `POST /tasks/{id}:cancel`, and
  `POST /tasks/{id}:subscribe` for bridge-local task lifecycle operations.
- `POST|GET|DELETE /tasks/{id}/pushNotificationConfigs[/config_id]` for stored
  push-notification configuration.
- `GET /tasks/{id}/pushNotificationDeliveries` for the authenticated SYNAPSE
  extension that lists credential-free durable attempt evidence. JSON-RPC uses
  `tasks/pushNotificationDelivery/list` for the same task-scoped view.
- `POST /rpc` for JSON-RPC 2.0 dispatch to the same operations.

Operational boundaries:

- Bearer auth is opt-in with
  `--bearer-auth --a2a-token-file /run/secrets/synapse-a2a` and applies to
  protected bridge routes. The file must be owner-only and is read from the
  validated descriptor; errors never contain its value. The process-visible
  `--a2a-token "$A2A_TOKEN"` compatibility form wins when both are supplied.
  The public Agent Card remains public discovery.
- `a2a-client` and `a2a-interop-trace` accept the same
  `--a2a-token-file`/`--a2a-token` precedence. With a resolved bearer, they
  refuse plaintext HTTP outside a literal IPv4/IPv6 loopback destination before
  network I/O. `--a2a-allow-insecure-http` is the explicit cleartext-risk
  override; it does not disable certificate verification for HTTPS.
- Both outbound clients cap each response at one MiB, apply the shared
  64-level JSON nesting guard plus a 4,096-member cumulative shape ceiling,
  and reduce malformed or wrong-shape peer bodies to fixed value-free failure
  kinds. Their `--output` receipts use owner-only sibling temporary files,
  fsync, and atomic replacement. The temporary name is independent of the
  requested filename, so no suffix space is needed. Certificate pinning and outbound
  client-certificate identity are not provided by these controls.
- `--grpc-port PORT` enables a default-off, optional JSON-over-gRPC
  `SendMessage` / `GetTask` subset on the same `--host`. The integrated CLI
  applies the selected A2A shared bearer and native TLS/mTLS files to both
  transports. It maps `--max-concurrent-requests` to
  `maximum_concurrent_rpcs`, caps gRPC requests and responses at one MiB, uses
  the bounded JSON parser, returns stable value-free errors, and requires every
  gRPC call to carry a finite deadline no longer than
  `--request-read-timeout`; pending hub work is cancelled when the deadline
  expires. The shipped `A2AGrpcClient` supplies that deadline and accepts the
  shared bearer and channel credentials explicitly. If either method returns
  `OK` with an empty body or `{}`, the client raises `TypeError`. Check the
  task state before retrying a send. With native TLS the
  advertised interface uses `grpcs://`; otherwise it uses `grpc://`. HTTP
  Host/Origin checks are browser/HTTP controls and do not apply to gRPC. The
  shared bearer is not per-client identity or a method-level ACL, and the custom
  two-method binding remains `partial`. See
  [Current gRPC activation boundary](a2a-deployment-threat-model.md#current-grpc-activation-boundary).
- Bind exposure at the HTTP edge: the bridge defaults to
  loopback (`127.0.0.1`). A non-loopback host is **refused** without bearer
  auth, and a non-loopback host **with** bearer auth is also **refused** while
  the bridge listens on plaintext HTTP so the bearer never rides the LAN in
  the clear by default. Prefer native HTTPS with `--tls-certfile` and
  `--tls-keyfile`, or a loopback bind behind a TLS-terminating reverse proxy
  (see the [A2A deployment threat model](a2a-deployment-threat-model.md)).
  `--insecure-off-loopback` downgrades either refusal to a warning for a trusted
  private network; it is not a production deployment mode. The bind matrix:

  | Host | Bearer | TLS / override | Result |
  | --- | --- | --- | --- |
  | loopback | no or yes | — | allow |
  | non-loopback | no | no override | **refuse** |
  | non-loopback | no | `--insecure-off-loopback` | warn + allow |
  | non-loopback | yes | plaintext HTTP, no override | **refuse** |
  | non-loopback | yes | `--tls-certfile` + `--tls-keyfile` | allow (native HTTPS) |
  | non-loopback | yes | `--insecure-off-loopback` | warn + allow |

  Align `--endpoint-url` with the listen scheme: native TLS should advertise
  `https://…`; an `https://` card without native TLS assumes a reverse proxy.
  `synapse doctor --a2a-policy` (plus `--a2a-bind-host` / `--a2a-bearer-auth` /
  `--a2a-tls` / `--a2a-endpoint-url`) reports the same bind matrix without
  starting the bridge.

- Every HTTP request must use an exact Host authority derived from
  `--endpoint-url`, including requests without `Origin`. Missing, malformed,
  ambiguous, or untrusted Host values are refused `403` on every route, the
  public agent card included, before authentication. Reverse proxies must
  preserve the advertised Host.
- `--allow-origin ORIGIN` additionally permits browser requests from one exact
  concrete web origin (`scheme://host[:port]`; repeat for several). Without it,
  every request carrying `Origin` is refused; opaque `null` is never
  allow-listed. Origin-less clients remain compatible through the always-on
  Host boundary. The independent checks guard against DNS rebinding and
  drive-by browser requests.
- `--state-file` persists bridge tasks, push configs, and bounded push-delivery
  attempt evidence. The state file must be a UTF-8 JSON object with at
  most 512 levels of nesting, including the outer object. Corrupt files
  stop startup. Non-terminal tasks recover as failed on restart.
  Failed writes roll back the corresponding in-memory view.
- Terminal task states are immutable: cancel and late SYNAPSE replies do not
  reopen or rewrite completed, failed, canceled, or rejected tasks.
- `--task-timeout` marks open tasks failed when no correlated SYNAPSE reply arrives
  within the configured window.
- A2A task correlation uses structured SYNAPSE chat metadata (`a2aTaskId` and
  `a2aContextId`). Inline marker-looking text in a payload is preserved as reply
  text and is never trusted to select a task.
- `--subscribe-timeout` bounds one in-process subscription wait. Subscriptions
  emit bounded local replay frames for the current bridge process, then at most
  one queued update for that wait. Persisted task recovery restores task
  snapshots only; it does not rebuild durable subscription streams across
  restarts or bridge replicas.
- `--conformance-backend` (default off) enables the canned official A2A TCK
  residual answers for a conformance run. It is fixed at start: without it no
  `messageId`, metadata or send configuration can produce a canned Message or a
  completed Task, and every send is forwarded into SYNAPSE. The bridge prints a
  warning when it is on. Never enable it on a bridge that serves real work.
- `--max-concurrent-requests` (default `32`) is the hard ceiling on concurrent
  in-flight A2A HTTP handlers. Extra accepted connections receive deterministic
  `503 Service Unavailable` with reason `A2A_HTTP_CAPACITY_EXHAUSTED` and never
  enter the request handler. The admission slot is released on normal completion,
  parse error, read timeout, client disconnect, and handler exception.
- `--request-read-timeout` (default `30` seconds) is the wall-clock budget to
  finish reading one declared HTTP request body. Incomplete or stalled bodies
  receive deterministic `408 Request Timeout` with reason `A2A_HTTP_READ_TIMEOUT`
  before JSON-RPC or message dispatch. The existing `1 MiB` body cap still
  applies first.
- A request target whose host or port cannot be read, such as `http://[x/`,
  receives `400 Bad Request` with reason `A2A_HTTP_INVALID_TARGET`.
- A connection answered before its request was read to the end, such as a
  capacity or `Host` refusal, ends in order: the bridge discards the remaining
  request bytes for at most two seconds and two mebibytes, for at most 64
  connections at once, and closes when the client closes. This holds no
  admission slot and has no option.
- Caller-supplied `taskId` and `contextId` values are restricted to bridge-safe
  characters. Duplicate caller task ids are rejected.
- Webhook URLs must be HTTP(S), include a host, omit embedded credentials, and not
  target localhost, loopback, private, or link-local IP literals. Redirects
  retain the same DNS-pinning and address checks. Credential-bearing
  301/302/303 are refused; 307/308 may preserve sensitive headers only across an
  exact normalized same-origin redirect. HTTPS-to-HTTP is always refused and
  redirect chains stop after five. Initial authenticated webhook URLs are not
  yet forced to HTTPS, so configure them with HTTPS explicitly. Inspect the
  fixed rule with `synapse doctor --a2a-policy`.
- Push delivery makes at most three attempts: immediately, after 0.25 seconds,
  and after one additional second. Each expected network failure is reduced to
  `timeout`, `url-error`, or `os-error`; exception text, URL, headers, payload,
  and authentication material never enter delivery evidence. Evidence records
  a per-update delivery id, task/config ids, attempt, failure class, retry
  delay/time and 1.25-second retry-delay window, then ends in `succeeded` or
  `dead-lettered`. The delivery id keeps concurrent or repeated task updates
  independently auditable. Each transport
  attempt retains its separate five-second socket timeout. A webhook failure is
  delivery truth only: the valid task transition is stored first and is never
  rewritten by retry exhaustion.

State-file durability matrix:

| Case | Behavior | Focused coverage |
| --- | --- | --- |
| Clean restart | Tasks, push configs, and bounded credential-free delivery evidence reload from `--state-file`. | `test_task_store_persists_tasks_and_push_configs`, `test_a2a_task_store_persists_bounded_credential_free_delivery_evidence` |
| Corrupt JSON | Startup fails with `Invalid A2A state file` for malformed JSON, invalid UTF-8, a non-object root or excessive nesting. | `test_task_store_reports_corrupt_state_file`, `test_task_store_rejects_unusable_state`, `test_task_store_refuses_excessive_depth_before_recovery` |
| Excessive nesting on write | The previous checkpoint stays readable and evicted tasks are restored. | `test_task_store_cannot_replace_a_readable_checkpoint_with_a_deeper_one` |
| Atomic write | Writes go through an owner-only temp file, fsync the file, replace the state file, and best-effort fsync the parent directory. | `test_a2a_task_store_fsyncs_state_file_and_parent_directory` |
| Failed write | In-memory task/config changes roll back; the previous committed state file is left intact. | `test_a2a_task_store_keeps_committed_state_file_when_temp_write_fails` |
| Stale in-flight task | Persisted non-terminal tasks recover as failed on restart. | `test_state_file_recovery_fails_stale_working_tasks` |
| Push config recovery | Push configs persist, reload, list, get, delete, and roll back failed writes/deletes. | `test_a2a_task_store_push_config_get_list_delete_paths` |
| Push outcome recovery | Each attempt is atomically appended; failed evidence writes roll back, task expiry removes its evidence, and authenticated HTTP/JSON-RPC reads remain task-scoped. | `test_a2a_task_store_rolls_back_delivery_evidence_when_save_fails`, `test_push_delivery_evidence_route_is_authenticated_and_task_scoped` |

Bounded local soak coverage:

| Path | Local evidence | Limit |
| --- | --- | --- |
| Network handler churn | Sixteen real localhost `POST /message:send` requests through one stdlib HTTP server persist and reload from a state file. | This is not a latency or throughput benchmark. |
| Persistence churn | The same run exercises repeated fsynced state writes under a fixed task cap. | It does not simulate power loss or filesystem faults beyond focused write-failure tests. |
| Webhook failure pressure | Twelve task completions continue while all 36 bounded webhook attempts raise timeout errors and end in 12 durable dead letters. | It uses an injected failing deliverer with zero-delay test scheduling, not a remote receiver. |
| Subscriber fanout | Twelve concurrent subscribers receive the terminal update and the bridge clears subscriber queues. | It is bounded local thread pressure, not multi-process soak. |

Unsupported or externally gated:

- Independent evidence includes an official `a2a-sdk==1.1.0`
  discovery/send/get/list/cancel lifecycle and an official A2A TCK HTTP+JSON
  MUST run (historically 55 passed, 5 structured-response failures, 175
  skipped). Residual structured Message/Artifact scenarios are answered only by
  the opt-in `a2a-serve --conformance-backend` profile (TCK messageId prefixes /
  `a2aScenario`); a production bridge forwards them like any other send. This
  remains partial validation, not certification or full conformance.
- An outbound external-server pass, remote public webhook and reverse-proxy
  production receipts, durable replay, and operator deployment sign-off remain
  open. Native HTTPS bind + dual interop-trace runs are covered in-repo.
- `synapse a2a-conformance` is the live local matrix for those supported,
  partial, unsupported, and external rows.
- Exposed A2A bridge deployments should follow the
  [A2A deployment threat model](a2a-deployment-threat-model.md).
- The bridge does not make SYNAPSE itself an A2A-native hub; it is a separate edge
  process translating between A2A-shaped HTTP operations and SYNAPSE chat/tasks.
- Live subscriptions belong to one bridge process. With `--state-file`, the
  bridge restores bounded task history on restart and marks unfinished tasks
  as failed. The Python bridge can replay that history, including the recovery
  event. HTTP `:subscribe` returns `409` for a terminal task. Replicas do not
  share a live stream.

## Query confirmation and exit status

`who`, `state`, `dead-letters`, `approvals`, `board`, `manifest` and
`a2a-card` return `0` only after receiving and rendering a matching hub reply.
An empty snapshot is a valid reply. A missing reply exits `1` and prints
`no matching reply` to stderr; connection readiness alone does not confirm a
request. The shared reply deadline is 50 polls of 50 ms (2.5 seconds), separate
from the welcome-handshake deadline.

`task progress`, `approval request`, `approval decide` and the `verdict`
commands refuse a note longer than the hub accepts (1 MiB of UTF-8,
`MAX_PROGRESS_NOTE_BYTES`) before connecting, with exit status 2.

`approval request`, `approval decide`, `accounting record` and the `verdict`
commands that post a record wait for the hub's answer, at most `--answer-timeout`
seconds (default 10). They print `recorded` and return `0` only when the hub took
the note. A refusal, for example by the [verdict gate](verdicts.md), prints the
hub's reason and returns `1`. No answer returns `1` as well and says that the hub
may have recorded the note: read `synapse approval status`, `synapse accounting
report` or `synapse verdict status` before you repeat the command.

`task declare`, `task update` and `task progress` wait for their matching
confirmation for 60 polls of 50 ms (3 seconds). They return `0` only after
printing that confirmation; unreachable hubs, refusals and missing confirmations
return `1`. A timeout leaves the result unconfirmed: the write may already have
been applied. Inspect `synapse board` before retrying. No automatic write retry
or identity fallback occurs after a missing reply. On a durable hub, retain the
same `--idem-key` and unchanged request if an explicit retry is required.

These are per-request results; `synapse health` remains a welcome-handshake
liveness probe. Doctor's roster query also treats a missing reply as unavailable.

## Offline work-graph review (optional)

Use `synapse work` to prepare and revise a private plan. The separate
`ordinantia` distribution supplies this command. Synapse checks the
command and distribution against its allowlist before import. An extension
cannot replace a built-in command. Without this package, `synapse work`
is an unknown command. Other commands remain available.

| Need | Command | Result |
| --- | --- | --- |
| Define work, dependencies and acceptance criteria | `synapse work` | Private files and offline reports |
| Track a handoff to a person using an app | [`synapse app-task`](app-tasks.md) | A local queue entry |
| Manage a shared plan on the hub | [`synapse task`](#managing-the-task-plan) | A blackboard operation |

### Save and read a private draft

Write a JSON array of 1 to 1,000 `work_item.v1` definitions. Set
`claimable` to false. For each item, record its owner, estimate,
prerequisites and the evidence that will show the task is complete.
Preserve the intake source when rewriting a note. Write new work
directly in the schema. See the
[planner guide](https://github.com/anulum/ordinantia#check-a-complete-private-plan).

Use a private working directory. Set `draft_sha256` to the reviewed
digest of `draft.json`. Choose a fresh output path. The following
shell examples use `jq` to read the receipts.

```bash
set -euC
umask 077
synapse work plan-write --file draft.json --expect-sha256 "$draft_sha256" \
  --output plan.json > write.json
plan_sha256=$(jq -er '.sha256' write.json)
synapse work plan-read --file plan.json --expect-sha256 "$plan_sha256" > read.json
```

Inspect the `plan` array in `read.json` privately. It contains the full
definitions. For a new plan with local references such as `@build`,
add `--compose` to the first write. Keep the generated IDs when editing
the saved plan. Repeating the original composition creates new IDs.

### Check the complete graph

Set `registry` to the registry directory. Obtain `registry_sha256` and
`schema_sha256` independently from the reviewed registry and work schema.
Use the digest of the saved plan you inspected.

```bash
synapse work review-drafts --file plan.json \
  --expect-source-sha256 "$plan_sha256" \
  --closed-plan "$registry" --expect-registry-sha256 "$registry_sha256" \
  --expect-work-schema-sha256 "$schema_sha256" --check-assignments
```

Use `--closed-plan` for new work or a mixture of new and rewritten items.
Use `--closed-migration` instead when every item must carry migration
intake. Keep dependencies intact. Resolve unknown targets and assignment
holds with the responsible project, then review the entire graph again.

Require exit zero, `assignments_checked: true`, an empty `findings`
array and no `closure_skipped`. Check `closed_plan: true` for plan
review or `closed_migration: true` for migration review. The report
identifies drafts by one-based position and includes the digests, `mode: offline`,
`draft_only: true` and an empty `permitted_effects` list. Findings
return exit 2. A digest mismatch returns exit 4 with
`status: invalid_input`. When checking a first draft without a
registry, omit the closure option, `--expect-registry-sha256` and
`--check-assignments`.

### Append a reviewed revision

Keep the input files outside a private history directory dedicated
to this plan. Set `history_dir` to that directory. Read its head before
editing and inspect the current revision if one exists.

```bash
synapse work plan-head --directory "$history_dir" > head.json
base=$(jq -er '.base' head.json)
```

For the first revision the base is `empty`. For later revisions,
retain the base you reviewed. After the checks above pass, append
the exact saved bytes using the same closure mode and digests.

```bash
synapse work plan-advance --directory "$history_dir" --base "$base" \
  --file plan.json --expect-sha256 "$plan_sha256" \
  --closed-plan "$registry" --expect-registry-sha256 "$registry_sha256" \
  --expect-work-schema-sha256 "$schema_sha256"
```

If the base changed, read the new revision and reconcile the edits
before trying again. These commands never admit a task, assign a
worker, contact the hub or retire the source queue.

## Managing the task plan

`synapse task` lets a human drive the shared blackboard from the command line —
the persistent plan, not the live leases (claiming/holding a lease belongs to a
running agent. Disconnect alone does not release its lease: the claim survives
until its TTL or the hub's offline-holder policy releases it on a later claim
attempt, unless explicitly released):

```bash
synapse task declare BUILD --title "Compile the package" --name SYNAPSE-CHANNEL/planner
synapse task declare TEST --title "Run the suite" --depends-on BUILD --name SYNAPSE-CHANNEL/planner
synapse board                                  # BUILD ready, TEST blocked on it
synapse task update BUILD --status done        # TEST now unblocks
synapse task progress TEST "started" --kind note
syn ack TEST --evidence "pytest tests/test_feature.py -q" --artifact coverage.xml
```

All three task writes accept `--idem-key KEY`. On a journal-backed hub, repeating
the same command with the same key replays its exact committed response without a
second board mutation, including after restart. Reusing the key for changed
request content fails with `idempotency_conflict`; the response does not expose
the key or either request payload. The key is scoped by authenticated sender and
message type, so declare, update, and progress keys do not collide. Omitting the
flag retains the documented at-least-once behaviour.

A declare may carry a project. With no `--project`, a `PROJECT/name` identity
sends that project as the default used when the task is created. A bare
identity sends no project, so a new task stays unscoped. On a re-declare an
omitted `--project` keeps the task's scope. Tasks also carry a monotonic
version for compare-and-set updates:

```bash
synapse task declare FIX --title "Repair parser" --project SYNAPSE-CHANNEL
synapse task declare FIX --title "Repair parser" --expected-version 0   # create only if absent
synapse task update FIX --suggested-owner SYNAPSE-CHANNEL/reviewer --expected-version 2
```

`--plan-item ITEM` with `--intake-doc FILE` ties the task to an item of a plan and to
the JSON document that registered the work. The hub keeps the item and the SHA-256 of
the document, and nothing changes the pair afterwards. A document that calls itself
`synapse.run-registration.v1` is checked against
[that contract](narrow-waist-contracts.md#closed-contract-the-registration-of-a-governed-run).
A file that is no JSON object with whole numbers and unique names exits `2`.

A re-declaration with a conflicting `--project` is refused.
`--expected-version` refuses the write unless the board's current `version`
matches, so two planners cannot silently overwrite each other's assignment.
A refusal (stale version, scope conflict) prints the hub's reason and exits
non-zero.

When a write follows a task event observed from another hub, bind that fact to
the complete event rather than relying on wall-clock order:

```bash
synapse task update FIX --status done \
  --causal-parent 'west:42:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef'
```

The reference is `HUB_ID:SEQ:SHA256` (hub ids may themselves contain colons).
Malformed CLI references exit `2` with an authored validation reason;
integer conversion and size-limit exceptions do not expose interpreter text.
Unexpected reference-parser faults exit `2` with
`causal parent validation failed` and no traceback on stdout or stderr.
Hub-side malformed documents are privately refused before any task or
idempotency result is committed. Correct the parent and retry the same key;
the board keeps its prior state until the write succeeds.
Use the `event_fingerprint` in multi-hub board provenance. The fold verifies the
parent identity, complete-event fingerprint, and task id before suppressing the
ancestor. A missing or invalid parent remains an unresolved head and is not
treated as proof that the updates were concurrent.

## Recording native vendor messages

Some agent clients reach another session without the hub: a Claude Code session
messages another Claude Code session, a Codex client queues a message into a
running thread. `synapse native-record` leaves a durable record of such a
message. The hub stores one event; it delivers nothing and wakes nobody. The
command needs a journal-backed hub at wire version `7` or newer.

```bash
synapse native-record --channel claude_cross_session --direction sent \
  --phase outcome --outcome queued \
  --seat PROJECT/worker --peer-seat OTHER/reviewer \
  --native-message-id aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee \
  --text-file ./message.txt
```

`--seat` is the recording seat: the sender of a `sent` message, the recipient of
a `received` one. The command connects under that name, and the hub accepts a
record only from the seat on its own side. The hub lets one connection own a
name, so run the command from the seat's own tooling, not beside a second
process that holds the same name.

`--phase attempt` is written before a native send whose channel offers no retry
key, `--phase outcome` (with `--outcome queued`, `refused` or `uncertain`) after
it. `--text` or `--text-file` gives the exact text; `--hash-only` records digest
and size without it, and a text above 65,536 bytes is recorded by hash
automatically. Without `--idem-key` the retry key is derived from the record, so
repeating the same call stores one event.

The exit status is `0` only when the hub answered `native_message_recorded`. A
refusal, an older hub, an unreachable hub and a missing answer exit `1`. Read the
records with `synapse event-query` or from the event store by kind
`native_message`. Wire details:
[Native message records](protocol.md#native-message-records-wire-version-7).

### Recording from a client hook

`synapse native-record` is one explicit call. `synapse native-hook claude`
records a call when the host client invokes the configured hook; it is not
automatically installed or proof that every native send is intercepted. Configure
it as a `PostToolUse` hook of Claude Code for the tool `SendMessage`:

```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "SendMessage",
        "hooks": [{"type": "command", "command": "synapse native-hook claude", "timeout": 30}]
      }
    ]
  }
}
```

The command reads the call from standard input and writes the sender's
`outcome` record: `queued` only when the tool reported success, `refused` when
it reported failure, `uncertain` otherwise. It prints nothing and exits `0`
whatever happens: the send has already happened and the hook cannot fail it.
The client does wait for the hook, for as long as the spool's lock and the
hub's answer take, bounded by the waits below and by the hook's `timeout`. A
wrong option is the one exception to the exit status: the argument parser
exits `2` before the command runs.

**The record is on disk before the hub is asked.** The spool lives in
`$XDG_DATA_HOME/synapse/native-spool` (`--spool-dir` overrides it):

| Directory | Holds |
|---|---|
| `pending/` | written, not yet confirmed by the hub |
| `recorded/<date>/` | the hub answered `native_message_recorded`; the entry carries the event's sequence number |
| `failed/` | refused by the hub, or out of attempts |
| `skipped/<date>/` | a send call with nothing to record, for example without text |
| `unparsed/` | unreadable JSON input, including documents nested more than 512 levels |

An entry is named after the native session and the tool call, so the same call
delivered twice makes one entry and one event. This holds when several hook
processes run at once: an entry is created by a hard link, which never
replaces an existing file, so of several simultaneous creators one creates the
entry and the others learn that it exists. One flush runs at a time; a hook
call or a `flush` that finds another flush running tries nothing and leaves
the entries to it. Each hook call also tries the
older pending entries, oldest first, and stops after two failures in a row
that reached for the hub. While the hub is down a send therefore waits for up
to two ready timeouts before the hook returns. A hub that is down, a hub older than wire version `7`, a hub that
answers that it cannot record or that the recorder is rate limited, a missing
answer and an unreadable token file leave the entry pending and count one
attempt; after `--max-attempts` (default 20) the entry moves to `failed/`. A
refusal of the record itself moves it there at once. The waits are short
(`--ready-timeout` 3 s, `--reply-timeout` 5 s) because the client waits for
the hook.

```bash
synapse native-hook status                 # entries per state
synapse native-hook flush                  # try the pending entries now
synapse native-hook flush --retry-failed   # also try the failed ones again
```

`flush` exits `0` when it left nothing pending and moved nothing to `failed/`.
Beside a running flush it prints `nothing flushed: another flush is running`
and exits `1`. Nothing flushes on a timer: a pending entry waits for the next
hook call or the next `flush`.

The spool's filesystem must be available. If its volume is missing or its
directory cannot be accessed, `flush` prints a fixed refusal and exits `1`.
The post-send hook exits quietly with `0`; it cannot record that call until
the spool is usable. A missing Windows drive is refused without waiting.

The spool directories are created and checked as owner-only (modes `0700` on
POSIX, the access list on Windows) and the files in them are created with mode
`0600`. The spool must be on a file system with hard links. On POSIX each
file is synced before it gets its name, the directory of an entry is synced
after the entry is created and after each half of a move, and so is the
parent of every directory the spool had to create. No power-loss test has
been made. The locks are `flock` on POSIX and a byte-range lock on Windows; a
creator waits for the short creation lock without a deadline, and that lock
is never held across a call to the hub.

The hook knows a native session identifier, not a seat. `synapse native-seat`
keeps that link in `$XDG_DATA_HOME/synapse/native-seats`, one file per
statement. The newest readable registration wins. Files with unreadable JSON,
including documents nested more than 512 levels, stay on disk and are omitted
from lookups.

```bash
synapse native-seat register --session-id 0f3c9a52-… --seat PROJECT/seat-aaaa --name day-shift
synapse native-seat resolve --name day-shift
synapse native-seat list
```

`--name` is the name other sessions address the session by; it resolves the
recipient of a send. A call from a session that is not registered stays
pending, counting one attempt at each flush and holding no other entry back;
register the session before the attempts run out, or bring the entry back
with `flush --retry-failed`. A recipient that is not registered is recorded
by its raw address. The register is a local statement by whoever can write the
directory; the hub's own-side rule still decides whether a record is accepted.

The hub token is `--token`, else `--token-file` (an owner-only file), else
`SYNAPSE_TOKEN`. Only the sending side is recorded by this hook; a record of
the receiving side needs the recipient's own call of `synapse native-record`.

### Which messages have both sides

Sender and receiver records are declarations of native-channel activity.
`synapse event-query` pairs matching declarations; it does not independently
verify channel acceptance, arrival or provider processing:

```bash
synapse event-query ~/synapse/hub.db "native-messages all"
synapse event-query ~/synapse/hub.db "native-messages PROJECT/seat-aaaa" --json
```

```text
native messages all: paired 1, sender only 1, receiver only 2, attempts without outcome 0
sender only (no receiver's record):
  2026-10-11T12:01:00.000000Z claude_cross_session PROJECT/seat-aaaa -> night-shift [a1b2c3] sha256 9f2c41d07a3e outcome queued
```

Two records are of one message when they name the same channel and the same
text digest and agree on the native session of the sender and of the recipient
wherever both state it; at least one of the two sessions must be stated by
both. A receiver's record of either phase counts as the receiver's side,
including an `attempt`; a pair is therefore not a delivery receipt. All
records are paired first and the seat is applied afterwards to whole pairs, so
a pair is found by its receiver's seat even when the sender recorded only a
raw address. `--limit N` cuts each list to its newest `N` entries and leaves
the counts whole. The message text and the tool result are never printed; a
record names its text by digest and size.

## synapse dispatch

`synapse dispatch --project P` is the opt-in autonomous lane between the
board and the seats: it polls the board/state/manifest/who snapshots, picks
ready `P`-scoped tasks deterministically, pins `suggested_owner` through the
version CAS, and sends the seat a directed wake under a stable idempotency
key recorded in an append-only JSONL outbox under
`~/.synapse/dispatch-outbox/`. Retained intents are reconciled on restart:
claimed tasks are labelled delivered, re-owned tasks conflicted, and unanswered
ones retried with the same `idem_key` up to `--max-attempts`. This field is
diagnostic metadata; chat deduplication uses `client_msg_id`, which these wakes
do not supply. Repeated wakes remain possible. Outbox writes are closed without
an explicit fsync, and a send can precede its attempt update. Neither a socket
send nor the outbox's delivered label proves receipt or provider processing.

```bash
synapse dispatch --project SYNAPSE-CHANNEL --dry-run   # print the plan, mutate nothing
synapse dispatch --project SYNAPSE-CHANNEL --once      # a single pass
synapse dispatch --project SYNAPSE-CHANNEL             # daemon: poll every --interval seconds
```

Seats make themselves discoverable with `synapse wait --capability-card`.
A concurrent second dispatcher of the same project yields: the
`dispatch:<project>` singleton lease is exclusive. The dispatcher never
claims real tasks, approves, lands, or broadcasts — the woken agent claims
and updates the task itself.

The hub bounds the in-memory blackboard and memory-admission surfaces with
operator-set limits: `--max-progress` for the total retained progress notes,
`--max-progress-per-author` for one author, `--max-progress-per-task` for one
task id, and `--max-findings-per-agent` for durable findings admitted by one
agent. These limits apply on live writes and on `--db` replay; the append-only
event log still retains accepted events until `synapse compact` removes safe
history.

`--board-task-cap N` bounds the tasks served per board snapshot — on a
long-running fleet the full board eventually outgrows a websocket frame
(observed around a thousand tasks). Under a cap every live task is kept
ahead of any terminal one, the newest `updated_at` wins inside each class
when trimming, and the reply carries `total_tasks` and `truncated` so a
consumer sees the bound instead of mistaking the page for the whole plan;
the `ready` id list always stays complete, because ids are cheap and the
task bodies are what outgrow the frame. The default serves the full board
unchanged, and the ledger itself is never trimmed — the cap bounds one
reply, not the plan.

`syn ack <task>` is the ergonomic closeout path for a completed board task. It
requires at least one `--evidence` or `--artifact` value, writes those values as an
`assessment` progress note from the resolved `syn` identity, waits for the hub's
progress confirmation, marks the task `done`, and waits for the task-update
confirmation before printing success. Use repeated flags when a task has several
proof points:

```bash
syn ack TEST \
  --evidence "pytest tests/test_feature.py -q" \
  --evidence "mypy src/synapse_channel/feature.py" \
  --artifact coverage.xml \
  --note "ready for release"
```

## Setup and terminal integration

These commands wire a machine and its terminals into the bus once, so agents
arm themselves and coding tools claim work without per-session setup. `init`
prints or installs the local user services; `install-shell-hook` adds an
auto-arming block to your shell rc (idempotent — re-running it replaces the
guarded block rather than appending); `shell-hook` prints that block for manual
sourcing; `arm` keeps a single waiter re-armed; and `adapters` wires detected
coding tools to the claim-aware hooks.

```bash
synapse init --project my-repo                          # print the hub/waiter/presence user units
synapse init --project my-repo --install-user-services  # install them under systemd --user
synapse arm install --identity my-repo/agent --start    # install/start only one permanent waiter (Linux)
synapse install-shell-hook                              # auto-arm Bash, Zsh, and Fish on new terminals
synapse install-shell-hook --shell fish                 # only the Fish integration
synapse shell-hook                                      # print the block instead of installing it
```

Shell auto-identity: a default-shape `*/terminal-<pid>` identity is re-minted
when `/proc` is missing or the pid is outside this session's lineage (fail-closed
against inherited environment identities). Manual seats and `SYN_TMUX_PROVIDER=1` stay
unchanged. macOS and containers without `/proc` therefore get a fresh terminal
id each arm rather than keeping a foreign inherited auto name.

```bash
synapse completions bash > ~/.local/share/bash-completion/completions/synapse   # tab completion
synapse completions fish > ~/.config/fish/completions/synapse.fish              # (re-run after upgrades)
synapse arm --name my-repo --for "my-repo,my-repo/*"    # keep a waiter armed, re-arming after each wake
synapse arm --name my-repo --owner-pid $$               # leash the waiter: disarm when this shell exits
synapse worker-session --identity my-repo -- codex      # run a provider CLI with SYN_PROJECT/SYN_IDENTITY set
synapse adapters list                                   # detect coding tools and report adapter status
synapse adapters install --project my-repo              # write the claim-aware adapter into each tool
synapse adapters install codex --adopt-existing          # preserve an existing dedicated file first
synapse adapters recover codex                          # reconcile an interrupted adapter update
synapse adapters mutation-status --project my-repo      # read-only hook/gate posture and residuals
```

Generic adapter installation requires exact-byte ownership recorded beside each
target. Existing unowned dedicated files require `--adopt-existing`; uninstall
restores their retained original bytes. Shared files retain outside text exactly.
Changed dedicated content, edited blocks and ambiguous markers refuse mutation.
`--dry-run` creates no files and does not settle pending intent. Keep the private
`.<filename>.synapse-custody/` directory with its target for later removal and
recovery. Keep it accessible only to its owner. Preview and recovery both refuse
unrecorded replacement files, even dangling links. If an edit interrupts
installation, inspect the target and keep the journal intact. Recovery observes
recorded before/after bytes and never replays a write.
See [adapter custody and recovery](cross-agent-adapter-kits.md#local-custody-and-recovery)
for file bounds, partial multi-tool outcomes and platform limits.

`adapters mutation-status` keeps runtime discovery, static hook configuration,
and enforcement as separate facts. A provider executable on `PATH` is only
`detected`; an exact Synapse hook recipe is only `configured`; provider
enforcement remains `not-verified` until separately exercised. The staged Git
gate is likewise `ready-not-exercised` when both its configuration and executable
pre-commit hook are present. A subdirectory passed with `--project` reports the
same staged Git gate as its repository root. Each Git query has a five-second
deadline. Use `--json` for the stable
`synapse.mutation-governance.v1` report. The command writes nothing and always
lists the unsupported custom, MCP, direct-filesystem, crash/timeout, incomplete
interception, and external-side-effect residuals. For Claude, the command reads
user settings and installed plugin hooks from `CLAUDE_CONFIG_DIR` when set.
An explicit `--home DIR` selects `DIR/.claude` for these two sources. Project
hooks come from the inspected project's `.claude` directory.
For OpenCode, a linked managed directory reports `invalid` even when both
assets are absent. See the
[OpenCode path checks](opencode.md#ownership-and-reversible-changes).

`arm install` requires an explicit identity and never silently uses ambient
`SYN_IDENTITY` for a background service. Add `--uri URI` for a remote hub and
`--token-file PATH` for a secured hub; raw `--token` and ambient
`SYNAPSE_TOKEN` are refused so a secret cannot be embedded in the unit. Without
`--start`, the command writes the template and prints exact systemctl follow-up
commands. It supports Linux systemd user services; native Windows installation
is not claimed, so use WSL with systemd enabled.

The local service installers give each service command 30 seconds. If the
client times out while waiting for `systemctl`, the user service manager may
still be carrying out the request. Read the affected unit status before
retrying.

Generated shell wrappers, git hooks, and systemd units bind long-option values
with `=` so an identity such as `--help` remains data, not a new option. Copyable
operator commands additionally shell-quote terminal-safe values and place `--`
before untrusted positional arguments. `shell-hook --provider` accepts only a
bare command name; shell syntax, paths, and whitespace are refused before any
startup code is printed.

## Governance and integrity

Governance commands are advisory by default — they report, they do not block —
so a rollout can observe before it enforces. `identity audit` inventories
declared identities for enforcement-rollout blockers; `identity machine-key`
prints or enrols a machine key's trust-bundle entry, and `identity git-key`
issues the separate SSH keys seats sign git commits with (see
[Identity and ACL](identity-and-acl.md#git-commit-signing-keys)). The Python client's
configured identity setup can use that key without per-command key flags;
other clients need their own supported signing configuration. Enrol the key
and sender names that the selected client actually uses. `acl shadow` evaluates
candidate accesses deny-by-default without denying anything live; `policy-check`
scores a release receipt against a policy (`--enforce` to gate); and `federation`
manages operator-confirmed peer-domain bundles for cross-hub trust.

`identity reclaim`, `identity enroll` (including rotation) and `identity revoke`
print the hub's authoritative applied/refused verdict. A failed storage write
returns `applied: false` with `could not persist the reclaimed pin table` or
`could not persist the enrolment store`; filesystem details stay in server logs.
The `approved` audit sequence in a refused result is not success. Inspect
`not_applied` in the event or receipt feed, repair storage, then submit a fresh
governed request with the current key id. Existing authority and live holders
remain intact until application succeeds.

The federation exchange pair moves bundle *bytes* over the wire while the *trust
decision* stays out-of-band, the SSH-known-hosts ceremony: the offering operator
authors their domain's bundle material, serves it with
`synapse hub --federation-offer FILE`, and reads the fingerprint block
(`synapse federation offer FILE`); the fetching operator pulls it
(`synapse federation fetch`), sees the identical block, compares the bundle
fingerprint over an independent channel, and only then imports explicitly. A
fetch never imports, and the whole-bundle fingerprint changes when *any* policy
content is altered in path — namespaces and scope grants as much as keys and
pins.

Trust material is a lifecycle, not a one-off ceremony: `federation list`
shows each peering's age since its confirmed import and renders a peering
whose bundle expiry has passed as `[expired]`; with `--max-age DAYS` an
active peering imported longer ago than the threshold is flagged
`[stale: …]` and the command exits `1`, so a scheduled job can hold the
fleet to a re-ceremony cadence. The same policy applies at the cheapest
moment with `federation import --max-age DAYS`, which warns (the import
still succeeds — the operator is confirming it explicitly) when the
incoming bundle never expires or expires further out than the threshold.

`federation rotate` keeps a domain's **own** bundle fresh on the other side of
that lifecycle. It pushes the expiry to `--lifetime-days` out, unions any
`--add-signing-key`/`--add-pin` material with the existing sets — the grace
window: an old key stays valid until a later `--retire-signing-key`/`--retire-pin`
drops it, so a peer that has not re-fetched keeps verifying — and rewrites the
bundle in place, saving the prior one as `<bundle>.prev` (or `--backup PATH`).
Retiring material the bundle does not hold, or a non-positive lifetime, is refused
before anything is written. The rotation changes the fingerprint, so it is followed
by the same out-of-band ceremony before peers re-import. It mints no keys of its
own: the `--add-*` values are ids the domain generated and enrolled through its
existing signing-key and certificate tooling.

`federation relay` performs a governed operator action **on** a peer hub over the
same federation transport, rather than managing peerings. The first action is
`release` — an operator whose domain is granted the `release` verb in a namespace
the peer owns force-releases a stuck lease held on that peer, without a shell on
it. The peer authorises the relay deny-by-default (a trusted live certificate or
an explicitly enrolled registration identity, the peering's scope, and namespace ownership) and audits it with the verified peer, the
asserting operator, and the previous holder, so a lease revoked across hubs stays
attributable. `--local-id` must match a serving grant on the peer, `--operator`
records who asked (default: the OS user), and the exit code is `0` when the peer
applied the action, `1` when it refused it or there was nothing to release, `2`
when the relay never reached the peer — the fail-closed case — and `3` when the
peer recorded the relay pending a second operator's approval (see two-person
approval below). Only registered actions relay: an unknown action is refused,
never smuggled through the wire.

For a retryable release, pass `--idem-key KEY`. The key is scoped by the verified
federation principal, resolved sender, and request type; an origin hub preserves it when
forwarding, and the owner binds it to canonical request content. The owner commits the
release, inbound relay provenance, exact verdict, and evidence intent in one transaction.
An identical retry re-runs the serving identity, scope, and namespace-ownership gates
before replaying that exact verdict; a different principal or changed content cannot reuse
the stored operation. This applies to a single-person release and to the second request
that completes a two-person quorum. The first/pending approval and its audit publish
together. A durable hub reconstructs validated inbound pending audits after restart;
a later terminal audit removes that pending entry, while malformed or contradictory
audits fail closed. Restoration never manufactures a completed approval or a second
principal. An unchanged keyed pending request can replay its exact stored verdict,
including after restart; current authorization gates run before replay. That
historical response is not a fresh live pending-state snapshot. Give each operator
request its own retained key. The
forwarding hub's outbound audit is also outside the owner's local transaction.

`--reason` records why the action was relayed, in the audit on both hubs; `--break-glass`
tags it a distinct emergency override. A hub started with reason-required receipts refuses
a relay that carries no reason, so a team or production deployment can hold every governed
cross-hub action to an auditable why.

A hub can also require **two-person approval**: an authorised relay is not applied on its
own but recorded pending, and carried out only when a second, *distinct verified federation
principal* relays the same action (same namespace and task). Distinctness is bound to the
federation trust domain after serving-policy identity verification — the descriptive
`--operator` label,
sender name, configured signing-key id, and certificate are not separate identities. Aliases and
key or certificate rotation within one domain cannot manufacture quorum. The first relay returns
exit `3`; another label backed by the
same verified principal stays pending; a distinct principal completes the quorum and the peer
applies it. Both opaque principal fingerprints and human-readable labels are audited. The
policy is a hub setting (`require_two_person_relay`), off by default; break-glass does not bypass
it — an emergency still needs a second verified principal.

With `--idem-key`, the pending approval ledger and its audit event publish through the
same serialized candidate boundary, so an audit failure cannot leave an invisible live
approval and an in-flight keyed write cannot overwrite an unkeyed approval. The request
that completes quorum atomically removes the pending approval, releases the lease, commits
the final audit row and exact response, and publishes both live projections before
post-commit cancellation propagates. The earlier pending audit remains its own durable row.

The relay can also go **through** the operator's own hub instead of straight to the
peer: point `--peer` at your local hub, and if that hub is configured with a relay
route to the namespace's owner (a hub started with a relay-peer map, the operator-relay
counterpart of the claim-forwarding routes), it forwards the action to the owner on
your behalf and relays the verdict back — so the operator never needs the owning hub's
credentials, exactly as a claim routes through the claimant's hub. The originating hub
records an **outbound** audit event naming the requester and the destination owner, and
the owning hub records the **inbound** one when it applies the action, so a force-release
routed across hubs is attributable on **both** ends. A relay for a namespace the local
hub neither owns nor has a route to is refused fail-closed, never silently dropped.

```bash
synapse identity audit --identities ./identities.json          # audit declared identities for blockers
synapse identity audit --identities ./identities.json --json
synapse identity machine-key --sender proj/alice --sender proj/alice-rx   # print this machine's key as a trust-bundle entry
synapse identity machine-key --sender proj/alice --trust ./trust.json     # or enrol it directly (once per bundle)
synapse identity enroll proj/bob --operator ops/admin --key-id machine-… --public-key … --reason "new laptop"  # governed online enrolment on a hub with --identity-enrollments
synapse identity revoke proj/bob --operator ops/admin --key-id machine-… --reason "laptop lost"  # revoke an enrolled key
synapse identity git-key issue --registry ./git-keys.json --seat proj/alice --key-id alice-git-1 --private-out ~/.ssh/alice-git  # issue a seat's git commit signing key
synapse identity git-key allowed-signers --registry ./git-keys.json --out .github/allowed_signers  # git's allowed_signers from the registry
synapse identity git-key retire --registry ./git-keys.json --key-id alice-git-1   # rotation: what it signed before stays verifiable
synapse identity git-key revoke --registry ./git-keys.json --key-id alice-git-1   # compromise: the key leaves allowed_signers
synapse identity git-key list --registry ./git-keys.json --json
synapse identity role-key --role rigor_gate --scope 'GROUP/*' --out ./gate-e1       # a hybrid role key and its request
synapse identity root plan --request gate-e1/request.json --out plan.json        # prints the digest to approve
synapse identity role-sign --key ./gate-e1 --in doc.json --payload-type TYPE --out signed.json   # both halves sign
synapse identity role-verify --bundle bundle.json --in signed.json --payload-type TYPE           # who signed what
synapse identity root create --plan plan.json --approve DIGEST --public DIR --share DIR --share DIR --share DIR
synapse identity root check --share root-share-1.json --share root-share-2.json  # which root key two shares give
synapse acl shadow --policy ./acl.json --requests ./requests.json   # non-blocking deny-by-default evaluation
synapse policy-check --policy ./policy.json --receipt-json ./receipt.json   # advisory; --enforce to gate
synapse federation offer ./my-domain.json                      # validate own material; print fingerprints
synapse hub --port 8876 --federation-offer ./my-domain.json    # serve it to peer operators (token-gated)
synapse federation rotate ./my-domain.json --lifetime-days 90 --add-signing-key ed25519:new  # fresh expiry + a new key kept alongside the old for a grace window; backs up the prior bundle
synapse federation rotate ./my-domain.json --retire-signing-key ed25519:old  # after the grace window, drop the superseded key
synapse federation fetch ws://peer-hub:8876 --out ./peer-domain.json  # pull + fingerprints; NEVER imports
synapse federation fetch wss://peer-hub:8876 --pin sha256:<hex> --out ./peer-domain.json
synapse federation import ./peer-domain.json --confirmed-by ceo --source ws://peer-hub:8876  # after comparing
synapse federation list --store ./federation.json              # imported peer domains, provenance, and age
synapse federation list --store ./federation.json --max-age 90 # flag active peerings imported >90 days ago; exit 1
synapse federation revoke example.org --store ./federation.json
synapse federation relay release --peer ws://peer-hub:8876 --namespace TEAM-X --task build-7  # force-release a stuck lease on a peer hub
synapse federation relay release --peer wss://peer-hub:8876 --pin sha256:HEX \
  --client-certfile client.pem --client-keyfile client.key \
  --namespace TEAM-X --task build-7
synapse federation relay release --peer ws://peer-hub:8876 --namespace TEAM-X --task build-7 --reason "wedged by a crashed agent" --break-glass  # with an auditable reason, tagged break-glass
synapse federation relay release --peer ws://peer-hub:8876 --namespace TEAM-X --task build-7 --reason "wedged" --idem-key incident-2026-07-29-build-7  # safe single-person retry identity
synapse encrypt-key generate ./synapse.key                     # write a fresh owner-only 32-byte key file
synapse encrypt-key generate --from-passphrase ./synapse.key   # derive the key from a prompted passphrase (scrypt) instead of random bytes
synapse encrypt-key generate --from-passphrase --scrypt-n 65536 ./synapse.key  # tune the scrypt cost (n a power of two; also --scrypt-r/--scrypt-p)
synapse encrypt-key generate-wrapped ./synapse.wrapped.key     # envelope-encrypted key whose passphrase can be rotated later
synapse encrypt-key rewrap ./synapse.wrapped.key               # rotate that passphrase without re-encrypting any data
synapse encrypt-key generate-wrapped-pkcs11 --token-label synapse ./synapse.hsm.key  # requires an AES-key-wrap PKCS#11 token
synapse encrypt-key generate-wrapped-tpm2 ./synapse.tpm.key    # wrap the key with a TPM 2.0 device (RSA-OAEP)
synapse encrypt-key check ./synapse.key                        # verify its ownership, mode, and length
synapse encrypt-key envelope-init --ring ./aead.ring.json --service synapse-channel --purpose secret_broker_value --kid k1
synapse encrypt-key envelope-seal --ring ./aead.ring.json --counter-db ./aead-usage.db --tenant-id tenant-1 --entity-id secret:api:v1 --plaintext "secret"
synapse encrypt-key envelope-unseal --ring ./aead.ring.json --tenant-id tenant-1 --entity-id secret:api:v1 --envelope "v2:k1:..." --json
synapse encrypt-key envelope-rotate --ring ./aead.ring.json --kid k2
synapse encrypt-key envelope-retire --ring ./aead.ring.json --kid k1
```

`--from-passphrase` derives the 32-byte key from a passphrase (prompted twice)
with scrypt, whose cost is tunable via `--scrypt-n` (a power of two), `--scrypt-r`,
and `--scrypt-p` for a security/performance trade-off. A fresh random salt is used
per derivation and discarded — the written file is a normal key of record that
must be protected exactly like a random one, and the passphrase alone cannot
reconstruct it. Prefer the default random key unless a passphrase source is
specifically wanted.

`generate-wrapped` writes a different kind of key file — **envelope encryption**: a
random data key does the bulk AES-GCM, and a key-encryption key derived from the
prompted passphrase wraps it with RFC 3394 AES-KW. The salt is kept, so `rewrap`
can rotate the passphrase (unwrap with the old, wrap with the new) **without
re-encrypting any data** — the data key underneath is unchanged, so ciphertext
sealed before the rotation still decrypts. This is the model a hardware key store
(TPM or a compatible key-wrap HSM) plugs into: only the key-encryption key moves into
hardware, the wrapped-file format and the data key stay the same. Both commands
take the same `--scrypt-*` cost flags.

`generate-wrapped-pkcs11` is that hardware step. It wraps the random data key with a
key-encryption key through a **PKCS#11 module** supporting AES secret-key objects
and RFC 3394 `CKM_AES_KEY_WRAP`. A generated KEK is requested as sensitive and
non-extractable; an existing key's custody depends on its provisioned attributes.
SoftHSM provides software test coverage, not hardware protection. YubiKey PIV's
YKCS11 interface lacks these AES secret-key operations and is unsupported by
this backend. Qualify the exact token, firmware and module before claiming
hardware custody. Point it at the token with `--pkcs11-module` (or the
`PKCS11_MODULE` environment variable) and `--token-label`; the key-encryption key is
generated on the token on first use (or `--no-create-kek` to require a pre-provisioned
one), and the PIN comes from `PKCS11_PIN` or an interactive prompt. Needs the optional
`python-pkcs11` dependency (`pip install synapse-channel[pkcs11]`). The written file
records only the token and key labels — never the PIN or the module path — so loading
it at startup re-opens the token to unwrap the data key.

`generate-wrapped-tpm2` is the same hardware step rooted in a **TPM 2.0** device. A
decrypt-only RSA-2048 key-encryption key is derived from the TPM's storage seed and a
fixed template — the identical key every time, so nothing needs to be persisted as a
handle — and wraps the random data key with RSA-OAEP; the RSA private key is generated
inside the TPM and never leaves it. Point it at the device with `--tcti` (or the
`TPM2_TCTI` environment variable), defaulting to the in-kernel resource manager
`device:/dev/tpmrm0`; a software TPM such as swtpm (`swtpm:host=127.0.0.1,port=2321`)
serves for testing. Needs the optional `tpm2-pytss` dependency (`pip install
synapse-channel[tpm2]`). The written file records only the template version — no device
path — so loading it re-derives the same key inside the TPM to unwrap the data key.
Clearing the TPM hierarchy destroys the key-encryption key and, with it, access to the
data key, which is the intended way to make the store unrecoverable.

## Operator HMAC statements

The `encrypt-key attest-*` commands create and verify software statements.
They do not collect hardware measurements or verify a TPM quote:

```bash
synapse encrypt-key attest-policy-create --policy-id example ./statement-policy.json
synapse encrypt-key attest-create --policy ./statement-policy.json ./statement.json
synapse encrypt-key attest-verify --policy ./statement-policy.json --evidence ./statement.json
```

Optional `--pcr INDEX=HEX_SHA256` values are caller declarations. Without them,
creation copies the policy's expected values. Verification checks their HMAC
and policy match; it does not prove measured boot. A nonce is signed, but no
verifier-issued challenge or age is checked and the nonce is not consumed.
The same statement may verify repeatedly. The historical `tpm2-quote` label
also selects the 32-byte-key software path; an AK trust anchor or installed
TPM library does not make this a hardware quote verifier.

The CLI identifies success as software statement verification and reports
that hardware quote and freshness were not verified. Keep the policy key
private. A hardware KEK backend and independently qualified quote/freshness
verification are separate boundaries. See
[software statement verification](at-rest-encryption.md#software-statement-verification).

## Experimental surfaces

Newer, advisory surfaces whose shape may still change before 1.0. `sandbox`
validates a capability manifest and pre-flights or runs a `.wasm` tool against
it (running needs the `wasm` extra). For `sandbox run --json`, check the receipt's
`exit` field. Fuel exhaustion and timer interruption return `trap:out_of_fuel`
and `trap:epoch_deadline` respectively, even when the CLI emitted the receipt
successfully. With `--attest DB --json`, stdout contains only the receipt.
The CLI confirms the journal write on stderr. If the write fails after
execution, the CLI reports the error on stderr, leaves stdout empty and
exits with code 2.

`workflow` validates a declarative workflow
and compiles blackboard task declarations for agents to execute. Step-level
`requires` predicates (`receipt`, `tests`, `policy`, `approval`, `sandbox_run`,
`mailbox`, `dead_letters`, or `claim`) compare values in a caller-supplied
`--evidence` JSON snapshot to hold or ready tasks. This is declared readiness;
it neither independently verifies signatures, tests or approvals nor executes
agent work;
`workflow contention FILE DB` additionally joins the compiled task ids to the
durable log, running the same offline yield-advice analysis as
`synapse causality contention` but keeping only the overlapping live-claim
pairs a workflow task is party to (whether it keeps or yields); pairs outside
the workflow are counted in a trailing note instead of shown, the exit code
signals scoped collisions only (`0` none, `1` at least one, `2` on an invalid
workflow, missing store, or the `--max-nodes` ceiling); `participant`
is the operator surface over the Participant Fabric — `list` probes each
registered provider driver (agy, claude, codex, gemini, grok, kimi, ollama,
ollama-api) without taking a turn, and `ask` runs exactly one turn against one
provider and prints the answer, or the full typed turn result with `--json`.
Grok turns are enabled after the native `thought` / `text` / `end` stream was
captured from stable Grok 0.2.93; Gemini turns are likewise enabled from its
real-emitter capture, and Antigravity CLI (`agy`) turns from captures of real
1.5.10 turns. The three schema flags remain wired as fail-closed gates for a
future wire change. An `agy` turn runs `agy --print … --output-format
stream-json --mode plan`, never with `--dangerously-skip-permissions`; headless
mode cannot ask for a permission, so a turn that ends without an answer after a
tool was denied is an error that names the denied actions. Antigravity CLI
coordination skills install through `synapse adapters install agy`
(`~/.gemini/config/skills/synapse/SKILL.md`) or explicit
`synapse adapters install agy-project` (`.agents/skills/synapse/SKILL.md`),
while `synapse adapters agy-claim-hook --print-config` emits its native
`PreToolUse` `hooks.json` claim-guard recipe (emitting `{"decision": "ask"}` on
pass so Antigravity CLI keeps its ordinary permission flow, and
`{"decision": "deny"}` on refusal). Grok coordination installs through
`synapse adapters install grok`, while
`synapse adapters grok-claim-hook --print-config` emits its native file-edit
guard recipe.
`--model`
is required for `ollama` and `ollama-api` (their drivers configure no default).
The `ollama-api` driver accepts HTTP and HTTPS endpoints and caps a reply at
8 MiB. A redirect from HTTPS must also use HTTPS.

The shared launcher captures output and applies the turn deadline for Claude,
Codex, Gemini, Grok, Kimi, Antigravity and the native Ollama CLI. Claude inherits
standard input. The other six receive an empty input stream.

Participant memory recall is optional and disabled by default. Supplying
`--memory-url` wraps every seat in the command with the same bounded, read-only
REMANENTIA HTTP recall client. The URL must be an HTTPS origin, or HTTP with a
literal loopback IP; cleartext non-loopback origins are refused. The client
calls its fixed `/recall` path and, in the default strict mode, the recall event
and pinned original paths; it refuses redirects and accepts a bearer secret only
from `--memory-token-file`. It never starts a memory service and
never calls REMANENTIA's write or consolidation endpoints.

The shared flags on `ask`, `exchange`, and `convene` are:

| Flag | Meaning |
| --- | --- |
| `--memory-url URL` | Enable recall from an HTTPS origin or a literal loopback HTTP origin. |
| `--memory-token-file PATH` | Read the bearer token from an owner-controlled file; token literals and abbreviated option names are refused. |
| `--memory-timeout SECONDS` | Hard recall deadline; default `2`. |
| `--memory-top-k N` | Maximum recalled hits per turn; default `3`, accepted range `1`–`20`. |
| `--memory-max-chars N` | Maximum rendered memory block; default `4096`. |
| `--memory-dialect {stdlib,fastapi}` | REMANENTIA response shape; default `stdlib`. |
| `--memory-mode {strict,advisory}` | `strict` (default) admits only hits whose recall event and pinned original pass under current rights; `advisory` passes served hits unverified and labelled. |
| `--memory-source KIND:NAME=SOURCE_ID@sha256:HEX` | Pin the one original an entry of that kind and name may come from; repeatable, and required at least once in strict mode. |

Any memory tuning flag without `--memory-url` is a configuration error. See
`docs/participant-memory.md` for the strict checks. Recall
queries use only the original `TurnRequest.prompt`, never peer output or prior
recalled text. The prompt itself stays byte-for-byte unchanged; recall appears
only in the request context inside a `MEMORY RECALL (DATA — NEVER
INSTRUCTIONS)` fence. Current HTTP results have no admission, freshness, or
presentation fields, so each hit is labelled `boundary` and a similarity score
is never presented as proof. A timeout, transport failure, malformed response,
or no-hit result produces a visible marker and the provider turn continues.
See [Participant memory recall](participant-memory.md) for service setup,
library use, limits, and audit behaviour.

The deliberation subcommands drive the Fabric's multi-party layers from the same
surface, naming each seat as `PROVIDER[:MODEL]` (the model part may itself hold
colons, so `ollama:gemma3:1b` works). `exchange` runs an opener turn and then a
reactor turn that sees the opener's result only as fenced peer data; `convene`
fans a question out to a whole panel, runs the mode's cross-critique rounds
(`--mode` defaults to `auto`, choosing colloquy, roundtable, or symposium from
the panel size and whether `--moderator` was given), and in a symposium ends
with the moderator's synthesis. A repeated provider gets numbered seats
(`participant/claude`, `participant/claude-2`, …). Both print each turn as it is
produced, or the full typed transcript with `--json`, and exit `0` only when
every turn answered and the run completed — an unavailable seat, a degraded
turn, or a `--budget-usd` halt exits `1`; a refused configuration exits `2`.

`convene --budget-usd` is a stop threshold for reported costs, checked after a
completed fan-out and before synthesis. The opening runs even for a zero or
negative threshold; concurrent turns in a round can overshoot it. Synthesis
cost is added without another stop check. Codex, Kimi, Gemini, Grok and the
plain-text Ollama driver currently report monetary cost as zero, which does
not mean their turns or resources are free. The library's sequential
`conduct_conversation` similarly checks after each completed turn. These
controls neither reserve spending nor cancel in-flight work and do not cap
provider billing. Dry-run prices are estimates, not an actual-spend ledger;
account-side limits and separately qualified accounting are needed for
financial enforcement.

`convene --dry-run` prints the plan without taking a single turn: the resolved
mode, its round count, and each seat's identity, readiness (health probes run —
they never cost a turn), planned turns, and estimated cost. Costs come from an
operator-supplied `--pricing` table (the same `model -> {input_per_1k,
output_per_1k}` JSON as `accounting report`) under printed per-turn token
assumptions (`--est-input-tokens`/`--est-output-tokens`, default 1000/500);
seats whose model has no price line are reported unpriced and excluded from the
total rather than counted as free. With `--budget-usd` the report states
whether the estimate fits. Exit `0` when every seat is ready, `1` when any is
unavailable — so the dry run doubles as a pre-flight gate — and `2` for a
refused configuration or an unreadable pricing file.

`costs` reads opt-in session telemetry back from a hub SQLite event store —
offline, no hub connection, like `accounting report`. Sessions that emitted
`session_metric` progress notes (the orchestration loop with `emit_metrics`, or
any caller of the emit helper) appear as their latest cumulative snapshot per
`(agent, session)`: turns, errors, abstentions, token pressure, metered spend,
mean latency, and the highest rate-limit utilisation seen, plus fleet totals.
When the emitting session names the coordination task it was advancing (a claim
or board `task_id`), that id rides each snapshot too, so a row can be read
against the work it was doing, not only its session.
Where `accounting report` answers what models cost, `participant costs` answers
how participant sessions are going and what they spent; both are descriptive
evidence, never an enforcement gate. Exits `0` for any produced report (even an
empty one) and `2` when the store is missing.

```bash
synapse sandbox validate ./manifest.json                # validate a capability manifest
synapse sandbox test ./tool.wasm --manifest ./manifest.json    # pre-flight without running
synapse sandbox run ./tool.wasm --manifest ./manifest.json --input ./in.json
synapse sandbox run ./tool.wasm --manifest ./manifest.json --approve --attest ~/synapse/audit.db  # run + record an audit attestation
synapse workflow validate ./workflow.json               # parse and validate
synapse workflow compile ./workflow.json --json         # compile into blackboard tasks
synapse workflow plan ./workflow.json --evidence ./evidence.json  # compare declared readiness values
synapse workflow contention ./workflow.json ~/synapse/hub.db   # yield advice scoped to this workflow
synapse participant list                                # readiness of every provider driver
synapse participant ask ollama "summarise this diff" --model llama3   # one turn, print the answer
synapse participant ask pi "review this diff" --model PROVIDER/MODEL --pi-binary ./integrations/pi/node_modules/.bin/pi
synapse participant ask claude "review src/foo.py" --context "be terse" --json
synapse participant ask claude "review src/foo.py" \
    --memory-url http://127.0.0.1:8001 \
    --memory-token-file /run/secrets/remanentia
synapse participant exchange "is this design sound?" claude codex   # opener + reviewing reactor
synapse participant exchange "is this design sound?" claude codex \
    --memory-url http://127.0.0.1:8001 \
    --memory-token-file /run/secrets/remanentia
synapse participant convene "how should we cache this?" claude codex ollama:gemma3:1b \
    --mode symposium --moderator claude --budget-usd 2.50 \
    --memory-url http://127.0.0.1:8001 \
    --memory-token-file /run/secrets/remanentia          # panel + moderated synthesis
synapse participant convene "…" claude codex --dry-run --pricing ./prices.json \
    --budget-usd 2.50                                   # plan + cost estimate, no turns taken
synapse participant costs ~/synapse/hub.db              # per-session spend and telemetry + totals
synapse participant costs ~/synapse/hub.db --json       # the same report, machine-readable
```

For a local OpenCode participant, `--opencode-binary ./tools/opencode`
selects a program relative to `--opencode-directory`. The version check
and the turn use the same executable path. Choose a project you trust.

The [OpenCode API participant](opencode.md#participant-fabric) checks that
each reply belongs to the requested session. Cancelling a dispatched turn
requests an abort for that session. Confirm server state before retrying.

The pinned pi RPC participant defaults to no tools. Its optional coding mode
requires an exact project, repository, task and live claim epoch; query the
epoch with `synapse adapters pi-claim-status`. See the [pi participant guide](pi.md)
for the extension installation and the complete command. Pi `write` and `edit`
checks are cooperative pre-tool guards; `bash` and unknown tools are denied.

Headless provider prompts are an execution trust boundary, not shell text.
SYNAPSE passes them as one argv value without a shell. The default Claude wrapper
requests disabled built-in tools, an empty strict MCP configuration, safe mode,
disabled skills/browser integration and plan permissions. Fresh Codex turns request
its read-only sandbox; the resume argv does not reapply that flag, so the resumed
session's effective permissions must be independently qualified. Gemini, Grok and
Kimi wrappers request their configured planning or approval modes. These argv
settings are not proof of enforcement across every vendor version, session or
external effect; an unsupported-option refusal is a failed turn, not a successful
compatibility check. Model output and peer contributions remain
untrusted data and are fenced before another participant receives them. The
fences are text labels, not an escaped structural format or proof of model
resistance to prompt injection. Metadata and repeated marker text remain
untrusted too. For Ollama, offline inference depends on a locally provisioned
daemon and model: this wrapper does not enforce offline mode, rule out remote
or cloud-backed configuration, or establish licence eligibility or zero cost.

The guarded human-readable surfaces include Participant Fabric answers and health
details, hub and peer snapshots, mailbox identities, routing and resource
fields, capability-directory and outbound-MCP results, workflow-contention,
event-query, memory-recall, and accounting reports, relay verdicts,
acknowledgement errors, chat, and channel text; each
renders terminal control characters as visible escape notation. Machine-readable
JSON modes keep their stable JSON contract. Operator hints for mailbox replay,
dead-letter draining, lease release, federation exchange, SQLCipher restart,
redeploy, scaffolding, and claim commands apply the same shell and option
boundaries before they are shown for copying.

For a secured hub, pass `--token-file FILE` to the commands that connect to it. The
form `--token SECRET` works as well and shows the token to everybody who lists the
processes.

Run any command with `--help` for its full set of options. Those that no other
section explains are listed under [Further options](#further-options).

A Git claim timeout is an **unknown outcome** (exit `3`), not proof of denial. Use `--confirm-only` with the original identity and scope to verify an exact live lease without replaying a mutation. [Claim recovery](git-claims.md#claim-outcomes-and-recovery).

### Model recommendation and escalation

```sh
synapse models recommend --class plan-review --author-vendor openai --risk high --json
synapse models escalate --class plan-review --author-vendor openai \
  --to anthropic/another-eligible-model --reason "Review a second independent option"
```

The recommendation command reads local owner policy and allowance evidence.
It returns exit 0 for a model or registered runner, 3 when no model qualifies
and 2 for invalid inputs. JSON on exit 0 or 3 uses
`synapse.model-recommendation.v1`. An escalation records one explicit choice
of another eligible model in the owner-local journal. Neither command
dispatches a turn or modifies a running task. See
[task-class routing policy](entitlements.md#task-class-model-recommendation)
for file formats and hosted-account choices. `ledger_as_of` is the oldest
observation among the selected model's matching allowance buckets. It is
null when the result has no model allowance observation.

### Apply a model choice to one seat

```sh
synapse models apply --seat slot-alpha --class plan-review --author-vendor openai \
  --grants "$HOME/.config/synapse-channel/model-apply-grants.json"
```

Use an owner-assigned seat reference in the allowance ledger's `clock_start`
binding. The reference matches `[a-z0-9][a-z0-9-]{2,62}`. Choose a reference
independent of hostnames and seat identities. One current grant must name that
exact reference as its `component` and contain both `operation-execute` and
`seat.model.apply` in its `permissions` list. The subject defaults to
`SYN_IDENTITY`. An explicit `--subject` must agree with that identity when set.
The command reads the grants file through the owner-only file loader. An approved
grant and nonempty subject are required before reading the allowance ledger or
opening the journal. Refusals before authorisation are returned directly to the
caller. The opaque-reference check uses local caller names and the owner
ledger's account IDs, labels, hosts and seats. The recorded `grant_digest`
hashes only the matching grant entry using the canonical frame JSON encoding.

Apply recomputes the recommendation from current owner policy. Every bucket that
covers the selected model must have an observation within the previous ten minutes.
When the bound account lists sign-in fingerprints, the bound seat itself must
have a reading with an accepted fingerprint from the same ten minutes, and no
newer verified sign-in on another account.
The oldest matching observation is included in the recommendation digest.
The catalogue date follows its own verification window. `--escalation-ref`
selects a recent owner-local escalation for the same class and an eligible
model and account. Both paths respect owner pins. The optional `--pins` file
defaults to `seat-pins.json` alongside the model catalogue and supports partial
pins such as this one.

```json
{"schema":"synapse.seat-pins.v1","pins":{"slot-alpha":{"effort":"high"}}}
```

A qualified adapter declares pre-start or between-turn support and holds the
exact seat idle while the grant, pin, binding and recommendation are checked
again. It can change the model and effort on the existing account. An adapter
that reports an observed state must echo the account ID along with the model
choice. A different account is a read-back mismatch. An invalid observed
state leaves the result unknown. The journal records the verification status
and keeps the account ID out of its events. A new operation without a
qualified adapter returns `refused` with `no_transport`. The installed CLI has
no default adapter.

Apply records an intent in an owner-local journal before dispatch. It records
at most one refusal per seat reference and reason in each ten-minute window.
Suppressed refusals are counted durably and the next recorded refusal carries
the count for the previous window. Earlier journal events remain immutable.
Exit 0
means an applied result with verified or unavailable read-back. Exit 2 means
a refusal or invalid input. Exit 3 means an in-flight or unknown result, or
a read-back mismatch. A repeated recommendation returns the recorded result.
An unresolved intent is marked unknown during authorised recovery. An unknown
result blocks every new apply on the same seat until an operator inspects the
seat and resolves the exact outstanding digest.

```sh
synapse models resolve-unknown --seat slot-alpha --digest "$UNKNOWN_DIGEST" \
  --resolution not_applied --grants "$HOME/.config/synapse-channel/model-apply-grants.json"
```

The resolution needs a separate exact operator grant with `operation-execute`
and `seat.model.resolve` in the same grant entry. Use `applied` or `not_applied`
according to the observed seat state. Resolution appends an owner-local event.
A later apply needs a fresh recommendation digest. The earlier digest keeps its
unknown history and stays ineligible for replay.

### Sourced model catalogue

Use the catalogue to record dated token rates for participant routing.
Import an approved snapshot from a local file. The verifier checks the
schema, source URL format and UTC dates without contacting a provider.

```console
synapse models catalog verify prices.json
synapse models catalog import prices.json
synapse models catalog show
```

The installed file is `$XDG_CONFIG_HOME/synapse/model-catalog.json`, with
`~/.config` as the default configuration root. Provide a file to show or
verify to inspect a snapshot without installing it. Use `--to` with import
for a separate destination. An import replaces the entire snapshot
atomically.

A version-one document has a schema string and a rows array. A row names
the exact provider and model, the currency, the source URL and the date
on which the operator verified the quote. Prices are per 1,000 tokens.
These example records use the publishers' standard uncached API rates
as verified on 2026-12-04.

```json
{
  "schema": "synapse.model-catalog.v1",
  "rows": [
    {
      "provider": "openai",
      "model": "gpt-5.2",
      "currency": "USD",
      "input_per_1k": 0.00175,
      "output_per_1k": 0.014,
      "source_url": "https://developers.openai.com/api/docs/pricing",
      "verified_at": "2026-12-04"
    },
    {
      "provider": "anthropic",
      "model": "claude-sonnet-5-5",
      "currency": "USD",
      "input_per_1k": 0.002,
      "output_per_1k": 0.010,
      "source_url": "https://platform.claude.com/docs/en/about-claude/pricing",
      "verified_at": "2026-12-04"
    }
  ]
}
```

Use a quote applicable to the metered account and workload you intend to
route. Recheck its published rates before refreshing its date. The
catalogue does not substitute standard prices for another context band,
service tier, or subscription allowance.

Optional tags declare task capabilities. To merge a saved built-in OpenAI
Codex app-server `model/list` response, add `--model-list codex FILE` to
import. To merge a saved Claude Models response, use `--model-list anthropic FILE`. The adapters only attach tags to existing, exact
provider/model rows. The source URL, prices and verification dates remain
those of the imported quote.

The participant orchestration API reads the installed snapshot once per
session. Set `ModelCandidate.provider` to the catalogue provider identifier
when the seat name differs from it. A matched quote expires 30 days after
midnight UTC on its verification date. An expired or future-dated quote
cannot select that candidate. The existing data-class, quota, currency
and explicit metered-use requirements still apply.

### Allowance snapshots

``synapse models budget`` emits a read-only JSON snapshot for an existing
vendor login. Use a local account label and identify the seat. The host
defaults to the current machine and the seat to ``SYN_IDENTITY``.

```console
synapse models budget codex --account primary --seat PROJECT/worker
synapse models budget agy --account primary --seat PROJECT/worker
synapse models budget grok --account primary --seat PROJECT/worker
```

Codex reads rate limits through its stdio app-server. [Codex rate-limit protocol](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt)
Agy reports plan buckets through its usage command. Grok reports
``unknown`` pending verification of its plan response with a running
Grok leader. Reading an allowance leaves model turns and the spend
ledger untouched.
Live readers use the seat's executable search path and discard vendor
stderr. Version and usage commands receive closed stdin. The Codex
app-server uses a private pipe for its read-only requests.

For Claude, use ``claude-statusline`` with a captured status-line JSON
record or ``claude-stream`` with an existing stream of rate-limit events.
Pass the original observation time and CLI version with captured input.
Use ``--input -`` to receive the capture on stdin.
[Claude status-line fields](https://code.claude.com/docs/en/statusline#available-data),
[Claude stream events](https://code.claude.com/docs/en/agent-sdk/typescript#sdkratelimitevent)

```console
synapse models budget claude-statusline --account primary --seat PROJECT/worker \
  --input quota.json --observed-at 2026-12-04T03:27:00Z --cli-version 2.1.336
```

A snapshot reports the source, CLI version, UTC time and known bucket
values. Codex includes the reported plan type when recognised. Unknown
plan, duration, reset, and reservation values remain null.
The reader discards provider identity and payment fields. Account labels
must use ordinary identifier characters and cannot contain an e-mail
address. An explicit not-started Agy window is separate from an
unavailable reset time.

When the owner's fingerprint key is installed, the snapshot also carries
`account_fingerprint`. This keyed fingerprint names the vendor account that the reader's
configuration is signed in to. Claude readers use the configuration
directory in `CLAUDE_CONFIG_DIR`, or the home directory. Codex asks its
app-server for the signed-in account. Agy and Grok report
`identity_unsupported`. Without a key, `fingerprint_reason` is
`no_fingerprint_key` and no vendor identity is read. `--fingerprint-key`
selects another key file.

```console
synapse entitlements fingerprint-key init
synapse entitlements fingerprint-key digest
```

`init` creates a random owner-only key and prints its digest. Copy the
same key file to each machine that collects readings, and compare the
`digest` output to confirm that the machines agree.

Use `synapse entitlements import-allowance` to record one owner-only
snapshot under an explicitly bound account (`--account-id`), or under the
one account whose binding accepts its fingerprint (`--auto`). Use
`show-allowances` to inspect headroom and reset history, and
`export-allowances` to create a dated file beside a register.
[Allowance account bindings and commands](entitlements.md#import-subscription-allowance-observations)

Use `synapse entitlements notify-allowances --file CONFIG` to preview
reset and lapse notices. Add `--send` to route them to the exact configured
seats through a private-directed hub. Keep the same `--receipts PATH` on
retries so the command can recognise earlier attempts.
[Allowance alert setup](entitlements.md#notify-owners-of-resets-and-approaching-lapses)

## Reading an inbox on another machine

The default `syn inbox` reads `$SYN_HOME/feed.ndjson` where the command runs.
An SSH or Tailscale connection to a central hub does not synchronize that file.
A wake can therefore arrive while the local inbox remains stale. Select the
hub source explicitly:

```bash
syn inbox --source hub --uri ws://127.0.0.1:8876 --name PROJ/terminal --limit 50
# For a token-gated endpoint, add --token-file /path/to/owner-only-token.
export SYN_INBOX_SOURCE=hub
export SYNAPSE_URI=ws://127.0.0.1:8876
syn inbox
```

Each call returns JSON with `available`, `identity`, `hub_id`, `cursor`,
`messages`, `has_more` and `source`. A first read, when no cursor is stored,
shows the newest page and records the journal tail. `has_more` is false on
that page. Older mail is an explicit start, which names the connected hub
and pages forward from that sequence:

```bash
syn inbox --source hub --since 0
```

`--since` is a nonnegative journal sequence. Sequence 0 with that known hub
is the oldest page, not the newest page. Repeat while `has_more` is true,
including pages without matching messages. A request scans at most 1,000
chat rows, returns 1–100 matching messages, and has a 7 MiB encoded-message
budget. Ascending reads retain old unread messages through long gaps. A
single message exceeding that budget refuses the read.

The endpoint and exact identity select an owner-only cursor under
`$SYN_HOME/hub-inbox-cursor/`, bound to the actual hub identity. Feed offsets
and waiter ACKs do not substitute for this sequence cursor. Corrupt cursors,
a different hub, a cursor beyond retained history, an absent journal or an
unsupported response return unavailable without advancing the cursor.
The reader ignores pages without a matching request ID. If the hub returns
more messages than requested with `--limit`, the reader rejects the whole
page and keeps the previous cursor. There is no automatic local-feed fallback.
Journal retention bounds recovery.

The command connects as the requested identity without takeover. If that
identity already has a connected MCP bridge, call its `synapse_inbox` instead.
`--as` and `SYN_ALIASES` select additional exact identities in hub mode; each
must be admitted by the hub. Project-wide reads require the feed source.
Channel-tagged chat is excluded and uses channel history. A read records
reader consumption, not model processing. Failed cursor writes may cause
messages to repeat.

## Explicit advisory ranking

The separate opt-in `synapse reputation` command ranks recorded evidence for
human triage and lists source sequences. The default evidence graph remains
unranked. The projection does not authorise execution or change routing;
self-attested evidence and row authentication do not independently verify work.
See [advisory agent ranking](reputation.md) for counts, read-only snapshots,
existing key requirements, complete-read budgets and filters.

## Further options

These options are explained in no other section. A default of `none` means that the
option has no value unless you give one.

| Command | Option | Default | Meaning |
| --- | --- | --- | --- |
| `hub` | `--log-format` | `text` | Log lines as readable `text` or as one JSON object per line (`json`). |
| `hub` | `--max-history` | `10000` | Chat messages that the hub keeps in memory. |
| `hub` | `--max-unauth-clients` | `none` | Sockets that may be in the middle of signing in at once on a secured hub; without it the limit of `--max-clients` holds. |
| `hub` | `--max-offers-per-agent` | `64` | Live resource offers of one agent before the hub refuses a new one. |
| `hub` | `--max-paths-per-claim` | `512` | Different paths one claim may name before its scope widens to the whole worktree. |
| `hub` | `--compact-hint-threshold` | `100000` | Records in the event log above which the hub suggests `synapse compact`. |
| `hub` | `--warn-stale-recipients` | on | Treat a directed recipient that is connected but not proven able to wake as absent: the message becomes a dead letter and the sender gets `no_live_recipient`. `--no-warn-stale-recipients` restores the older check of the socket alone. |
| `hub` | `--recipient-liveness-window` | `90` | Seconds after its last own reaction in which a recipient counts as live. |
| `hub` | `--waiter-liveness-window` | `20` | Seconds without a keepalive after which a waiter no longer vouches for its agent. |
| `hub` | `--multihub-watch-token` | `none` | Token that the hub sends to secured peers that it watches. |
| `hub` | `--claim-peer-pin` | `none` | Certificate pin `HUB_ID=sha256:HEX` of the hub that owns a claim namespace; repeat it for each. Required for every claim route when `--multihub-client-certfile` is set. |
| `hub` | `--relay-peer-token` | `none` | Token that the hub sends to every relay peer. |
| `worker` | `--max-context` | `8` | Recent chat messages that the worker gives to the model. |
| `worker` | `--reply-target-mode` | `all` | `all` answers to everybody, `sender` to the asking agent alone. |
| `worker` | `--capability-card-lifetime-seconds` | `300` | Lifetime of the signed capability card. |
| `team` | `--no-workers` | off | Start the hub without its workers. |
| `team` | `--fast-model` | `none` | Model of the fast worker. |
| `team` | `--reason-model` | `none` | Model of the reasoning worker. |
| `quickstart-coding` | `--keep` | off | Keep the temporary workspace when no path was given. |
| `participant ask` | `--topic` | `none` | Topic id that ties this turn to others; a new one without it. |
| `participant ask` | `--pi-synapse-bin` | `synapse` | Path of the `synapse` program that the Pi host calls. |
| `progress beat` | `--started-at` | `none` | Start of the lifetime; counts only when the progress file does not exist yet. |
| `arm` | `--broadcasts` | off | Wake on routine broadcasts too. |
| `arm` | `--no-mailbox` | off | Do not replay what arrived while the waiter was away. `syn-wait` replays by default, a bare `synapse arm` does not. |
| `arm` | `--reconnect-delay` | `1` | Seconds before the next attempt after a lost connection. |
| `waker uncertain` | `--marks-dir` | `none` | Folder of the wake marks; the data folder without it. |
| `status` | `--plain` | off | ASCII alone, for prompts that cannot show other characters. |
| `dashboard` | `--refresh-seconds` | `5` | Seconds between two refreshes of the HTML page. |
| `dispatch` | `--suggestion-ttl` | `900` | Seconds after which a suggestion that nobody claimed is open again. |
| `dispatch` | `--capacity` | `1` | Active claims that one seat may hold. |
| `dispatch` | `--outbox` | `none` | File of the suggestions; `~/.synapse/dispatch-outbox/<project>.jsonl` without it. |
| `capability-card keygen` | `--expires-at` | `none` | End of the key's validity, as Unix time. |
| `capability-card sign` | `--manifest-digest` | `none` | Digest of the manifest that the card names. |
| `capability-card sign` | `--signed-at` | `none` | Time of the signature, as Unix time; now without it. |
| `capability-card sign` | `--lifetime-seconds` | `300` | Lifetime of the card when `--expires-at` is not given. |
| `capability-card verify` | `--clock-skew-seconds` | `30` | Difference between two clocks that the check forgives. |
| `deliberate conclude` | `--receipt-key` | `none` | Private key that seals the package as a signed receipt. |
| `worker-session` | `--syn-bin` | `syn` | Program that starts the waiter beside the session. |
| `worker-session` | `--terminal-tmux` | `auto` | Run an interactive provider in a lasting tmux session: `auto`, `on` or `off`. |
| `worker-session` | `--tmux-session` | `none` | Name of that tmux session; the identity without it. |
| `service hub-restart` | `--hub-unit` | `synapse-hub.service` | Name of the hub's user unit. |
| `service hub-restart` | `--lock-file` | `none` | Lock file of the restart; the redeploy lock below `XDG_RUNTIME_DIR` without it. |
| `channel create` | `--label` | `none` | Name of the channel for people. |
| `encrypt-key generate-wrapped-pkcs11` | `--key-label` | `synapse-at-rest-kek` | Label of the wrapping key in the token. |
| `encrypt-key generate-wrapped-cloud-hsm` | `--master-key-file` | `none` | Owner-only file with the 32-byte master key; required for `local-aes-kw`. |
| `encrypt-key envelope-seal` | `--in` | `none` | File with the plaintext. |
| `encrypt-key envelope-seal` | `--hard-limit` | `1073741824` | Seals of one key after which the command refuses. |
| `encrypt-key envelope-seal` | `--soft-limit` | `268435456` | Seals of one key after which the command asks for a rotation. |
| `row-mac rotate` | `--force-hub-stopped` | off | Rotate a store that is older than the hub's writer lock. The hub must be stopped. |
| `token-set new` | `--not-before` | `none` | Start of validity, `YYYY-MM-DDTHH:MM:SSZ`; now without it. |
| `mcp-call` | `--args-json` | `none` | All arguments of the tool as one JSON object. |
| `a2a-card` | `--bridge-name` | `SYNAPSE CHANNEL` | Name on the agent card. |
| `a2a-card` | `--description` | `none` | Description on the agent card. |
| `a2a-card` | `--documentation-url` | `https://anulum.github.io/synapse-channel` | Address of the documentation on the agent card. |
| `a2a-serve` | `--target-allow` | `none` | Seat `PROJECT/SEAT` that a caller may select in place of `--target`; repeat it for each. `all`, a pattern, a peer address and an empty name are refused at the start. |
| `a2a-serve` | `--mtls-client-ca-file` | `none` | CA bundle for client certificates on the bridge's own HTTPS. Needs `--tls-certfile` and `--tls-keyfile`. |
| `adapters claude-continuity-hook` | `--event` | `none` | Event that called the hook: `user-prompt-submit`, `session-start`, `stop`, `pre-compact` or `post-compact`. |
| `adapters kimi-claim-hook` | `--kimi-config` | `none` | Configuration file in place of `$KIMI_CODE_HOME/config.toml`. |
| `adapters opencode install` | `--mcp-timeout-ms` | `30000` | Milliseconds that the client waits for the MCP server. |
| `git-init` | `--service-project` | `none` | Project of the generated services; the name of the current folder without it. |
| `git-init` | `--service-identity` | `none` | Identity whose waiter the services arm; the service project without it. |
| `git-release` | `--trigger` | `none` | Event that releases the claim, `commit` or `merge`; the hooks pass it. |
| `verify-release` | `--signature` | `none` | Signature, or a reference to one, for the receipt. |
| `work-state build` | `--unknown` | `none` | Operation id with an unknown outcome; repeat it for each. |
| `work-state build` | `--condition` | `none` | Condition that remains; repeat it for each. |
| `work-state build` | `--agent-claim` | `none` | Statement of an agent; repeat it for each. |
| `work-state build` | `--tool-result` | `none` | Report of a tool; repeat it for each. |
| `work-state build` | `--verified` | `none` | Subject and text of a statement that the receiver can check again; repeat it for each. |
| `compact` | `--finding-grace-seconds` | `none` | Remove findings whose validity ended more than this many seconds ago. |
| `compact` | `--settled-outbox-seconds` | `none` | Remove settled (delivered or retired) operation and delivery-receipt outbox rows older than this many seconds. |
| `compact` | `--undelivered-receipt-ttl-seconds` | `none` | Retire waiting delivery-receipt outbox rows older than this many seconds without deleting events. |
| `compact` | `--vacuum` | off | Give the freed pages back to the disk. It writes the whole database file again. |
| `federation relay` | `--peer-token` | `none` | Token of a secured peer hub. |
| `bundle export` | `--suite` | `ed25519` | Signature suite, `ed25519` or `ed25519+ml-dsa-65/v1`. |
| `bundle export` | `--from-seq` | `none` | First sequence number of the export. |
| `bundle export` | `--to-seq` | `none` | Last sequence number of the export. |
| `bundle verify` | `--trust-file` | `none` | JSON file with the trusted signers. |
| `accounting record` | `--calls` | `1` | Number of model calls. |
| `accounting record` | `--cost` | `none` | Cost that the caller states for them. |
| `models apply` | `--journal-directory` | `none` | Folder of the journal of model changes. |
| `attention list` | `--max-items` | `50` | Alerts that the list shows. |
| `ttl-advice` | `--current-default` | `3600` | Lifetime in use, in seconds. |
| `ttl-advice` | `--min-samples` | `3` | Finished samples before the advice for everybody changes. |
| `ttl-advice` | `--min-owner-samples` | `3` | Finished samples before one owner gets advice. |
| `ttl-advice` | `--min-ttl` | `30` | Shortest lifetime that is advised, in seconds. |
| `ttl-advice` | `--max-ttl` | `14400` | Longest lifetime that is advised, in seconds. |
| `ttl-advice` | `--safety-multiplier` | `1.5` | Factor on the observed 90th percentile. |
| `native-record` | `--sender-native-session` | `none` | Session id of the sender in its own client. |
| `native-record` | `--recipient-native-session` | `none` | Session id of the recipient in its own client. |
| `native-record` | `--recipient-address` | `none` | Address of the recipient as the client wrote it. |
| `native-record` | `--native-call-id` | `none` | Id of the call in the client that records the message. |
| `native-record` | `--source-msg-seq` | `none` | Sequence number of the hub message that this one belongs to. |
| `native-record` | `--sent-at` | `none` | Time of the message in UTC; now without it. |
| `native-record` | `--tool-result-json` | `none` | What the client's tool reported, as JSON. |
| `native-hook claude` | `--register-dir` | `none` | Folder of the seat register. |
| `doctor` | `--send-name` | `none` | Sender whose name the check tries for replies by project; the resolved identity without it. |
| `doctor` | `--disk-warn-used-percent` | `95` | Used share of the disk that brings a warning. |
| `doctor` | `--disk-warn-free-mib` | `1024` | Free MiB below which the disk brings a warning. |
| `doctor` | `--a2a-insecure-off-loopback` | off | Judge as if `a2a-serve --insecure-off-loopback` were set. |
| `doctor` | `--mcp-policy` | off | Report the security state of the MCP server. |
