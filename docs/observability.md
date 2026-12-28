# Observability: Prometheus, Grafana, and the honest boundary

SYNAPSE does not ship its own Grafana — it makes the hub a first-class
citizen of the observability stack you already run. One flag exposes the
metrics, one scrape job collects them, one committed dashboard renders
them, and one rules file pages you when the fleet misbehaves.

## What lives where

Two planes, deliberately separate:

- **`/metrics` on the hub** (this page) — the **live process deciding**:
  connection gauges and monotonic decision counters (claims granted and
  denied, releases, directed and broadcast chat, auth failures, rate-limit
  rejections, federation denials, waiter takeovers and quarantines, the
  dead-letter ledger). A scrape reads in-memory state and queries aggregate
  counts in the durable cross-hub forward outbox; it is not an I/O-free snapshot
  or a guarantee of bounded query latency. Counters reset
  with the process — Prometheus `rate()`/`increase()` expect exactly that.
  The `synapse_journal_corrupt_rows` gauge is the exception that describes
  startup recovery state: non-zero makes `/health` report `degraded` and the hub
  refuses mutations until an explicit archived offline repair.
- **The dashboard's store feeds and the cockpit** — **log analytics**:
  `/reliability.json`, `/events.json`, `/causality.json`, `/metrics.json`
  are derived from the durable event store, deterministic over a given
  log, and available with the hub down. They answer *what happened*;
  `/metrics` answers *what the process is doing right now*. Neither
  duplicates the other, and each document says which one it is.

## Five minutes to a working dashboard

1. **Expose the metrics.** Start the hub with `--metrics` and an owner-only
   metrics-token file (also required off loopback):

   ```bash
   synapse hub --metrics --metrics-token-file ~/.synapse-metrics-token
   ```

   To rotate the scraper's token without restarting the hub, give
   `--metrics-token-set FILE` instead: an owner-only token set in the
   `synapse token-set` format, kept separate from any connect-token set.

