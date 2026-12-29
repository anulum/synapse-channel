<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Vendor compatibility watch

The read-only vendor watch compares official release evidence with the exact
versions accepted by Synapse integrations. It does not install a host, run a
model, change an account or widen support. The tracked
`integrations/vendor-watch/compatibility.json` names
the review owner, review date and individually verified surfaces. `null`
means no accepted host version has been proven. An installed CLI version is an
observation, not a compatibility verdict.

Run a current check locally:

```bash
python tools/vendor_watch.py --strict --report build/vendor-watch-report.json
```

The command probes installed host `--version` flags without a model turn and
fetches only the six allowlisted official HTTPS sources. It writes a dated JSON
report with source URL, publication date, latest stable version, installed and
verified versions, notes digest and changed-notes signal, status and review priority. Source failure is
`source_unavailable`, never `current`, and an HTTP failure records its status
code, such as `HTTPError 403`. `--strict` exits nonzero if a source is
unavailable, the named manual review is overdue, or the latest unverified notes
flag possible security or breaking changes. Release-note keyword
priority is an advisory triage hint, not proof of a security vulnerability.
The report stores no release body, credentials or provider text.

Codex release evidence comes from the official `openai/codex` repository's
stable-release API. Its `rust-vX.Y.Z` tag is validated separately from other
vendors' tags. The general documentation changelog can change layout or omit
CLI release entries; the watch uses structured release metadata instead.
The exact URL allowlist, redirect-host check, size bound and prerelease refusal
remain enforced.

The daily `.github/workflows/vendor-watch.yml` workflow publishes
the same report as a short-lived Actions artifact and job summary. It passes
the job's own read-only token as `GITHUB_TOKEN`. Unauthenticated GitHub API
calls share a per-address limit of 60 an hour, which a hosted runner's
address may already have spent. The watch sends the token only to
`api.github.com`, never to another source, and runs without it locally. The Core
maintenance seat reviews the report at least weekly and before each integration
release. A breaking, permission, hook or security change gets immediate
triage. The existing OpenCode compatibility workflow separately runs its
host-specific smoke; this watch does not duplicate that runtime gate.

After a new official release, run the affected host's official validator and
an isolated real integration journey. Update its accepted version only when
those checks pass, or mark the affected capability unsupported and open an owned
follow-up. Compare the release notes and schema; a newest tag alone is not a
feature guarantee. Update `reviewed_at` only after the review record is
complete, with source date, exact version, tested behaviour, decision and next
review. No automatic version bump, paid call, marketplace action or deployment
follows from detection.

The 2026-09-19 live check found newer official releases than the local hosts:
Claude Code 2.1.278 versus installed/tested 2.1.273; Codex CLI 0.155.1 versus
installed 0.154.0; Gemini CLI 0.60.0 versus installed 0.59.0; OpenCode 1.18.31
versus installed/tested 1.17.20. Pi had no local executable; its official
stable release was 0.85.1. The official MCP specification repository's latest
release tag was 2026-07-28; no remote MCP profile is marked verified. These
are dated observations, not claims that the newer releases are compatible.

The same-day isolated host review subsequently accepted Claude Code 2.1.278
and OpenCode 1.18.31 for the packaged integrations. Claude's official strict
plugin validator, isolated plugin load and live hub claim guard passed without
a model turn. OpenCode's official Linux x64 release asset was checked against
its published SHA-256; real JSONL, ACP session creation and prompt through a
local scripted provider, authenticated server and live hub claim guard journeys
passed. The matrix records
the new tested versions and retains the previous 2.1.273 and 1.17.20 versions
as rollback references. The workstation's installed hosts were not upgraded.
The same-day host review also reported Pi 0.85.1 with a local model,
native extension and real hub claim checks; its optional coding mode remains
subject to the documented cooperative hook boundary.
The OpenCode macOS, Windows and Linux arm64 release assets have official
digests in the compatibility manifest; their executable workflow tests are
separate platform gates when the local change is published.

