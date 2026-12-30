<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Local account and quota ledger

`synapse entitlements` stores account and quota evidence in a separate owner-only
SQLite ledger at `$XDG_STATE_HOME/synapse-channel/entitlements/ledger.sqlite3`
(normally `~/.local/state/synapse-channel/entitlements/ledger.sqlite3`). It does not write account names or
balances to the shared hub event log. The one exception is a pool the owner
explicitly advertises (see below), and only in redacted form. The `show` and `history` commands are
local owner operations. A registered MCP read tool exposes only the count of
accounts and pools; it withholds identities, labels, products, balances, sources
and credential references. Neither view grants spending or routing authority.

## Record evidence

Write one JSON event to an owner-only file (mode `0600` on POSIX), then run:

```sh
synapse entitlements record --file account.json
synapse entitlements show
synapse entitlements history
```

The input must contain `event_id`, `kind`, `recorded_at`, `source` and
`confidence`. `recorded_at` and all other times require an explicit UTC offset;
quota windows use half-open `[starts_at, ends_at)` boundaries. Confidence is
`official`, `operator` or `inferred`; it is provenance, not a guarantee that a
vendor's current balance is known. Each JSON object must have unique field names.
The ledger stores `event_id` and `recorded_at` both as columns and in the
event text. The writer derives both columns from the serialized JSON, so a
Python string enum contributes its value even if its display name differs.
The two copies must match exactly, including the original UTC
offset. Reads, allowance lookups and appends check every row before returning
results, even on a replay. A mismatch stops the operation and leaves the
ledger unchanged. The CLI reports the error on standard error and exits
with code 2. A consistent edit to both copies is outside the scope of this check.

The JSON field set is strict. Every quantity
is a finite, non-negative **decimal string** in the pool's declared unit.
Currency, token, percentage and call units remain separate pools and are never
added into a combined balance. Product surfaces (Chat, coding CLI and API) are
separate unless an operator has evidence that they genuinely draw from the same
pool. Never place a password or token in an event. The optional `credential_ref`
is a reference to existing secret handling and must start with `ref:`.

An account event creates an opaque account id, a private label and status
(`active`, `suspended` or `expired`). A pool belongs to one account and declares
one unit. A surface belongs to the pool and account. A window declares one
grant, unit, price revision and bounded time interval. Usage and balance
observations refer to both a window id and the exact window event revision.
Their `source_event_id` must be unique within that pool window. The same
underlying transaction seen through two product surfaces is recorded **once**
at the pool window. Replaying the same event id with identical content does
nothing; reusing it for different content is refused.

For example, an operator can enter an account event:

```json
{
  "event_id": "account-entry-1",
  "kind": "account",
  "recorded_at": "2026-09-19T10:00:00+02:00",
  "source": "operator:billing-owner",
  "confidence": "operator",
  "account_id": "account-opaque-1",
  "label": "My private coding account",
  "status": "active"
}
```

Then create its pool, surfaces and window before adding observations:

| `kind` | Required fields beyond the common fields | Optional fields |
| --- | --- | --- |
| `account` | `account_id`, `label`, `status` | `credential_ref`, `expires_at`, `allowance` |
| `pool` | `pool_id`, `account_id`, `unit` | — |
| `surface` | `surface_id`, `account_id`, `pool_id`, `product`, `channel` | — |
| `window` | `window_id`, `pool_id`, `starts_at`, `ends_at`, `grant`, `unit`, `price_revision` | `renewal_at` |
| `usage` | `window_id`, `window_event_id`, `source_event_id`, `amount`, `observed_at` | — |
| `balance` | `window_id`, `window_event_id`, `source_event_id`, `remaining`, `observed_at` | — |

`balance.remaining` may be `null` to express a missing provider balance. The
common optional field is `supersedes` for an explicit correction. Invalid
references, overlapping windows and mismatched units are refused. CLI
`--store PATH` can select another private ledger, whose parent directory must
be owner-only.

## Import local Ollama token telemetry