2. **Scrape.** Merge
   [`integrations/observability/prometheus-scrape.yml`](https://github.com/anulum/synapse-channel/blob/main/integrations/observability/prometheus-scrape.yml)
   into your `prometheus.yml` `scrape_configs:`. With a metrics token, use
   `credentials_file` — never inline the secret in the config. The probes
   pass the hub's Host guard, so scrape the hub by a name it trusts:
   `localhost` or the loopback address for a loopback bind. Any other target
   name (a container or service name) must be given to the hub with
   `--advertised-host`; otherwise the scrape gets `403`.

3. **Import the dashboard.** In Grafana: Dashboards → Import → upload
   [`grafana-dashboard-synapse-hub.json`](https://github.com/anulum/synapse-channel/blob/main/integrations/observability/grafana-dashboard-synapse-hub.json)
   and pick your Prometheus datasource. You get liveness stats, message
   and claim-decision rates, refusal counts, the dead-letter ledger, and
   takeover/quarantine activity.

4. **Alert.** Load
   [`prometheus-alerts.yml`](https://github.com/anulum/synapse-channel/blob/main/integrations/observability/prometheus-alerts.yml)
   via `rule_files:`. The rules cover hub down, net growth of the dead-letter
   gauge, a name left blackholed, claims denied faster than granted, auth
   failures, takeover quarantine, federation denials, journal rows that failed
   replay, a forward that stays unanswered for an hour, operation evidence that
   stays unprojected, and — from the log-derived textfiles below — reliability
   findings and causal-health anomalies. The thresholds are
   starting points sized for a
   single-workstation fleet — tune them to your chatter before paging
   anyone at 03:00.

## Reading the decision counters

The counters count **decisions, not intents**: a denied claim the client
retries and wins counts once as denied and once as granted, because both
happened. The signals that matter operationally:

- `synapse_claims_denied_total` outpacing `synapse_claims_granted_total`
  is contention — `synapse causality contention` names the fight.
- `synapse_journal_corrupt_rows` must be zero on a writable hub. A positive
  value means replay quarantined malformed durable rows: queries remain live,
  mutations fail closed, and the operator must follow the archived
  `synapse compact --drop-corrupt` recovery runbook in the CLI reference.
- `synapse_claims_released_abandoned_total` counts claims the hub released
  because their holder stayed offline for the whole lease window
  (`--lease-offline-ttl`). A rising value means seats crash or disconnect while
  holding work; `synapse state` marks such claims `holder-offline=<s>` before
  the window ends. The hub also sweeps those claims on its own, at most 32 per
  tick and longest offline first. A claim request still releases every abandoned
  claim in that request, with no cap.
- `synapse_dark_seats` is the number of identities in an open dark-seat episode:
  they own live work and have had no live waiter for the grace period. A live
  parent reaction does not clear it. `synapse_dark_seat_alerts_total` counts
  episodes alerted since the process started, once each. The same episode is
  journalled once and is not broadcast again on replay.
- `synapse_message_forward_pending` counts chats this hub forwarded to peer
  hubs that the peer has not answered yet, across all peers.
  `synapse_message_forward_oldest_pending_seconds` is the age of the oldest
  of them, or 0 when none wait. A pending forward is retried until the peer
  answers or its TTL expires, so a value that keeps rising means a peer is
  unreachable. `SynapseForwardBacklog` pages when that age stays above one
  hour, not when the count stays above zero: a busy link whose forwards stay
  younger than an hour does not page. The `message_forward` field of `/health` gives the same backlog
  for each peer hub (`pending` and `oldest_pending_seconds`), so the operator
  can see which peer it is. Both read the durable outbox and never a message
  body.
- `synapse_spend_unrecorded_unknown_pool_total`,
  `synapse_spend_unrecorded_caller_not_granted_total`,
  `synapse_spend_unrecorded_foreign_reservation_total` and
  `synapse_spend_unrecorded_not_owner_total` exist only on a hub that holds a
  spend ledger (`--spend-ledger`).
  - They count the well-formed spend requests the ledger refused without
    writing anything: a request for an unknown pool, one from a caller the pool
    does not grant, a settlement of a reservation the caller does not hold, and
    a reservation or settlement sent to a hub that does not own the pool. A
    malformed request is refused before any pool is read and is not counted. A
    rising value of the first three means a peer is probing pools it may not
    use; on a standby, `not_owner` counts peers that called it before it took
    over.
  - The counts belong to this hub process. They reset when it restarts and never
    reach the ledger file, so `synapse spend status` and `synapse spend audit`,
    which open the ledger themselves, do not show them.
  - The `spend_unrecorded_refusals` field of `/health` gives the same four
    totals.
  - The hub logs at most one warning per reason per minute, with the number of
    refusals since that reason's previous line and the latest caller.
- `synapse_dead_letters` is a gauge. `SynapseDeadLettersGrowing` pages only
  when the gauge is higher at the end of 15 minutes than at the start, so a
  ledger that drains and refills does not page. A real increase means someone
  writes to a name nobody holds — `synapse doctor` names the unread addressee,
  `syn inbox --as` drains it, and the gauge falls when the addressee connects.
  Its companion
  `synapse_dead_letter_targets` counts the distinct names currently
  blackholed; the ledger ages quiet names out, so a value that stays above
  zero (the `SynapsePersistentDeadLetters` alert watches it over an hour) is
  a persistent gap, not a passing miss. `synapse dead-letters` lists them.
  A hub given a `dead_letter_escalation_threshold` turns that passive gauge
  into an active signal: it broadcasts a notice and journals a
  `dead_letter_escalation` audit event each time a target's undelivered count
  crosses the threshold. When the blackholed target's namespace is owned by a
  peer hub — resolved through the same relay routes an operator relay uses —
  the escalation also forwards a pointer to that peer (the target and its
  count, never a message body) over the federation transport and records a
  `dead_letter_forwarding` audit event, so the hub that can actually reach the
  missing reader learns of the gap. The forward leaves a matching audit on both
  hubs, distinguished by a `direction` field — `out` on the origin that sent it,
  `in` on the owning hub that received it (naming the verified sending peer) —
  and the owning hub broadcasts the incoming pointer to its own operators. Read
  both with `synapse ingest ~/synapse/hub.db --kind dead_letter_escalation
  --kind dead_letter_forwarding`.
- **Mailbox pending is not the dead-letter ledger.** Dead letters record the
  send-time fact that no socket matched; the mailbox projection counts durable
  directed chats after an identity's receiver-acknowledged watermark, even across
  hub restart. `synapse who`, `synapse status`, and `synapse doctor` render
  `N undelivered messages pending for <identity>` from the additive WHO snapshot;
  to keep old test/diagnostic identities from flooding an operator terminal, a
  full `who` view sorts positive counts largest-first and shows the top 20 plus
  total identities/messages. `synapse who --all-mailbox-pending` (or `--all`)
  expands the complete retained projection; `--project` filters before the bound.
  A mailbox-enabled `synapse arm` replay advances the watermark, while
  `syn inbox --as <identity>` remains the human-readable body inspection path.
  A hub without a durable event store reports the projection unavailable instead
  of zero. The watermark proves only that a mailbox client accepted the
  frame—never that a model read or acted on it.
  The hub projection itself retains at most 512 recently touched identities.
  Eviction removes only a cached count, not journal evidence or message bodies;
  durable journal compaction remains an explicit operator retention decision.
- Any movement on `synapse_auth_failures_total` or
  `synapse_federation_denied_total` on a locked-down hub deserves a look:
  expected during key rotation, suspicious otherwise. The hub's log names the
  sender that a federation or access rule refused. A frame without valid
  authentication is not journalled; the client that sent it gets the reason as an
  `error` frame.
- `synapse_takeover_quarantines_total` moving means two waiters fought
  over one identity until the hub pinned it — `syn reap --stale` cleans
  the corpse that caused it.

## Log-derived signals (the analytics plane, in Prometheus)

The store-derived analytics — reliability findings and causal-health
anomalies — reach the same Prometheus and alerting plane through the
`node_exporter` **textfile collector**, so they show up next to the live
counters without the hub needing to be up:

```bash
# a timer writes these into node_exporter's --collector.textfile.directory
synapse reliability ~/synapse/hub.db --textfile /var/lib/node_exporter/synapse_reliability.prom
synapse causality health ~/synapse/hub.db --textfile /var/lib/node_exporter/synapse_health.prom
```

The reliability file carries `synapse_reliability_findings{kind=...}` (all
four evidence kinds, zero included so an alert can fire the first time a
kind goes positive) and `synapse_reliability_owner_findings{owner,kind}`.
The health file carries `synapse_causal_health_anomalies{shape=...}`
(orphaned/dangling/stale), its total, and tasks scanned. Every value is
deterministic over a given log — the same log renders the same file — and
every file is valid exposition (the suite parses each back with the
Prometheus client parser, so node_exporter never silently rejects one).
These are **evidence gauges, not grades**: alert on a positive count, then
read the finding with `synapse reliability` or `synapse causality health`
to see what it is.

## Traces

Coordination causality exports to OpenTelemetry independently of this
page: `synapse causality otel --out spans.json` writes span records with
deterministic ids, `--endpoint` pushes OTLP/HTTP to a collector,
`--watch` keeps the projection live, and `--correlate` places recorded model
usage (`gen_ai.*` attributes), claim denials and operation records into the
task traces. See the CLI reference — that surface
reads the retained durable log, so it belongs to the analytics plane and works
with the hub down. Stable trace/span ids support correlation; they do not enforce
collector deduplication, eventual storage or provider processing. Backend retention
and duplicate handling must be qualified for the selected observability system.

### Correlation contract v1

A correlated projection follows `synapse.correlation.v1`. One task trace
holds the task's coordination spans and five families of point span: a model
call (`model usage <model>`), a policy decision (`claim denied <task>`), an
operation (`operation <operation_id>`), its outcome (`operation outcome
<state>`) and its verification (`operation verified <effect> <result>`).
An operation span runs from its declaration to the latest of its outcome and
verification rows, and those rows are its children; when the declaration is
not in the log, they hang from the task root. Every span has status `UNSET`,
and the contract states no recovery verdict.

The exported resource carries `synapse.correlation.contract` and the schema
`https://opentelemetry.io/schemas/1.41.1`. The three `gen_ai.*` names are the
OpenTelemetry GenAI attributes as semantic conventions 1.41.1 define them:
from 1.42.0 those conventions moved to their own repository, which has not
released yet, so 1.41.1 is the newest release that defines them. The JSON
document gains `correlation_contract`, `schema_url`, `uncorrelated_events`,
`filtered_out_events` and `unreadable_events`.

The task's cost is the sum of `synapse.usage.cost_usd` over its model-call
spans. No total or estimate is emitted, and a call without a recorded cost
has no cost key, which is not zero. Prompts, completions, messages, tool
arguments and results, operation targets, outcome and verification
observations, and verification evidence digests are never read or emitted.
The hub journal keeps them, and an incident reader reads them there.

Each family carries exactly these attributes. Empty text is omitted; an
integer `0` is kept. Any change to this table is a new contract version.

| Family | Key | Type | Required |
|---|---|---|---|
| every | `service.name` | string | yes |
| every | `synapse.kind` | string | yes |
| every | `synapse.seq` | string | yes |
| every | `synapse.task_id` | string | yes |
| `model_call` | `gen_ai.request.model` | string | yes |
| `model_call` | `gen_ai.usage.input_tokens` | int | yes |
| `model_call` | `gen_ai.usage.output_tokens` | int | yes |
| `model_call` | `synapse.usage.calls` | int | yes |
| `model_call` | `synapse.usage.cost_usd` | double | no |
| `model_call` | `synapse.agent` | string | no |
| `policy_decision` | `synapse.policy.decision` | string | yes |
| `policy_decision` | `synapse.policy.reason` | string | no |
| `policy_decision` | `synapse.claimant` | string | no |
| `operation` | `synapse.operation.id` | string | yes |
| `operation` | `synapse.operation.effect` | string | yes |
| `operation` | `synapse.operation.snapshot_epoch` | int | yes |
| `operation` | `synapse.operation.budget_remaining` | int | no |
| `operation` | `synapse.operation.sender` | string | yes |
| `outcome` | `synapse.operation.id` | string | yes |
| `outcome` | `synapse.outcome.state` | string | yes |
| `outcome` | `synapse.outcome.boundary` | string | yes |
| `outcome` | `synapse.outcome.external_effect` | string | yes |
| `outcome` | `synapse.operation.sender` | string | yes |
| `verification` | `synapse.operation.id` | string | yes |
| `verification` | `synapse.verification.verifier` | string | yes |
| `verification` | `synapse.verification.communication` | string | yes |
| `verification` | `synapse.verification.effect` | string | yes |
| `verification` | `synapse.verification.result` | string | yes |
| `verification` | `synapse.operation.sender` | string | yes |

A usage note that cannot be parsed, and an operation row missing a field the
hub always writes, are counted as unreadable. Records of tasks the log does
not record, and records of tasks `--filter` excluded, are counted apart.
Nothing is dropped silently.

## One fleet scorecard

`synapse fleet-scorecard ~/synapse/hub.db --out fleet-scorecard.json`
composes those durable analytics with opt-in accounting, advisory live-claim
contention, evidence-only reliability findings, and optional benchmark history
(`--trend bench-trend.db`). The portable JSON retains the complete source
reports and is written atomically with owner-only permissions.

With `pip install 'synapse-channel[otel]'`, point the same command at an
OTLP/HTTP collector base:

```bash
synapse fleet-scorecard ~/synapse/hub.db \
  --service-name workstation-hub \
  --endpoint http://127.0.0.1:4318
```

The command appends `/v1/traces` and `/v1/metrics`, sends the existing
deterministic task traces, and publishes scorecard gauges for opt-in calls,
tokens and cost, conflict pairs, reliability finding counts, trace volume, and
the latest comparable benchmark values. It does not collect usage itself, rank
agents, pre-empt claims, or backfill historic metric timestamps. The two OTLP
posts are fail-visible but not transactional: a failure exits nonzero even if
the collector accepted the other signal.