On 2026-09-20, Pi 0.86.0 was reviewed immediately after its official release.
Its provider stream context, JSON value types and `user_bash` handler contract
changed; this adapter does not implement those APIs. The exact npm host passed
the TypeScript guard check and test, loaded the extension through its RPC
command catalog, and completed two local Ollama turns across an exact session
resume. The compatibility matrix now accepts 0.86.0 for these paths and keeps
0.85.1 as the verified rollback reference. A model-driven claim mutation on
0.86.0 and other operating systems remain separate verification work.

On 2026-11-14, Claude Code 2.1.311 passed the plugin's checks, with 2.1.284 as its
rollback version. 2.1.311 is the vendor's stable release, published 2026-10-26, and
was at least 14 days old when it was admitted. The checks were:

- the strict plugin validator;
- isolated plugin load;
- install, upgrade and removal;
- an unverified version refused;
- a local MCP hub claim with allowed and denied writes.
Its 2.1.285 to 2.1.311 notes touch no surface the plugin uses. Cancellation and
resumption of a turn, and transcript handling, stay unqualified: they need an
authenticated model turn, which needs the owner's word, and the plugin uses
neither.

On 2026-09-29, Claude Code 2.1.284 passed the same checks, with 2.1.280 as its
rollback version; its 2.1.281 to 2.1.284 notes touch no surface the plugin
uses.

On 2026-09-22, Claude Code 2.1.280 passed its official strict plugin validator,
isolated plugin load, local MCP hub claim journey and allowed/denied write hook
checks on Linux. The installed binary identified itself as 2.1.280; the matrix
accepts that version for the exercised plugin path and retains 2.1.278 as the
previous verified rollback version. The same review admitted Pi 0.87.1 after
an exact RPC host load, TypeScript extension check, local Ollama turn and
resume, and the focused live hub guard suite. Pi 0.86.0 remains its previous
verified rollback version.

OpenCode 1.18.32 passed the official Linux x64 archive digest and binary
version checks, the compatibility contract, and real JSONL, ACP, authenticated
server and claim journeys. All twelve archive digests in its manifest match the
immutable release metadata; the other operating systems still require their
own executable workflow runs. OpenCode 1.18.31 remains the previous verified
rollback version. On 2026-09-22, an isolated Codex CLI 0.156.0 Linux
app-server discovered the manual stdio Synapse tools, read live state from a
local hub, acquired and released a claim, and received a refusal when a second
Codex host identity claimed the same path. The global CLI and active profile
were unchanged. A local Ollama model turn timed out, so this acceptance covers
the Codex host tool API, not model-directed tool selection. Post-thread
`mcpServerStatus/list` returned a handshake error while direct tool calls
worked; pre-thread inventory listed the enabled tools. Gemini CLI has no
accepted packaged extension; its 0.60.0 release does not change that
classification. Remote MCP admission remains a separate exact-artifact/runtime
profile. These dated review descriptions require their original binary and run
artifacts for qualification; they do not transfer acceptance to current bytes
merely sharing a version label.

On 2026-12-05 the watch reviewed the official Claude Code 2.1.337, Codex
CLI 0.174.0, Gemini CLI 0.72.0, OpenCode 2.4.5 and Pi 1.8.0 notes. The
2026-07-28 MCP note digest also matched. Each vendor entry records the
host currently admitted and the checks needed before a newer admission.

The packaged Pi extension passed strict TypeScript checking and loaded
its source-bound health command over offline RPC on both Linux hosts,
0.87.1 and 1.8.0. The requested session identifier matched in both
RPC state responses. The launcher supplies an explicit session directory
and the guard uses a direct argument vector, which are relevant to the
1.8.0 changes. The admitted 0.87.1 profile includes live guard checks.
Before admitting 1.8.0, verify the live guard and session resume and
cancellation on that host.

## Review on 2026-12-12

