<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — provider mutation claim hooks
-->

# Provider mutation claim hooks

Synapse can stop a supported native mutation call before it runs unless the
configured identity owns the required live claim. Exact file tools require path
coverage for every target. Intercepted shell tools require an editable claim for
the complete worktree because arbitrary command text has no trustworthy declared
write set. Synapse never guesses write paths by parsing shell text.

| Provider | Covered native tool | Path source | Symbol-claim pre-edit use | Recipe format |
|---|---|---|---|---|
| Antigravity CLI (`agy`) | `write_file`, `edit_file`, `run_command` on `PreToolUse` | relative or absolute `toolCall.args.Path`; whole worktree for `run_command` | `edit_file` only | named `hooks.json` fragment (`~/.gemini/config/hooks.json` or `.agents/hooks.json`) |
| Claude Code | `Edit`, `Write`; `Bash` | absolute `tool_input.file_path`; whole worktree for `Bash` | `Edit` only | `settings.json` fragment |
| Codex | `apply_patch` (matcher aliases <code>Edit&#124;Write</code>); intercepted `Bash` | every add, update, delete, and move path in `tool_input.command`; whole worktree for `Bash` | no; patch payload requires whole-file claims | `hooks.json` fragment |
| Gemini CLI | `replace`, `write_file`, `run_shell_command` on the native `BeforeTool` event | relative or absolute `tool_input.file_path`; whole worktree for shell | `replace` only | `settings.json` `hooks` fragment |
| Grok | `search_replace` (plus `Edit` / `Write` / `MultiEdit` compatibility aliases and the older `write` spelling), `run_terminal_command` | relative or absolute `toolInput.path`; whole worktree for terminal commands | `search_replace`, `Edit`, and `MultiEdit` | global `~/.grok/hooks/*.json` fragment |
| Kimi Code | `Edit`, `Write`; `Bash` | relative or absolute `tool_input.path`; whole worktree for `Bash` | `Edit` only | `config.toml` fragment |
| OpenCode | `edit`, `write`, `apply_patch`, `bash` on `tool.execute.before` | `args.filePath`, or every add/update/delete/move path in `args.patchText`; whole worktree for `bash` | `edit` only | owned project/global plugin plus MCP config |

The decision requires the exact worktree, branch, path coverage, editable task
state, and unambiguous owner. A missing claim, competing owner, malformed event,
invalid Git context, stale state, unavailable hub, or query timeout produces the
provider's structured deny response. Successful checks print nothing for silent
hosts and emit `{"decision": "ask"}` for Antigravity CLI (whose `PreToolUse`
contract requires a `decision` field), leaving each provider's ordinary
permission flow unchanged without auto-approving tool calls.

A precise edit tool may provisionally use a `.synapse-symbol` claim for its
physical source file. A whole-file writer or patch tool still requires a literal
whole-file or parent claim because its payload cannot be proven symbol-bounded
before execution. If another owner holds any sibling symbol claim for the same
source in the same worktree and branch, the pre-edit decision is ambiguous and
denies both owners. Parallel sibling-symbol work therefore belongs in isolated
Git worktrees; the staged index gate below remains the authoritative proof of
which symbol the resulting change actually touched.
Git-aware claims and mutation targets are compared through the same canonical
identity: Git-index spelling, strictly resolved worktree-relative filesystem
path, Unicode NFC, actual filesystem case policy, and an existing object's local
device/object key. The resolver checks symlink, hard-link, junction, case and
Windows-short-name aliases at query time; it does not pin the namespace through
the later provider mutation. Resolution outside the worktree or
an unreadable, ambiguous, or display-misaligned identity is denied before the
provider mutates a file.

The matrix describes the named source recipes and recorded host contracts.
An installed version label alone does not qualify a new executable or prove
that its host loaded the hook; retain exact artifacts and real mutation results.

## Getting started

Claim the intended paths first:

```bash
synapse git-claim EDIT-AUTH \
  --paths src/auth \
  --name my-repo/codex \
  --auto-release-on manual
```

For a shell call, take an explicit whole-worktree claim by omitting `--paths`:

```bash
synapse git-claim SHELL-AUTH \
  --name my-repo/codex \
  --auto-release-on manual
```

That claim is intentionally exclusive. If the worktree contains any active
claim for another owner, the shell guard denies the call. Prefer native file
tools with bounded path claims whenever a whole-worktree lease is unnecessary.

Print the recipe for the provider you run:

```bash
synapse adapters agy-claim-hook \
  --identity my-repo/agy \
  --print-config

synapse adapters claude-claim-hook \
  --identity my-repo/claude \
  --print-config

synapse adapters codex-claim-hook \
  --identity my-repo/codex \
  --print-config

synapse adapters gemini-claim-hook \
  --identity my-repo/gemini \
  --print-config

synapse adapters grok-claim-hook \
  --identity my-repo/grok \
  --print-config

synapse adapters kimi-claim-hook \
  --identity my-repo/kimi \
  --print-config

synapse adapters opencode print-config \
  --identity my-repo/opencode \
  --asset plugin
```

With `--print-config`, these commands only print mergeable fragments and never
write provider configuration. Merge the Antigravity CLI fragment into
`~/.gemini/config/hooks.json` or workspace `.agents/hooks.json`, the Claude
fragment into `.claude/settings.json`, the Codex fragment into `.codex/hooks.json`,
the Gemini fragment into the `hooks` key of `.gemini/settings.json`, save the Grok
fragment as one global `~/.grok/hooks/*.json` file, or merge the Kimi fragment into
`$KIMI_CODE_HOME/config.toml` (default `~/.kimi-code/config.toml`), then use the
provider's normal hook inspection flow. Antigravity CLI's `hooks.json` `timeout`
field is in seconds (default 30), and workspace `.agents/hooks.json` loads only
for trusted workspaces. Codex requires operators to review and
trust a new or changed non-managed hook. Gemini's hook `timeout` field is in
milliseconds, and the printed fragment already uses that unit; Gemini also
refuses project-scope hooks inside untrusted folders. Grok global hooks are
always trusted; a project `.grok/hooks/` copy would require folder trust.

OpenCode has a reversible project/global installer that owns only its marked
plugin and marked `mcp.synapse` entry. It leaves empty plugins and explicit
`null` entries untouched. See [OpenCode file ownership](opencode.md#ownership-and-reversible-changes)
before installing or removing either asset.

```bash
synapse adapters opencode install \
  --scope project \
  --project . \
  --identity my-repo/opencode

synapse adapters opencode status --scope project --project .
synapse adapters opencode uninstall --scope project --project .
```

The adapter refuses unowned collisions, symlinks, non-regular or foreign-owned
files, unsafe modes, files changed before atomic replacement, oversized input,
and JSONC rewrites. It checks the selected root and each managed directory,
including directories created by a concurrent installer. See the
[OpenCode ownership rules](opencode.md#ownership-and-reversible-changes).

Kimi also has an explicit reversible installer:

```bash
synapse adapters kimi-claim-hook \
  --identity my-repo/kimi \
  --install-config

synapse adapters kimi-claim-hook --uninstall-config

# Install the user Skill and native hook together:
synapse adapters install kimi --identity my-repo/kimi --with-hook
```

The installer owns only the
`synapse-channel:kimi-hook:{begin,end}` block. It validates the surrounding TOML,
limits automatic edits to one MiB and rejects a final-component symlink, multiple
hard links or a config owned by another user. Keep the config and its parent
under your control. On POSIX a group write bit is acceptable only for a verified
private group belonging to the owner. The installer preserves an existing mode
and creates new files with mode `0600`. On Windows the installer applies an
owner-only access list before writing the temporary file. The marker block
follows the first line ending in a nonempty config, so an existing CRLF file
keeps its line endings through installation, updates and removal.

Each edit records the destination and the nearest existing parent, even for a
missing config. The installer checks each new directory, writes and syncs a
temporary file beside the config, verifies its identity and bytes, then checks
for concurrent edits before atomic replacement. The file stays open during
the comparison. On Windows, the path and the open file can report different
timestamps for the same file. The installer checks each timestamp against its
own earlier value and compares file identity, size and modification time across
both sources. If the installer reports that
the directory sync failed after a change, inspect the config before retrying.
The change has already taken effect. Kimi's host-level fail-open limitation
still applies after installation.

For a secured hub, pass a file path rather than a token value:

```bash
synapse adapters codex-claim-hook \
  --identity my-repo/codex \
  --uri wss://hub.example/ws \
  --token-file /run/secrets/synapse-hub-token \
  --print-config
```

The generated command contains the absolute token-file path, not its contents.
The hook timeout always exceeds both bounded hub-query phases. Provider recipes
reject a per-phase deadline above 299 seconds so their complete query remains
inside the hosts' 600-second hook ceiling.

## Ollama CLI

Synapse already exposes Ollama through both the real headless CLI participant
and the local REST participant:

```bash
synapse participant list --model gemma3:1b
synapse participant ask ollama "Reply with one word: ready" --model gemma3:1b
synapse participant ask ollama-api "Reply with one word: ready" --model gemma3:1b
```

Those participant turns generate text; they do not expose a Synapse-managed
filesystem tool or need a provider mutation hook. Ollama can also configure and
launch a separate coding host with a local model. For Codex:

```bash
ollama launch codex --model gemma3:1b
```

In that mode Codex remains the tool host. Install the Codex recipe in
`~/.codex/hooks.json`, review and trust it with Codex `/hooks`, and keep the
staged Git gate enabled. Launching Codex through Ollama changes the model route;
it does not turn Ollama itself into the mutation-enforcement boundary. The same
rule applies to other coding hosts offered by `ollama launch`: configure and
verify the native hook of the launched host.

## Inspect actual mutation posture

Use the read-only posture view after installing or changing hooks:

```bash
synapse adapters mutation-status --project .
synapse adapters mutation-status --project . --json
```

The command inspects the documented provider configuration paths and the real
Git repository metadata. It does not start a provider, contact a hub, invoke a
model, install a hook, or mutate a file. Its three provider facts are deliberately
independent:

- `runtime_detected` means only that the provider executable is on `PATH`;
- `configuration_state=configured` means that an exact Synapse hook command (or
  both owned OpenCode assets) was found in a safely readable configuration;
- `enforcement_status=not-verified` means static inspection did not prove that
  the host loaded or invoked the hook for a real mutation.

`partial` identifies a one-sided OpenCode installation. `invalid` identifies a
malformed or unsafe configuration that could not be inspected without relaxing
the ownership and mode boundary. The accompanying `configuration_detail` names
the reason without printing configuration contents or secrets.

The staged gate is reported separately. `ready-not-exercised` requires both the
staged-claim configuration and an executable pre-commit runner (or an exact
direct staged-check hook). It still reports `enforcement_status=not-exercised`:
the posture view does not stage a change or manufacture a claim merely to clear
its own diagnostic. Real commit-path tests remain independent evidence.
`hook_state=not-a-repository` means Git did not answer for the project;
`hook_state=inspection-limit` means Git answered with more than the 64 KiB the
inspection reads, for example through a very long `core.hooksPath`, so the
repository was not inspected. Both leave the gate `not-configured`.

Every report enumerates the covered write tools and the remaining unsupported
custom, MCP, direct-filesystem, provider crash/timeout, incomplete-interception,
and external-side-effect paths. The JSON schema is
`synapse.mutation-governance.v1`.

## What fail-closed means here

### Provider × fail-closed matrix (hook failure)

Synapse always converts **handled** failures into a structured deny on exit 0.
Hosts may still **fail open** when the hook process itself crashes, times out,
or returns non-JSON. That host residual is the fail-open matrix:

| Provider | Synapse handled failure | Host crash / timeout / bad JSON | Residual outside the covered hook path |
|---|---|---|---|
| Antigravity CLI (`agy`) | structured `decision=deny` on exit 0 for `write_file`, `edit_file`, and `run_command`; pass emits `{"decision": "ask"}` | `decision` is required by the built-in `hooks.json` reference; crash/timeout, missing-`decision`, and `--dangerously-skip-permissions` handling stay host-owned | `run_command`'s optional `Cwd` argument is not bound (checked against input `cwd` only); MCP, workflow, subagent, and future write-capable tools |
| Claude Code | deny on exit 0 for file tools and `Bash` | the recipe sets `"onFailure": "block"`, so on Claude Code 2.1.295 or newer a hook that cannot start, times out or exits with an unexpected code refuses the call (**fail-closed**); malformed JSON on exit 0 stays host-dependent | MCP, custom, and future write-capable tools |
| Codex | deny on exit 0 for `apply_patch`, shell, and unified exec matched as `Bash` | host documents PreToolUse as guardrail | later `write_stdin` calls do not repeat `PreToolUse`; MCP and future tools outside this recipe matcher remain outside |
| Gemini CLI | structured `decision=deny` on exit 0, including `run_shell_command` | plain non-JSON exit 1 is a warning (**fail-open**) | MCP, custom, and future write-capable tools |
| Grok | structured `decision=deny` on exit 0, including `run_terminal_command` | host fail-open on timeout/crash/malformed | custom and future write-capable tools |
| Kimi Code | structured deny on exit 0, including `Bash` | host documents fail-open on crash/timeout | custom and future write-capable tools |
| OpenCode | plugin throws before covered mutation, including `bash` | helper crash/timeout → throw (**fail-closed** for covered tools) | custom, MCP, and future write-capable tools |

See also [SECURITY.md — known limitations](https://github.com/anulum/synapse-channel/blob/main/SECURITY.md#out-of-scope--known-limitations)
for the residual that commit-time `git-claim-check` covers independently.

The Synapse handler returns a valid deny object on exit zero for every handled
parse, Git, state, transport, timeout, and unexpected runtime failure. This
avoids provider conventions in which an ordinary non-zero error means
"continue." It does not turn a native hook into a filesystem sandbox.

- **Antigravity CLI (`agy`):** the guard speaks the `hooks.json` `PreToolUse`
  contract from Antigravity CLI's built-in reference (installed 1.5.17) —
  camelCase `conversationId`, `hookEventName`, `cwd`, and
  `toolCall.{id, name, args}` for `write_file` (`Path`), `edit_file` (`Path`),
  and `run_command` (`CommandLine`). Because the `PreToolUse` contract requires
  a `decision` field (`allow`, `deny`, `ask`, or `force_ask`), a passing guard
  check emits `{"decision": "ask"}` so Antigravity CLI keeps its ordinary
  permission flow instead of auto-approving with `"allow"`. Every denial or
  handled failure emits `{"decision": "deny", "reason": …}` on exit zero.
  Handling of missing `decision`, crash/timeout, and `decision=ask` under
  `--dangerously-skip-permissions` is host-owned and not claimed here;
  `run_command`'s optional `Cwd` argument (checked against input `cwd` only),
  MCP, workflow, subagent, and other future tools remain outside this matcher.
- **Claude Code:** the matcher covers `Edit|Write|Bash`; `Bash` requires the
  whole-worktree claim. Custom and future write-capable tools remain outside.
- **Codex:** the hook validates every path named by `apply_patch`, including both
  sides of a move, and intercepts canonical `Bash` with the whole-worktree rule.
  Codex documents `PreToolUse` as a guardrail rather than a complete enforcement
  boundary. Shell and unified `exec_command` calls both match `Bash`; a later
  `write_stdin` continuation does not run `PreToolUse` again. MCP and other local
  tools can use Codex hooks, but they remain outside this recipe's deliberately
  bounded `Edit|Write|Bash` matcher, and specialised tool paths may opt out.
- **Gemini CLI:** the guard speaks Gemini's native contract — the `BeforeTool`
  event, `replace`/`write_file`/`run_shell_command` tool names, and a top-level
  `{"decision": "deny", "reason": …}` blocking response — verified against the
  installed 0.47.0 bundle source. Shell requires the whole-worktree claim. MCP
  remains outside this matcher, and Gemini treats a plain non-JSON exit 1 as a
  non-blocking warning, so handled failures always emit structured deny on exit 0.
- **Grok:** the guard speaks the installed 0.2.101 contract — camelCase
  `PreToolUse` input, native `search_replace` path data, and top-level
  `{"decision": "deny", "reason": …}` output. Grok's host runner treats hook
  timeouts, crashes, and malformed output as fail-open, so Synapse bounds the
  query and converts every handled failure to explicit deny JSON on exit zero.
  `run_terminal_command` now uses the whole-worktree claim rule. Future
  write-capable tools outside the matcher remain outside this bounded guard.
- **Kimi Code:** the handler converts all failures it receives into structured
  denial on exit zero. Kimi documents its hook runner itself as fail-open if the
  process crashes or exceeds the host timeout. Synapse leaves headroom and catches
  runtime exceptions, but it cannot change that host-level behaviour.
- **OpenCode:** the generated plugin accepts only an explicit allow response from
  the bounded helper process. A helper crash, timeout, excessive output,
  invalid UTF-8/JSON, ambiguous response, missing claim, or hub failure throws
  from `tool.execute.before` before `edit`, `write`, `apply_patch`, or `bash`
  runs. The plugin sends metadata only for `bash`; command text is neither parsed
  nor forwarded to the helper. Custom, MCP, and future tool names remain outside.

Do not describe these adapters as complete shell or operating-system isolation.
For a stricter deployment, combine them with provider sandboxing and deny
unneeded execution tools.

The complete boundary is narrower than coordination authority: provider hooks
cover only the native tools and host behaviours in the matrix above, and the
staged Git check covers only the index at commit time. Unsupported, custom, MCP,
or direct filesystem writers can alter the working tree outside those hooks;
some hosts fail open when a hook crashes or times out. Neither layer prevents
data exfiltration, network or service mutations, or other external side effects.
Use process sandboxing, network policy, and isolated Git worktrees where those
risks matter.

## Commit-time defense in depth

Install the Git gate even when a native edit hook is active:

```bash
synapse git-init --name my-repo/codex
synapse git-claim-check --staged --name my-repo/codex
```

The native hook stops covered edits early. The staged-path gate independently
checks every path before commit, including changes produced through a shell path
the host did not intercept or an external program. When a staged source has a semantic claim, it compares
`HEAD` with the Git index, maps both hunk sides through the local tree-sitter
parser, and checks the exact `.synapse-symbol` paths. Module-level edits,
add/delete/rename operations, unsupported or invalid syntax, ambiguous mappings,
and other incomplete evidence widen to the physical file and therefore require a
whole-file claim. A missing parser or unreadable index denies rather than
silently accepting the physical path. Neither gate grants a claim; operators and
agents must claim their scope explicitly.

## Source references

- Antigravity CLI 1.5.17 — the `hooks.json` `PreToolUse` contract (`toolCall`,
  camelCase fields, required `decision` values, and timeout in seconds) and
  configuration roots (`~/.gemini/config/hooks.json` and `.agents/hooks.json`)
  were read from the built-in hooks and JSON-configuration references
- [Codex hooks](https://developers.openai.com/codex/hooks)
- [Ollama CLI](https://docs.ollama.com/cli)
- [Gemini CLI](https://github.com/google-gemini/gemini-cli) — the `BeforeTool`
  contract above was read from the installed 0.47.0 bundle source
- Grok 0.2.101 — the `PreToolUse`, matcher-alias, input, deny, timeout, and
  fail-open contracts above were read from the installed user guide
- [Kimi Code hooks](https://moonshotai.github.io/kimi-code/en/customization/hooks)
- [OpenCode plugins](https://opencode.ai/docs/plugins/) — native
  `tool.execute.before` contract pinned to 1.18.32
- [Git-native claims](git-claims.md)

A Git claim timeout is an **unknown outcome** (exit `3`), not proof of denial. Use `--confirm-only` with the original identity and scope to verify an exact live lease without replaying a mutation. [Claim recovery](git-claims.md#claim-outcomes-and-recovery).
