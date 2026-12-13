<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Studio

The Synapse dashboard is growing from a read-only cockpit into an operator **Studio**:
a control plane that answers, in one glance, *what is happening, what is at risk, what
is safe to do next, and who should do it.* It is built the way the rest of Synapse is —
local-first and dependency-light — and rides on the read model the dashboard
already serves.

This page tracks what has shipped. The full direction lives in the internal design
plan. The surfaces below distinguish shipped observation and governed actions
from future configuration and orchestration.

Durable event-store feeds and the federation-store feed report storage or
encoding failures with HTTP 503 and
`dashboard feed unavailable; check server diagnostics`. Internal exception
details remain in dashboard server logs. Repairing the selected store lets the
next request recover on the same server. The live stream reports this fixed
detail for its durable events, receipts and operator-actions channels; it does
not replace missing evidence with an empty fleet. See the
[cockpit guide](cockpit.md) for feed configuration and recovery.

## Design system

The Studio speaks an **instrument-panel** language rather than a marketing dashboard:
a deep ink base, one indigo-violet brand hue, and red/amber/green reserved
*exclusively* for verdicts so risk reads at a glance. It is a small set of CSS custom
properties and components in `dashboard_assets/studio.css`, served by the dashboard at
`/studio.css` — no build step, no external request, and it renders correctly with the
hub offline.

- **Palette** — ink-navy surfaces, an indigo-violet accent for links, focus, and the
  live pulse, and the three verdict colours used nowhere else.
- **Type** — three roles: a display face for labels and numerals, a body face for
  prose, and a monospace face that carries the data (task ids, leases, paths, hashes).
  Space Grotesk, Inter, and JetBrains Mono now ship as pinned, same-origin variable
  WOFF2 assets behind those role variables. Latin and Latin Extended cover product
  copy and Central-European names in 217,608 bytes; other scripts retain the system
  fallbacks. The browser makes no font request to an external origin.
- **Components** — panels and cards (elevation by tint and a hairline, never shadows),
  status dots, the verdict pill, mono data rows, the navigation rail, and an indigo
  focus ring. Motion is restrained and stilled under `prefers-reduced-motion`.

## The reference page

Run the dashboard and open `/studio` to see the design system exercised on one page —
every verdict tone, every status-dot state, the panels, cards, data rows, and
numerals. It renders no live data, so it works even when the hub is down, and it is the
visual reference the live command centre is assembled from.

```bash
synapse dashboard --port 8765
# front door (cockpit):    http://127.0.0.1:8765/
# studio command:          http://127.0.0.1:8765/studio/command
# studio design reference: http://127.0.0.1:8765/studio
# classic hub HTML:        http://127.0.0.1:8765/classic
```