[Pi 1.10.0](https://github.com/earendil-works/pi/releases/tag/v1.10.0)
changes how Code Mode discovers tools while an MCP server connects. The
Synapse extension registers its health command at startup and evaluates
individual tool calls. It does not use `reachesTools`. Before adopting the
new host, verify that nested calls reach the guard and that failed
connections, cancellation and resume preserve the expected claim decisions.

The review also covered Claude Code 2.1.346, Codex CLI 0.177.3, Gemini CLI
0.73.0 and OpenCode 2.5.1. The MCP 2026-07-28 release notes were unchanged.
The compatibility matrix records the checks needed for each migration.
All previously verified versions remain unchanged.

## Review on 2026-12-20

[Claude Code 2.1.353](https://github.com/anthropics/claude-code/releases/tag/v2.1.353)
changes two things that touch the Synapse plugin. An `mcp_tool` hook now blocks
the action it guards when its server's connection or session is lost, unless the
hook sets `"onFailure": "continue"`. `disableAllHooks` in user settings now wins
over a project's `.claude/settings.json`, so a user setting can turn off the
coordination hooks a project installs. Before adopting the host, run
`claude plugin validate --strict` on the exact version and check the hooks with
and without a user-level `disableAllHooks`.

[Codex CLI 0.179.0](https://github.com/openai/codex/releases/tag/rust-v0.179.0)
handles oversized and malformed MCP responses with rmcp 3.14.0 and reuses MCP
tool catalogs across turns. Before adopting it, verify the app-server stdio tool
inventory with an oversized hub reply.

The review also covered Gemini CLI 0.74.1, a single patch on 0.74.0, and
OpenCode 2.6.6, whose GUI plugin changes leave JSONL, ACP and server
authentication as they were. The MCP 2026-07-28 and Pi 1.10.0 release notes were
unchanged. The compatibility matrix records the checks needed for each migration.
All previously verified versions remain unchanged.

## Review on 2026-12-28

[Claude Code 2.1.354](https://github.com/anthropics/claude-code/releases/tag/v2.1.354)
takes back part of the hook change of 2.1.353. An `mcp_tool` hook whose server
restarts or loses its connection is tried again, so it may run twice. Only
`"onFailure": "block"` holds the guarded action when the retry fails or the hook
gives no answer. The claim hook that Synapse installs is a `command` hook, and it
sets that option already. Set it on every `mcp_tool` hook of your own that guards
a write. The later releases up to 2.1.358 name one change, to the check of `rm`
in Git Bash on Windows.

[Pi 1.11.0](https://github.com/earendil-works/pi/releases/tag/v1.11.0) uses a path
as it is written. When nothing has that name, `read`, `edit`, `ls`, `grep` and
`find` try other spellings of it. The claim guard decides on the spelling it is
given, so an edit could reach a file with another spelling than the one that was
checked. The admitted 0.87.1 edits only the path it is given. Before adopting
the new host, the guard has to refuse an edit whose path does not exist as written.
The notes of [1.12.0](https://github.com/earendil-works/pi/releases/tag/v1.12.0) name
no further change to it.

[Codex CLI 0.180.0](https://github.com/openai/codex/releases/tag/rust-v0.180.0)
gives eligible `workspace-write` sessions automatic approval review unless a
reviewer or a managed policy is set. Name the reviewer explicitly, and verify that
a refused claim stays refused.

[OpenCode 2.6.7](https://github.com/anomalyco/opencode/releases/tag/v2.6.7) sends a
permission request to the nearest listener and reports an exhausted quota to ACP
as `-32003`. Verify both during a claimed turn before adopting it.

The Gemini CLI 0.74.1 and MCP 2026-07-28 release notes were unchanged. The
compatibility matrix records the checks needed for each migration. All previously
verified versions remain unchanged.

## Review on 2026-12-29

[OpenCode 2.7.0](https://github.com/anomalyco/opencode/releases/tag/v2.7.0) lets a
Code Mode script call the routes of OpenCode's own API, for example to start a
session or to create a worktree. A new permission, `opencode_api`, decides about it;
the built-in `plan` agent denies it. The claim guard watches `edit`, `write`,
`apply_patch` and `bash`, so such a request passes it. Before adopting the host, deny
`opencode_api` in its settings or put a guard on it, and repeat the checks named for
2.6.7. No other host published new notes, and the verified versions stay as they are.
