<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — Claude Code continuity hooks
-->

# Claude Code continuity hooks

`synapse adapters claude-continuity-hook` runs an external continuity checker from Claude Code's lifecycle hooks
and turns its verdict into hook replies. A continuity checker reads a seat's task ledger, its session log and the
requests addressed to it, and reports what the seat's rules say is due. Exit 0 means nothing is due, 1 means
something is, and 2 means the checker itself failed; that is the `continuity-enforcement/1` contract.

## Why an adapter, not the checker itself

For a Claude Code command hook, **exit 2 blocks**: at `Stop` it keeps Claude working, and at `PreCompact` it
stops the compaction, which fails the request when the compaction was recovering from a context-limit error. A
checker that exits 2 because it is broken must not do either. The adapter therefore always exits 0 and carries
every decision as JSON. That includes a bad option or an internal error, which it reports as a visible warning.

| Event | What the adapter does | Can it block? |
|---|---|---|
| `UserPromptSubmit` | records the input in the seat's intake register. An approval-like input ("áno", "ok", "pokračuj", "go ahead" …) comes back as context: cite its intake id in a ledger row with a machine gate. Until the seat does, the `Stop` check blocks. | never (exit 2 here would reject the prompt) |
| `SessionStart` | adds the checker's briefing as context. After a compaction it also asks the checker whether that compaction left a record from the last 15 minutes: the pre-compaction entry or the segment line, whichever the host has written by then. | no |
| `Stop` | blocks with the checker's text when something is due (exit 1). A failed or timed-out checker becomes a warning. It never blocks twice in a row (`stop_hook_active`). | only on exit 1 |
| `PreCompact` | appends a dated entry to the session log before the compaction, with the trigger and the transcript's SHA-256. It prints the briefing as instructions for the summary. | never |
| `PostCompact` | records the SHA-256 of `compact_summary` as the transcript's next `compaction-segment:` line. It then reconciles the summary with the ledger: each open-work item the ledger lacks becomes an `OPEN` row, and the active rows the summary dropped are returned to context by the next `SessionStart`. | no (the host gives it no decision) |

The seat's session log is the newest `<vendor>-<id>_*.md` file in `--session-log-dir`, because each session starts
its own log. When there is none, the checker sees a missing log and reports it as due.

## Getting started

Print a settings fragment for all five events and merge it into your Claude settings yourself. The command never writes a Claude
configuration file.

```bash
synapse adapters claude-continuity-hook --print-config \
  --checker /path/to/continuity_enforcement.py \
  --seat MY-PROJECT/claude-1234 \
  --ledger /path/to/TASK_LEDGER.md \
  --session-log-dir /path/to/sessions/MY-PROJECT \
  --coordination-root /path/to/.coordination
```

- **Paths:** every path in the fragment is absolute. A checker ending in `.py` runs with Synapse's own Python
  interpreter.
- **Timeouts:** each hook gets 15 seconds from the host, and the checker gets `--checker-timeout` seconds (12 by
  default, always below 15). A checker that runs longer counts as failed, so it warns and never blocks.
- **The hub:** add `--hub-db` to let the checker count hub messages addressed to the seat. The store is opened
  read-only.

Only a fragment printed by `--print-config` is a supported configuration. A hand-written command with an option the
parser does not know exits 2 before the adapter runs, and Claude Code would read that as a block.