Dashboard page and feed reads require a bearer, including on loopback.
When no token or principal policy is supplied, the CLI writes a generated bearer
to an owner-only file and prints only that file's path.
Packaged Studio pages require an explicit Authorization header and have no
interactive unlock form. For ordinary browser use, serve the built React
cockpit, which the root `/` opens, and use its unlock screen; see
[opening the cockpit](cockpit.md#open-the-cockpit).
The static design reference needs no hub data, but its page still requires
dashboard authentication.

## Headline counters

Studio's header reads the snapshot's `headline` block and counts nothing itself:
"tasks ready/blocked" is `tasks_ready` / `tasks_blocked` (open tasks that cannot
start, marked blocked or waiting on a prerequisite), "claims active/stale" is
`claims_active` / `claims_stale`, and "risk signals all/red" is `risk_signals` /
`risk_signals_red`. The cockpit shows the same numbers under the same names; the
definitions are in the [cockpit guide's counter glossary](cockpit.md#counter-glossary).
The agents panel lists every seat with its state from the snapshot's seat
projection: listening, active but not listening, or silent, never "offline"
(see [seat states](cockpit.md#seat-states)), with the hub's mark, such as
"deaf ~5h", where the hub would warn a sender.

## The Studio snapshot — `/studio.json`

The command centre reads one JSON contract, served live at `/studio.json`: a single risk
**verdict** (the reserved red/amber/green signal), a row of headline counters, the
agents, claims, task columns, conflicts, risk behind them, and a compact security-posture
section. It is a pure projection of the same read model the dashboard already exposes —
`studio_snapshot.py` reshaping `/snapshot.json` — so Studio adds no new hub call, only a
curated command-centre view. Agent, task, conflict and risk counters come from
their projected lists; claim counters use the fleet model's reported totals.
The projection gives missing fields renderable defaults. Those defaults do not
prove that a degraded or partial source contains no agents, claims or risk;
check the snapshot's freshness and source evidence.

The observed-peer panel uses the dashboard's direct `--observed-peer` fetches,
not Fleet's offline mirror JSON. Reachability confirms a fetch, not completeness:
a reachable peer without a reported log high-water has unknown lag and an amber
row. `observed_fleet.peers_lag_unknown` counts these separately from lagging or
unreachable peers. Green requires known zero lag; red fetch failures retain
priority when mixed with unknown-lag peers. These observations remain advisory.

```bash
synapse dashboard --uri ws://127.0.0.1:8876 --port 8765
# then GET http://127.0.0.1:8765/studio.json
```

## The command centre — `/studio/command`

Main snapshots use the same session bearer as access polling. The server
supplies a separate request deadline: hub readiness plus hub response budget,
the observed-peer timeout when peers are configured, and four seconds of
reserve. Observed peers are collected concurrently. Collection itself has
one second of reserve; waiting for the shared collection identity is bounded
to one second, leaving two seconds for response delivery and browser handling.
A busy collector or expired collection returns HTTP 503 instead of queuing
indefinitely. These are operational deadlines, not hard real-time guarantees.
Only one polling loop starts. Failed refreshes mark the view `stale` and
retained data as not current; a client timeout does not prove the hub is down.
The next successful snapshot replaces the data and clears the banner.

Studio access-descriptor polling has a five-second request deadline. A newer
refresh cancels its predecessor; late replies cannot replace a newer role or
unavailable state. These displayed capabilities remain presentation hints,
not a replacement for server-side authorisation.

### Optional Fleet mirror

The separate Fleet mirror panel consumes an explicitly configured same-host
export, without importing Fleet or reading its journals. Core-only operation
and the direct `--observed-peer` panel remain unchanged.

Have Fleet write a version-one export using
`synapse-fleet observed --state-dir STATE --export-file EXPORT --source-id lab`
or its opt-in daemon export. Then start Core with both
`--fleet-observed-file EXPORT` and `--fleet-observed-access-file GRANTS`.
No service is installed or started automatically. The export and grant files
must be owner-only, regular, non-symlinked files with a single hardlink.

GRANTS is JSON such as `{"version":1,"observers":["compatibility"]}`.
`compatibility` is the principal for a single dashboard bearer; with a
multi-principal access file, list its explicit principal IDs instead.
A dashboard read capability alone does not grant mirror disclosure. Revocation
is checked before reading and again before returning data. Existing
dashboard-access version-one capability keys are unchanged.
The same list governs the cockpit's Fleet mirror scope: only an observer on it
is offered `scope=fleet` (see [the cockpit](cockpit.md#look-at-the-fleet-mirror)).

Authenticated `/fleet-observed-access.json` reports the separate grant;
`/fleet-observed.json` returns the complete export. Responses are no-store:
404 means disabled, 401/403 locked, 409 incompatible, and 503 unavailable or
invalid. The reader never returns a cached last-good export as current data.
The panel clears previously displayed metadata on an unsuccessful refresh.
Starting a new refresh cancels the previous request. Only the latest request
may update the panel, including after JSON decoding or a network error; a late
response cannot restore rows after a newer locked state. Each request has a
five-second deadline, and a later successful refresh can restore the view.
Studio uses its existing bearer mechanism; configuring this feed does not
introduce a separate login flow.

The envelope contains version 1, an explicit source label, export time,
`advisory: true` and the Fleet snapshot. Inputs are bounded to 4 MiB,
4096 peers and 10000 tasks; oversized or malformed envelopes are refused.

*Version-one erratum (2026-11-22):* Daemon-written version-one exports may also
carry an optional `writer_generation` object (`version: 1`, non-negative
64-bit integer `device` and `inode`, and a 32-character lower-case hexadecimal
`marker`) when it appears in both the outer envelope and the inner `snapshot`
with identical values. Every other extra key remains refused at both levels,
and version one is now closed — any subsequent mirror field requires a version
bump.
The panel pages through 50 rows at a time and exposes task evidence through
keyboard-operable disclosure controls. It retains source labels, peer status
times, unknown counts, partial drains and unresolved conflict evidence.
Changed exports preserve opened task details and keyboard focus by source and
task identity, including when a task moves to another page. Pagination keeps
focus on an enabled navigation control. If the focused task disappears, the
source changes, or access becomes unavailable, focus moves to the panel status.
Refreshes do not take focus from elsewhere in Studio.
An export time is not peer freshness. These rows never enter the local board,
claim controls, risk verdict or direct-peer reachability totals.

The live operator view, served at `/studio/command`, reads `/studio.json` and answers at a
glance what the fleet is doing and what is at risk. Its signature instrument is the
**Coordination Clock** — a radial gauge where every claim is a segment around the dial,
coloured by lease health (green fresh, amber ageing, red stale), with conflicts marked on
the rim and a slow radar sweep; the dial centre carries the verdict and the live claim
count. Around it sit the verdict pill, the headline counters, a board-column view, and
the agents, claims, tasks, and risk panels.

The verdict, the counters, the clock and the panels come first on the page; the
shared-plan board follows them, so the instruments stay in view however long the plan
is. A panel shows its first eight rows and a board column its first six cards. The
rest stay on the page inside a closed disclosure that states how many more there are,
and the Closed column is folded as a whole. Every count shown is the full count, not
the count of what is visible. A disclosure the reader opens stays open when the next
snapshot arrives. The disclosures are native elements that work from the keyboard;
the page still carries no button, input or form.

### Shared-plan columns

The board view joins the blackboard plan with live claim leases by task id. It preserves
the hub's exact values rather than inventing presentation-only lifecycle states:

- blackboard `open`, `in_progress`, `blocked`, `done`, and `cancelled`;
- claim `claimed`, `working`, `input_required`, `done`, and `failed`.

The visible columns are Open, Claimed, Working, Input required, Blocked, Closed, and a
fail-visible Other column for future additive values. Cards retain both raw statuses,
their source, readiness, unmet dependencies, owner, paths, and lease freshness. A bounded
blackboard snapshot carries its truncation and total counts so the UI can distinguish
a partial page from the whole plan. Its complete
ready-id set remains authoritative: dependencies whose task rows were omitted are shown
as unknown when necessary, never fabricated as proven blockers of a ready task. Studio
reads the bounded dashboard snapshot, which counts closed tasks without loading them:
each column reports its full `count` and how many cards were `omitted`, the Closed
column shows "N not loaded" instead of cards it did not receive, and
`total_declared_tasks` includes them.

A lease may outlive its task. When the task is closed and omitted, the Closed
count already includes it. Its lease stays in the claims panel without creating
another card. The bounded board lists only matching claim IDs in
`omitted_closed_claim_ids`. A project or group can retain a claim by owner while
excluding its task. In that case `unloaded_claim_ids` repeats the visible claim
ID without copying the outside task.

On a card, `declared: true` means a task row was joined. An **ad-hoc claim**
(`declared: false`) has no declaration on a complete board. If a cap, scope or
older snapshot prevents verification, Studio shows **declaration unavailable**
(`declared: null`). The projection counts these cards in `unresolved_claims`
separately from `ad_hoc_claims`. Both contribute to `total_cards`.

Studio checks the retained graph edge for each omitted prerequisite. Completed
and cancelled prerequisites stay satisfied even on a card waiting for other
work. A missing prerequisite still appears under **waiting on** when the graph
confirms it. If the row and its evidence are both unavailable, the card shows
**dependency state unknown** unless the hub has confirmed the task is ready.

The projection is read-only. It does not claim, assign, route, reserve, approve, release,
or update work, and the free Studio page renders no mutation controls. Evidence and
approval notes remain progress-ledger facts; they do not become a fictional "review"
status. `board-columns.js` creates DOM text nodes for task data, and the command shell,
feed polling, board renderer, and styles ship as separate focused package assets.

The page shell is hub-independent: it loads with no hub running, shows an offline state,
and fills in live as it polls. The persistent NavRail keeps the command view, reference
view, fleet, LiveFeed, and security posture one click away; the HeaderBar shows the live
hub id, version, verdict, and connection state from `/studio.json`. It honours
`prefers-reduced-motion` — the sweep stills and a claims table pairs the dial so the same
information is legible without animation. Vanilla HTML, the `studio.css` tokens, and
dependency-free ES — no build step, no external request.

### Browser roles and capabilities

Both Studio surfaces read the authenticated, server-authored
`/dashboard-access.json` descriptor. The dependency-free command centre remains
read-only and shows a neutral `role · principal` pill; malformed, unreachable,
or unauthenticated access fails visibly as `access unavailable`. It adds no
empty operator/admin controls.

The built React cockpit probes access before exposing its live shell. It uses
the descriptor's capability booleans—not the display role—to build the command
catalogue. Viewer DOM, search results, and keyboard selection contain no
message/task write entry. Operator and admin currently see exactly message,
task declare, and task update; admin has a distinct badge but no fabricated
admin action. A capability downgrade closes the palette/form, moves focus to
the command trigger, and announces that write controls were removed. The role
is never persisted as authority.

Conditional rendering grants nothing. The browser bearer is independently
resolved on every POST, then the dashboard applies the exact route capability,
JSON/media/size/rate gates, principal-specific relay identity, and the existing
hub ACL and durable audit. See [Dashboard browser principals](cli.md#dashboard-browser-principals)
for the private token-file policy and status-code contract.

The security-posture panel sits beside the Coordination Clock and summarises
five surface hints: sandbox capability, role metadata, a reported configuration
fingerprint, peer observation and visible receipt rows. Read each row's state
and detail: green can mean shipped capability, including an available sandbox
or local-only federation, rather than verified deployment. Missing role
metadata or receipt rows are amber. A capability advertisement does not prove
active sandbox grants; role metadata does not prove ACL enforcement; a config
fingerprint does not independently attest a safe bind; peer reachability does
not prove signature verification; visible receipts remain declared evidence.
The panel is read-only and grants no authority. The corresponding server-side
controls keep their separate configuration and verification requirements.

The **observed peers (advisory)** panel projects dashboard `--observed-peer` rows into
`/studio.json` under `observed_fleet`: per-peer reachability, lag, clock skew, and
observed claim-owner counts. Unreachable peers are red; lagging peers amber; no
configured peers is an honest amber "not configured" state. Peer data never grants
local claim authority. The separately granted Fleet export panel uses its own
endpoint and never enters these direct-peer counts or the local verdict.

The LiveFeed panel tails `/events.json?since=SEQ&limit=N`, the durable event-store feed
served when the dashboard starts with `--feeds-db`. It starts at `since=latest`, then
polls forward by `next_cursor`, so it shows new recorded events without walking a large
history. If `--feeds-db` is absent, the panel says the event feed is not configured rather
than implying a quiet log.

```bash
synapse dashboard --port 8765 --feeds-db ./hub.db
# open http://127.0.0.1:8765/studio/command
```

The dashboard CLI prints the front door first. With a cockpit build (the one the
package carries, or `--cockpit-dist`) the root `/` opens the cockpit and the
command centre stays at `/studio/command`; without one the root serves the
command centre. `/classic` keeps the pre-Studio hub HTML.

## What comes next

Beyond the command centre come the workflow, trace, policy, routing, and channel surfaces,
each reading the same kind of projection. The core read-only Studio stays free; an
organisation-level workbench (saved views, exports, multi-project, managed) is planned as a
separate layer.

Full hub/Fleet configuration, on-demand remote compute, vendor-client control
sequences and process lifecycle management require further qualified interfaces.
The cockpit's local setup assistant previews commands without running them. It
applies a setup plan only where the dashboard serves setup to an admin, once per
confirmed plan, through the command line's executor.
The separately granted host-session view observes Linux process metadata;
it does not control processes or qualify Windows/Linux fleet resource management.