Ollama's [generate](https://docs.ollama.com/api/generate) and
[chat](https://docs.ollama.com/api/chat) APIs expose `prompt_eval_count` and
`eval_count` in the final response. Capture one response with `stream: false`
in an owner-only JSON file, after creating a `tokens` pool and a window that
covers its `created_at` time. Then run:

```sh
synapse entitlements observe-ollama --file ollama-response.json \
  --window-id my-window --window-event-id my-window-revision
```

The command imports the sum of input and output token counts as one usage
observation. It stores a hash of the exact response as its source identity, so
reimporting the file is idempotent. It does **not** store the response text,
prompt, messages, reasoning or tool calls. Keep the captured input file private
and remove it under your own retention policy. A partial stream, missing count,
negative count, invalid timestamp or wrong window is refused. These are local
model usage counts, not a vendor quota or price; the operator must supply any
grant and must verify that the source belongs to the chosen pool.

## Import subscription allowance observations

Create or correct the local account with an `allowance` object. The account
ID is the ledger binding and `allowance.label` must exactly match the
collector's `--account` label. Use the vendor identifier emitted by
`synapse models budget`.

```json
{
  "vendor": "anthropic",
  "label": "coding-primary",
  "billing_cycle": "monthly",
  "weekly_anchor_utc": {"weekday": 1, "hour": 12, "minute": 0},
  "bucket_models": {"seven_day": ["model-with-a-specific-limit"]}
}
```

The vendor and label are required. An owner may also record `plan`, `price`
(with a decimal-string `amount` and ISO `currency`), `billing_cycle` and
`reserve_accounts` (local account IDs). The weekly anchor uses Monday as
weekday 0, UTC hours and UTC minutes. A model mapping names the exact
models affected by a bucket. A bucket with no mapping applies to the
account as a whole. The observed seat and host identify where a reading came
from. They do not identify which seat or model consumed a shared allowance.

```sh
umask 077
synapse models budget claude-statusline --account coding-primary --seat PROJECT/worker \
  --input claude-status.json --observed-at 2026-12-04T04:00:00Z --cli-version 2.1.336 > allowance.json
synapse entitlements import-allowance --account-id account-opaque-1 --file allowance.json
synapse entitlements show-allowances
synapse entitlements export-allowances --register ALLOWANCES_AND_SUBSCRIPTIONS_REGISTER_v0.2.md
```

Import reads the owner-only capture,
matches its vendor and label, and adds the observation and any detected resets
in one transaction. An exact replay is idempotent. A future observation or
conflicting replay is refused. Unknown, dormant and late observations stay
in history without increasing headroom.

The lowest allowance headroom persists until an effective journalled reset.
A newer active observation can show a drop in usage or a new window after
the previous reset. A material clock shift can also indicate a reset for a
weekly bucket with an explicit schedule. The clock checks allow 120 seconds
of skew around the last reset time and the scheduled time. The report lists
effective resets under `resets`. If a historical row fails the current
checks, the original reason remains available under `recorded_resets` for
audit. Imported percentages
act only as constraints on routing. They carry no spending authority. The
export creates a new owner-only file beside the chosen register, with the
account's observed hosts, seats, bucket/model mappings and reset history.

For first-request renewal accounts, an owner may opt in to a clock start
with `"clock_start": {"host": "lab-host", "seat": "LAB/owner", "bucket": "codex:primary"}`
inside the account's allowance binding. The default is off. This records the
seat allowed for the operation and grants no execution permission. See
[the operations catalogue](operations.md#starting-a-first-use-allowance-window)
for the grant, reservation and journal requirements.

The same binding can carry an optional `"seat_ref": "slot-alpha"` for
[model apply](cli.md#apply-a-model-choice-to-one-seat). Older clock bindings
remain valid without a model-apply reference.

## Several accounts with one vendor, across machines

An owner can hold several accounts with one vendor. The same Synapse user
can also be signed in to different vendor accounts on different machines,
or in different configuration directories on one machine. A label typed on
each machine cannot prove which account a reading belongs to. Bind each
account to the sign-in fingerprints it accepts instead:

1. Run `synapse entitlements fingerprint-key init` once. Copy the key file
   (`~/.config/synapse/allowance-fingerprint.key`, mode `0600`) to every
   collecting machine. `fingerprint-key digest` must print the same digest
   everywhere.
2. Collect a reading on a machine signed in to the account. Its
   `account_fingerprint` is an HMAC-SHA256 under the owner key. The vendor's
   account identifier never leaves the collector's memory. The fingerprint
   is the same on every machine that holds the key.
3. Add that value to the account's binding:

```json
{
  "vendor": "anthropic",
  "label": "coding-primary",
  "fingerprints": ["hmac-sha256:3f…"],
  "require_fingerprint": true
}
```

A binding accepts at most eight fingerprints, for example after a
workspace rename. When a reading carries a listed fingerprint, it belongs
to the account whatever label the collector used. A reading with another
fingerprint is refused (`allowance_account_mismatch`), even when its label
matches. Without a fingerprint on either side, the vendor and label still
decide. `require_fingerprint` refuses unfingerprinted readings, including
version 1 snapshots, and stops counting them.

`synapse entitlements import-allowance --auto --file reading.json` picks
the one bound account that accepts the reading's fingerprint. It refuses a
reading without a fingerprint, a fingerprint no account accepts, and a
fingerprint accepted by more than one account. The result names the
chosen `account_id`. Reports show how many fingerprints a binding accepts
(`accepted_fingerprints`), never the fingerprints themselves.

For an account with fingerprints, `show-allowances` also lists `sign_ins`.
Each entry gives a host and seat with the time of its latest reading that
carried an accepted fingerprint. Each history entry says whether the reading
`counted` for the account under the current binding; first-use clock
starts read only counted readings. [Applying a model to a seat](cli.md#apply-a-model-choice-to-one-seat)
for such an account needs a verified reading from that exact host and seat
within the previous ten minutes. A newer verified sign-in of the same seat
on another account refuses the change with `account_mismatch`.

## Notify owners of resets and approaching lapses

`synapse entitlements notify-allowances` reads the effective allowance
history. Reset notices describe the latest effective early reset of an active
bucket. The reset notice uses the expiry and headroom recorded for that
reset. Expired and exhausted buckets are skipped. Lapse warnings use current
headroom for windows that end within the configured warning period. A routine
rollover starts a new lapse-alert period. Each notice includes its evidence
time and the ordered work plan for its account.

Create a private JSON configuration (mode `0600` on POSIX):

```json
{
  "sender": "EXAMPLE/allowance-tool",
  "recipients": ["EXAMPLE/lead", "EXAMPLE/manager"],
  "accounts": {
    "account-opaque-1": [
      {"task_id": "EXAMPLE:REVIEW-14", "work": "review"},
      {"task_id": "EXAMPLE:RESEARCH-20", "work": "research"}
    ]
  },
  "reset_lookback_minutes": 60,
  "lapse_lead_minutes": 60
}
```

Use exact seat names and local entitlement account IDs. Plan entries
reference approved queue items using `implementation`, `review`, or
`research`. Both time settings default to 60 minutes.

```sh
synapse entitlements notify-allowances --file allowance-alerts.json
synapse entitlements notify-allowances --file allowance-alerts.json --send
```

The first command previews eligible alerts. Use the second in a periodic
allowance check or after a collector imports a reading. Set a check
interval shorter than the lapse lead time. Delivery requires a hub that
advertises private directed chat, enabled by `--private-directed-messages`.
For a token-secured hub, supply `--token`, an owner-only `--token-file`, or
the `SYNAPSE_TOKEN` environment variable.
The receipt file is separate from the allowance ledger, under the
user-local state directory or at `--receipts PATH`.

If the command cannot open the receipt database, `--send` exits with code 2
before sending any notices. Preview still shows eligible notices, including
ones already queued. Restore access to the original receipt database before
retrying. A fresh database has no record of earlier attempts. With the
original database, adding a recipient sends the same eligible notices only
to the new recipient if the others already have receipts.

The command claims one attempt per reset or lapse window per recipient.
`delivered` records Synapse transport acceptance. `queued` records a
durable backlog for the exact recipient. An `attempting` or `unconfirmed`
record retains the stable message ID for receipt reconciliation. A later
run can dispatch other eligible alerts without replaying that attempt.
Exit 0 covers preview, completed deliveries and durable queues. Exit 2
reports an input, connection or store error. Exit 3 reports partial or
uncertain delivery.

## Correct facts without erasing history

To correct a fact, submit another event with a new `event_id`, later
`recorded_at`, the same logical target and `supersedes` set to the prior event
id. `history` retains both records and their distinct sources. A corrected
window carries a new event revision; old balance samples remain in history but
do not contribute to a forecast for the new price or reset revision. New quota
periods use a new, non-overlapping window id.

## Interpret the report

`show` reports per-pool windows and surfaces. A `remaining` value derived only
from recorded usage is labelled `incomplete_usage_estimate`; it is not a vendor
balance. A missing latest balance is `unknown`. Suspended or expired accounts
have `account_usable=false`. Forecasts require at least three current-revision
balance observations covering an hour. The report includes sample count,
observation age, confidence and a reason when data are insufficient, stale,
quiet, replenished or changed. A burst can lower confidence. The forecast is
advisory and never acts as a reservation or hard spend limit.

The ledger is local to one owner. Cross-hub reservations, authoritative
distributed limits and federated projections require Fleet's separate
admission and review gates. Operator-entered vendor figures must be refreshed
from current official evidence; Synapse does not infer plan allowances or
prices from product names.

## Compute credits and approved work

A pool may declare `resource_kind` as `gpu_time` (`gpu_seconds`),
`quantum_shots` (`shots`), `quantum_credits` (`quantum_credits`), `ci_minutes`
(`ci_minutes`) or `cloud_grant` (`USD`, `CHF` or `EUR`). A classified pool must
also declare non-empty `capabilities`, `data_classes` and `eligible_projects`
lists. They are exact identifiers, so `restricted` data or another project
cannot borrow a general pool by name similarity. An optional `idle_cost`
object has `amount_per_hour` as a decimal string and `currency` as USD, CHF or
EUR. It is an operator-supplied rate, shown separately from quota remaining;
Synapse does not invent a charge or add currencies. The account's existing
`active`/`suspended`/`expired` status still governs pool usability.

Use a new non-overlapping window for each recurring grant/reset. Its `ends_at`
is the grant expiry. `show` reports `expires_in_seconds` and an
`upcoming_expiry` flag for current windows ending within seven days; expired
windows have no usable remaining balance. Usage and manual balance corrections
retain their source events and exact window revision. A suggestion requires a
known, recent balance and subtracts later recorded usage; a usage-only
estimate never authorises a suggestion. Unit types are never converted or
summed together.

To request advisory matching, put at most 128 candidate work specifications in
an owner-only JSON file of the form `{"tasks": [...]}`. Each task needs the
exact `task_id`, `project`, `resource_kind`, `capability`, `data_class`, `unit`,
positive `required_amount`, `estimated_total_cost`, `max_total_cost`,
`cost_currency`, `price_revision`, integer `priority` (1–5), the current
`board_version` and
`authorisation_expires_at`. Amounts and costs are decimal strings. The cost
estimate is operator evidence, not a provider quote. Its approved maximum must
cover the estimate.

Use each exact `task_id` once per file, even when two specifications are
identical. Each JSON object must also have unique field names. Both
`compute-subjects` and `suggest-compute` reject the entire file with exit
code 2 before reading the hub or ledger if either rule fails. They print
no subjects or suggestions for that file. The authorisation expiry must
include an offset and fall within years 1 through 9999 after conversion to UTC.

For each task, obtain the exact digest-bound approval subject and route it
through the existing hub approval workflow:

```sh
synapse entitlements compute-subjects --file private-tasks.json
synapse approval request --name PROJECT/seat --subject compute-credit:SHA256
synapse approval decide --name REVIEWER/seat --subject compute-credit:SHA256 --approve
synapse entitlements suggest-compute --file private-tasks.json \
  --hub-db /path/to/hub.db --reviewer REVIEWER/seat
```

The task must already exist on the same hub board as an open, dependency-ready
task with matching project and version. The subject includes every task field,
including its data class, required amount, full cost ceiling, board version,
price revision and authorisation expiry. A changed
file needs a new approval. The selected reviewer identity must match the
latest approved hub decision. Local suggestions refuse stale account or
balance evidence (default maximum age seven days), suspended/expired accounts,
expired grants, missing or old approvals, wrong project/data/capability, price
revision mismatch, insufficient remaining units and cost over the approved
limit. `--max-evidence-age-hours` can tighten the age bound. Every refusal is
shown as an excluded task; matching pool/window options show their own unit,
expiry and separately declared idle rate.

This is an owner-only advisory read. An approval note is audit evidence, not a
provider authorisation token. The command does not reserve a grant, activate a
billing account, buy capacity, launch a job or change the hub task state. Any
later authorised provider lifecycle is a separate, explicitly authorised step.

## Advertise a pool to fleet planners

A fleet that plans work across hubs needs to know which pools exist and roughly
how much is left. `synapse entitlements advertise --pool POOL_ID --alias ALIAS`
shares one pool, by the owner's choice only, in redacted form. `--dry-run`
prints exactly what would be sent.

**What the advertisement shares:**

- the alias, never the pool id, account id, account label, credential
  reference, products or source references;
- the unit, the resource kind, and the capabilities, data classes and eligible
  projects the planner needs to rule out unsuitable work;
- per window, an opaque reference, the end time and whether the window is
  current;
- a remaining-balance **bucket** per window (`>50%`, `10-50%`, `<10%`,
  `depleted` or `unknown`), never the amount;
- the class of balance evidence, the age of the last observation, the forecast
  state and the confidence.

**What the hub requires:**

- a durable journal (`--db`);
- a cryptographically proven sender;
- the `entitlement-advertise` ACL grant for the alias (target kind
  `pool-alias`), which is always enforced.

The advertisement becomes an audit-only journal row with the advertiser and the
hub id. It is never broadcast to connected seats. Operators and fleet mirrors
read it from the journal, so a seat without journal access cannot see it.
Advertising again records a newer row; nothing is removed.

## Task-class model recommendation

`synapse models recommend` uses the sourced model catalogue and read-only
allowance evidence for a task that has yet to start. Model bars are reviewed
separately from vendor catalogue tags. Put both policy files beside the
installed catalogue under `$XDG_CONFIG_HOME/synapse/` or `~/.config/synapse/`.
Use owner-only permissions such as `0600` on POSIX. The command accepts
`--classes`, `--bars`, `--catalogue` and `--store` for other owner-local inputs.

`model-bars.json` contains exact provider/model bars.

```json
{
  "schema": "synapse.model-bars.v1",
  "rows": [
    {"provider": "anthropic", "model": "example-model", "bar": "strong"}
  ]
}
```

`task-classes.json` contains classes, current seat references, registered
runner names and the kinds of the owner's allowance accounts.

```json
{
  "schema": "synapse.task-classes.v1",
  "seat_refs": ["plan-review"],
  "runners": ["clean-room-replay"],
  "accounts": {"opaque-subscription-a": "subscription", "opaque-api-a": "hosted_api"},
  "classes": [
    {
      "id": "plan-review",
      "title": "Plan review",
      "quality_bar": "strong",
      "min_headroom_percent": 15,
      "default_effort": "medium",
      "review_effort_by_risk": {"low": "low", "medium": "medium", "high": "high"},
      "vendor_rule": "not_author_vendor",
      "expected_input_tokens": 4000,
      "expected_output_tokens": 1000
    }
  ]
}
```

Bars rise from `economy` through `standard`, `strong` and `frontier`.
Vendor rules are `any`, `not_author_vendor` or `pinned:<vendor>`. Cross-vendor
review requires `--author-vendor`. A class with a registered `runner`
returns its name without launching it. A class with an explicit
`hosted_api_accounts` array considers those listed hosted accounts only.
The default account pool contains subscription accounts.

The recommended effort is `default_effort`, or the one that `review_effort_by_risk`
names for the stated risk. Plenty of allowance raises it by one step. A tight
allowance lowers it by one step only when no risk is stated: with `--risk` the
effort of the class is the least that is recommended, also for a risk that the
class does not list.

For each model the tightest applicable active allowance bucket determines
pace. Known headroom below the class minimum excludes the account. An
expired, missing or inapplicable window gives unknown headroom, ranked
behind known headroom. Within that order, expected input and output tokens
weight the sourced prices. Prices in different currencies are marked
incomparable. The allowance ledger and the model policy stay read-only.

`synapse models escalate` appends a `model_escalation` event to the private
`model-escalations` journal beside the entitlement state directory. The
event records the class, the recommended and explicitly selected models,
the selected opaque account ID, the operator's reason and the time.
