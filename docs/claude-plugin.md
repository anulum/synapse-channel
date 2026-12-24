<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Claude Code plugin

The optional `synapse-channel` Claude Code plugin packages the existing
Synapse MCP bridge and the `PreToolUse` claim guard. The plugin is versioned
separately at **0.1.0**. It requires Synapse Channel **0.99.26 or newer** with
the `mcp` extra; the validation profile uses Claude Code **2.1.311**.
On any other host version the installer stops and names it; see
[Install on another host version](#install-on-another-host-version). The plugin
adds one MCP server and one `Edit|Write|Bash` hook. It does not grant permissions
or change Claude Code's model, account, or project settings.

On 2026-11-14, Claude Code 2.1.311 passed the same profile on Linux. It is the
vendor's stable release, published 2026-10-26. The checks were:

- the host's strict plugin validator;
- an isolated host profile;
- install, upgrade and removal;
- the refusal of an unverified host version;
- a local Synapse hub, on which a live claim allowed the covered write and an
  unclaimed write was denied.
2.1.284 is the rollback version. The 2.1.285 to 2.1.311 release notes change no
surface the plugin uses; the installer reads only the validator's exit code. Two
host behaviours stay unqualified: the cancellation and resumption of a turn, and
transcript handling. Both need an authenticated model turn, which needs the
owner's word; the plugin uses neither.

The earlier 2.1.284 review (2026-09-29), recorded by source change
[`3c9dded82f43d898445ab38b8edc708dcac276b3`](https://github.com/anulum/synapse-channel/commit/3c9dded82f43d898445ab38b8edc708dcac276b3),
used the installed Linux host, its strict
plugin validator, an isolated host profile and a local Synapse hub. The profile
loaded the MCP server and hook; a live claim allowed the covered write and an
unclaimed write was denied. No model turn or user profile change was required.
The 2.1.281 to 2.1.284 release notes change no surface this plugin uses. 2.1.280
was then the previous verified rollback version, and installer acceptance was
pinned to 2.1.284. This source identity and host version do not identify the original
host executable digest and complete run artifact. Keep the result attached to
that historical profile; a current installation needs its exact host and
plugin artifacts and a retained validation result.

## Inspect and preview

```bash
synapse adapters claude-plugin inspect
synapse adapters claude-plugin dry-run \
  --identity MY-PROJECT/claude --uri ws://127.0.0.1:8876
```

Use `--config-root DIR` or `CLAUDE_CONFIG_DIR` for an isolated profile.
`inspect` reads only the plugin target. `dry-run` validates the requested
configuration and reports the planned target without writing it. It accepts
`--operation install|upgrade|uninstall` to preview each action.

## Install and verify

```bash
synapse adapters claude-plugin install \
  --identity MY-PROJECT/claude --uri ws://127.0.0.1:8876
synapse adapters claude-plugin diagnose
claude plugin list --json
claude plugin details synapse-channel@skills-dir
```

For an authenticated hub, add `--token-file /owner-only/path/hub.token`.
The file must satisfy Synapse's owner-only secret-file check. Its contents are
read only by the MCP and hook processes; they are never written into the
plugin, command arguments or diagnostic output.

Use `--synapse-bin` to select an installed executable and `--claude-bin` to
select the host validator. Before staging an install or upgrade, the installer
checks the version and reads help for both `synapse mcp` and
`synapse adapters claude-claim-hook`. Each command must declare the options
the plugin will use, including `--token-file` on both when configured. Native
sessions also require `--native-client claude` on the bridge and
`--native-session` on the hook. If either check fails, the profile stays
unchanged. A dry run previews the files without probing these commands.

Installation writes only `skills/synapse-channel/` under the chosen Claude
profile. It refuses a foreign or modified target. The installer stages the
complete package and runs the actual host's strict plugin validator before
promoting it. The metadata marker records checksums of the plugin's four
managed files; it stores no credential. `diagnose` checks that marker and
reruns host validation. In a new Claude session, the plugin appears as
`synapse-channel@skills-dir`. The host may ask for MCP server approval.

The MCP server uses `synapse mcp --name` with the exact identity and exposes
the hub board and claims. The hook invokes the existing Synapse Claude claim
guard for `Edit`, `Write`, and `Bash`. Edit or Write without a covering current
claim is denied; unsupported shell effects fail closed under the existing
guard policy. This is a cooperative hook, not operating-system-enforced write
custody. [Git-native claims](git-claims.md) describes scope and release.

### Install on another host version

The host updates itself, so an installed copy is often newer than the tested
version. The installer refuses it until you name that exact version:

```bash
claude --version
synapse adapters claude-plugin install \
  --identity MY-PROJECT/claude --uri ws://127.0.0.1:8876 \
  --accept-host-version 2.1.357
```

The host's own strict plugin validator still has to accept the plugin, and the
result shows both `host_version` and `tested_host_version`. The option holds for
this one command and this one version. What the project tested on its own
version is not tested on yours: try one write without a claim first and check
that the claim guard refuses it.

## Run multiple Claude sessions

Install the plugin with a project and seat prefix to give each concurrent Claude
session its own Synapse address and claim owner.

```bash
synapse adapters claude-plugin install --native-session --identity my-repo/claude
```

The integration catalog accepts the same option on `synapse integrations install
claude-code`. The MCP child appends the full canonical UUID supplied by Claude
Code in `CLAUDE_CODE_SESSION_ID`. Address messages to the resulting name shown
in `synapse who`, such as `my-repo/claude-<uuid>`. Messages and existing inbox
cursors for the fixed prefix stay with that prefix. Resuming the same session
restores its address and cursor. The default inbox reads the local relay feed.
For durable hub reads select `SYN_INBOX_SOURCE=hub` or use `synapse_inbox_page`.

The generated `PreToolUse` hook derives the same owner from the event's raw
`session_id`. A disagreement with a present producer variable, an invalid UUID
or a missing claim denies the tool call. A new fixed-name installation remains
the default. An upgrade preserves the installed mode. Request `--native-session`
or `--no-native-session` on an upgrade to change it for future sessions. The
installer refuses an owned plugin whose MCP and hook recipes disagree.

For a relocated profile, `synapse doctor` and `synapse adapters mutation-status`
inspect user settings and the installed plugin under `CLAUDE_CONFIG_DIR`.
Project settings still come from the inspected project. An explicit
`mutation-status --home DIR` inspects `DIR/.claude` for the user profile.
The report describes the hook it found. Use a guarded tool call to verify
enforcement.

## Upgrade or remove

```bash
synapse adapters claude-plugin upgrade \
  --identity MY-PROJECT/claude --uri ws://127.0.0.1:8876
synapse adapters claude-plugin uninstall
```

Upgrade validates a newly staged plugin before replacing the owned package.
Uninstall removes only the intact, checksummed plugin directory. Both refuse
unexpected or edited files so user work remains available for manual review.
Synapse also refuses ownership markers and paired upgrade recipes nested
more than 512 JSON levels.
Neither command rewrites `settings.json`, other skills, plugins, or project
configuration. Restart Claude Code or use `/reload-plugins` to pick up a
changed MCP server or hook. A local install does not publish to a marketplace.

A Git claim timeout is an **unknown outcome** (exit `3`), not proof of denial. Use `--confirm-only` with the original identity and scope to verify an exact live lease without replaying a mutation. [Claim recovery](git-claims.md#claim-outcomes-and-recovery).
