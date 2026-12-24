<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Host integration catalog

`synapse integrations list` reports reviewed host versions and the operations
Synapse can perform. It does not install hosts or promote a newly discovered
version. `observed_version` is the selected executable on this machine;
`version_accepted` is true only for the exact version exercised by the
corresponding host contract. The vendor watch records newer releases
separately from this acceptance catalog. A newer patch stays unaccepted
until a host contract exercises that exact version. Inspect it with the
vendor watch, then qualify it by updating this catalog only after the
isolated host journey passes. Nothing marks an unexercised patch accepted.

| Host | Reviewed version | Lifecycle | Rollback evidence |
|---|---:|---|---|
| Claude Code | 2.1.311 | Native plugin: inspect, install, diagnose, uninstall | 2.1.284 |
| Codex CLI | 0.156.0 | Manual local stdio MCP: inspect, install, diagnose, uninstall | None validated |
| Pi | 0.87.1 | Bound participant: inspect, offline RPC diagnose | 0.86.0 |
| OpenCode | 1.18.32 | Native adapter: inspect, install, diagnose, uninstall | 1.18.31 |
| Gemini CLI | None | Inspect only; packaged extension unsupported | None |
| Antigravity CLI | None | Inspect only; package lifecycle unsupported | None |
| Claude Desktop | None | Inspect only; package unsupported | None |

Codex's accepted operation is a local stdio MCP server. It does not claim a
native edit guard, a model-driven tool call, remote MCP or a published plugin.
Pi's guard needs the exact task, claim epoch and session for each turn; installing
it globally would block unrelated sessions. Gemini CLI, Antigravity CLI (`agy`)
and Claude Desktop have no validated Synapse package lifecycle in this release.
`install`, `diagnose` or `uninstall` returns an explicit unsupported result for
those hosts (for Antigravity CLI, use the shell hook, pane bridge, headless
participant, `agy-claim-hook`, and `synapse adapters install agy` /
`agy-project` convention skills).

Use `--profile-root` to keep a host's settings isolated. The root means
`CLAUDE_CONFIG_DIR` for Claude Code, `CODEX_HOME` for Codex, the parent of
`opencode/` for OpenCode, and `PI_CODING_AGENT_DIR` for Pi. Without an override,
the host's corresponding environment variable or normal user directory is used.
No action edits a different host's profile. For OpenCode, the native adapter
[checks the selected root and managed directories](opencode.md#ownership-and-reversible-changes)
before editing either asset. A blank config blocks installation. Empty
plugins and explicit `null` values at `mcp` or `mcp.synapse` block both
installation and removal. Inspect the profile permissions if a private
plugin directory still produces an unsafe parent error.

```bash
synapse integrations list
synapse integrations inspect codex-cli --profile-root /tmp/isolated-codex
synapse integrations install codex-cli \
  --profile-root /tmp/isolated-codex --host-bin /path/to/codex-0.156.0 \
  --synapse-bin /path/to/synapse --identity PROJECT/seat \
  --uri ws://127.0.0.1:8876
synapse integrations diagnose codex-cli \
  --profile-root /tmp/isolated-codex --host-bin /path/to/codex-0.156.0
synapse integrations uninstall codex-cli \
  --profile-root /tmp/isolated-codex --host-bin /path/to/codex-0.156.0
```

Installation and diagnosis accept the version in the table alone. Hosts update
themselves, so an installed copy is often newer. `--accept-host-version VERSION`
admits one other exact version for this one command; the row then shows
`version_accepted` as true beside the unchanged `verified_version`. Nobody has
tested the package on that version, so check the result with `diagnose`, which
needs the same option.

Codex installation uses its own `mcp add` command and writes an owner-only
checksum marker for the resulting `mcp_servers.synapse` entry. A foreign or
changed entry is refused on uninstall; other MCP entries remain in place.
The selected Synapse executable must expose `mcp`. For an authenticated hub,
use an owner-only `--token-file`; token contents never enter the configuration.
The `--uri` value accepts a `ws://` or `wss://` hub endpoint without embedded
credentials, a query or a fragment; keep authentication in the token file.
The configured file path is visible to the host, so keep it outside the working
repository. Codex profile changes require a new session to load.

For Claude Code, the installer checks that the selected Synapse executable
supports the options needed by both the MCP bridge and the claim hook before
staging the plugin. The host then validates the staged files. OpenCode
uses its own MCP and plugin adapter. The catalog reads the complete adapter
response to determine the operation's state. It includes up to 2,000
characters of that response in `details`. Both adapters require a reviewed
host version for installation and diagnosis. For setup, claim boundaries
and rollback, see the [Claude plugin](claude-plugin.md) and
[OpenCode](opencode.md) guides.

## Inspection and diagnosis

Use `inspect` to read ownership without installing anything. Use `diagnose`
with a reviewed host to check whether the package is ready. For Claude Code
and OpenCode, read the exit code alongside the JSON `state` and `details`.

| Exit code | Meaning | Example |
|---|---|---|
| 0 | The inspection completed or the diagnosis passed. | Inspecting an empty profile reports `absent`. |
| 1 | The adapter completed the check and found a problem. | A missing Claude plugin reports `absent` on diagnosis. A single owned OpenCode component reports `partial` with both component statuses. |
| 2 | The catalog could not complete the check. | An invalid OpenCode configuration or an adapter launch failure reports `error`. A version mismatch on diagnosis reports `unverified_version`. |

A Claude plugin can be `owned` and still fail validation. Check `host_valid`
in the diagnostic details. If OpenCode reports `partial`, inspect the
`config` and `plugin` lines to identify the missing component. If it reports
`error`, resolve the inspection failure before changing the installation.

## Pi diagnosis

Pi diagnosis asks the exact offline RPC host for its registered extension
commands. It neither prompts the model nor starts a Synapse task:

```bash
synapse integrations diagnose pi \
  --host-bin integrations/pi/node_modules/.bin/pi \
  --profile-root /path/to/isolated-pi-agent \
  --pi-model ollama/LOCAL-MODEL \
  --pi-extension integrations/pi/index.ts
```

The profile needs a locally configured model so Pi can start, even though the
diagnostic sends no prompt. A loaded extension is only a configuration check;
the [Pi participant guide](pi.md) describes the real claim-bound turn. Host
profiles may contain private settings, so keep diagnostics and temporary
profiles owner-controlled. Host package publication, marketplace listings and
account setup are separate decisions.

The existing MCP Registry workflow and GitHub Action remain separate release
checklist items. Their hosted publication, listing visibility and exact release
artifact must be checked against the corresponding published registry and Action
records. This local catalog does not establish hosted publication or execution.
