<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Participant provider routing

`route_candidates(task, candidates)` evaluates every `ModelCandidate` and returns a
`RoutingDecision` with a choice and a rejection code for each excluded candidate.
`select_provider` retains its former choice-or-`None` interface. `orchestrate_session`
uses the decision path and records every decision in `OrchestrationTranscript.route_decisions`,
including an unroutable final round. The router does not query a vendor, validate a billing
account, or reserve spend. The operator supplies observations and their provenance.

## Declare evidence

Pass `now` in Unix seconds to evaluate all candidates at the same instant.
The default is the current system time. A negative or nonfinite `now` raises
`ValueError` before the router checks any candidate, even for an empty list.

Use nonnegative integers for token counts. Prices, cost ceilings, quota
utilisation and timestamps must fit the finite range of a Python float.
Boolean flags are invalid for all of these fields. A bad clock or task
estimate raises `ValueError` before selection. A bad candidate measurement
excludes that candidate with `invalid_price` or `invalid_quota`. The router
continues to evaluate the other candidates. It uses the same cost estimate
for the task ceiling, ranking and the reported choice.

Price and quota observations have separate validity windows. Each takes effect
at its observation time and expires at its own deadline. If a quota expires at
10 and a price expires at 20, refreshing the quota at 10 leaves the price
deadline at 20. At that instant a task with a cost ceiling rejects the expired
quote with `cost_unverified`.

`price_kind=PriceKind.FREE` is an explicit assertion that use of this candidate is free.
`price=ModelPrice(input_per_1k=..., output_per_1k=...)` is a priced quote, inferred as
`PriceKind.PRICED` for older callers. With neither, cost is **unknown** and
`RoutingChoice.estimated_cost` is `None`. A quoted zero remains a priced quote, not a
free assertion. Set `price_currency`, `price_revision`, `price_source`,
`price_observed_at`, and `price_valid_until` where known. Expiry is exclusive:
`now >= valid_until` means stale. A quote with no expiry is treated as current until the
operator refreshes it; time metadata alone cannot establish vendor truth.

`rate_limit_utilisation` is a fraction in `[0, 1]`; `None` means unknown. Set
`quota_source`, `quota_observed_at`, and `quota_valid_until` to make its origin and
freshness visible. A value of `1` is exhausted. Suspended or expired accounts cannot be
selected. Invalid numbers, timestamps, or contradictory free/price declarations are
rejected. Candidate `tags` and `data_classes` must satisfy the task even for a local
model; the default data class is only `public`.

## Declare locality and metered use

`locality="local"` declares that a candidate runs on the operator's own machine, for
example an Ollama model on a listed local endpoint. Every local candidate ranks before
every hosted one; inside each tier the ranking below is unchanged, and
`RoutingChoice.reason` names the tier. The default is `locality="hosted"`, so a
candidate whose author declares nothing is never preferred as local. The router has no
endpoint to check this against: declare `local` only for an endpoint that is on the
[worker's local endpoint list](cli.md#worker-options).

A hosted candidate with a priced quote is metered use. It is excluded with
`metered_without_reference` unless the task names that choice in
`TaskProfile(metered_ref=...)`, for example the run id the caller records. Metered use
is therefore never an automatic fallback when no local candidate is eligible. A local
candidate, a free candidate and a candidate with an unknown price need no reference.

## Choose uncertainty policy

<!-- example: illustrates fragment -->
```python
from synapse_channel.participants import (
    ModelCandidate,
    PriceKind,
    RoutingPolicy,
    TaskProfile,
    route_candidates,
)

task = TaskProfile(
    data_classification="private",
    estimated_input_tokens=2000,
    estimated_output_tokens=500,
    max_estimated_cost=0.50,
    currency="USD",
    policy=RoutingPolicy(
        unknown_price="refuse",
        stale_price="refuse",
        unknown_quota="refuse",
        stale_quota="refuse",
    ),
)
decision = route_candidates(task, candidates)
```

The four policy fields accept `"allow"` or `"refuse"`. Their default is `"allow"`
for compatibility with unbounded advisory routing, while unknown and stale evidence
ranks behind current evidence. For a task with `max_estimated_cost`, the router always
requires a current comparable quote or an explicit current free assertion, regardless
of those policy defaults. A currency mismatch, cost above the ceiling, or unverified
cost excludes the candidate. The ceiling applies to this one estimated turn; it is
neither a billing limit nor a reservation. Later entitlement and spend enforcement
must use a separate authoritative ledger.

`RouteRejection.code` reports a stable machine-readable reason such as
`unknown_price`, `stale_quota`, `cost_unverified`, `metered_without_reference`, `currency_mismatch`,
`account_suspended`, `data_policy`, or `missing_capability`. Inspect `decision.rejected`
before retrying or changing policy. No eligible provider yields `choice=None`; it
does not fall through to an unpriced remote provider.

## Migration

Older unpriced candidates remain eligible for **unbounded** routing under the
default advisory policy, but their cost is now `None` and they rank behind known
current quotes. To preserve an intentionally free local route, declare
`price_kind=PriceKind.FREE` and its allowed data classes explicitly. To require a
verified cost, set `max_estimated_cost` and populate current price and currency
evidence. Callers that need rejection diagnostics should migrate from
`select_provider` to `route_candidates` or read the orchestration transcript.

A candidate can declare `allowance_account_id` to use the private account's
subscription allowance caps. The provider and any bucket model mappings must
match exactly. The orchestrator reads the current caps for bound candidates
before each choice. The router applies a cap after the candidate passes its
existing policy. A cap can lower rank or exclude an exhausted model. It
cannot satisfy a missing or stale quota observation required by the task.
A bound candidate whose account is unavailable is excluded. Cross-hub spend
reservations continue to use the authoritative Fleet allocation contract.
[Local account and quota ledger](entitlements.md)

The [pi participant](pi.md) reports a model's final usage as observation only.
Selecting a pi model or enabling its claim guard does not turn those figures
into verified price evidence or a hard spend reservation.
