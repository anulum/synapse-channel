<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Vendor and provider discovery

Discovery is a read-only candidate intake. It reads the public
[Models.dev provider catalog](https://github.com/anomalyco/models.dev/blob/dev/README.md#api),
the [official MCP Registry](https://github.com/modelcontextprotocol/registry/blob/main/docs/reference/api/official-registry-api.md),
and a bounded public GitHub repository-topic search. A catalog mention can
be wrong, stale or impersonated. It never installs an extension, chooses an
API route, receives credentials or establishes compatibility.

Run a local scan:

```bash
python tools/vendor_discovery.py --strict \
  --report build/vendor-discovery.json \
  --next-catalog build/vendor-catalog-proposal.json
```

The tracked `integrations/vendor-discovery/sources.json`
names the weekly owner and manual alias decisions. The tracked
`integrations/vendor-discovery/catalog.json` is the committed
observation baseline for provider and MCP signals. Raw unreviewed GitHub host
names are kept in the owner-private review record, not this public baseline.
Its records are unreviewed signals, not admitted integrations. The command
leaves both tracked inputs untouched and writes a dated
report plus a proposed next catalog. A maintainer reviews the report before
replacing the baseline; unreviewed host search hits must stay out of a public
catalog until source and publisher review is recorded. The proposal contains identifiers, publishers, first
and last sighting times and per-source SHA-256 digests. The report contains
the small source claims that produced each review item. Raw model lists,
credential names and release bodies are not retained in the baseline.

Candidate kinds distinguish a model/API provider, an MCP server and an agent
host. Each has a publisher and product identifier; API endpoint and transport
are separate source claims. Account, privacy, pricing, support level and
licence are unknown unless a feed explicitly supplies a signal, and even that
signal needs independent review. Aliases must be hand-entered for a proven
rename. A publisher mismatch after aliasing becomes `publisher_conflict`, not
an automatic merge. Neither a publisher conflict nor a withdrawn record
receives an integration suggestion. Reviewers confirm withdrawals with the
publisher. A later reappearance can receive a fresh suggestion.

The MCP scan reads at most three 100-record pages of updates from the last
seven days. GitHub topic search reads at most 100 best-match and 100 recently
updated results. The scanner inspects at most 40 host trees, prioritising
Pages repositories without detected code or licence, and checks at most 25
new MCP repository URLs. It reads bounded GitHub API metadata, README and
workflow text; it never follows Pages or download links. A host with source
code, release asset digest, older owner history and detected licence ranks
above a recent push. A README/Pages download lure paired with a tiny source-free
tree and a five-minute write-and-commit workflow is rejected. Uninspected hosts
have no suggested integration lane. A host whose tree is too large to read
whole (an answer over the 1 MB response bound, a tree GitHub truncated, or more
than 5,000 entries) is listed as `too_large`, with the cause, the entry count
and whether it was a lure candidate. It has no lane, never lifts an earlier
rejection, and is reviewed by hand, lure candidates first. More than 10
`too_large` hosts in one run fail the strict check. A README or workflow too
large to read on a lure-shaped tree is a failed inspection, not `too_large`.
An unreachable MCP repository is held for broken provenance. Inspection limits
and unavailable metadata are visible in the report. These partial
sources never prove that an absent candidate was removed. Only a complete
Models.dev snapshot, a complete small GitHub result, or an explicit registry
`deleted` status can propose withdrawal. A failed feed is `unavailable` or
`stale`; it never becomes an empty snapshot. HTTPS source hosts, query shapes,
response sizes and timeouts are fixed. Only canonical GitHub repository API
URLs are fetched for candidate inspection; no candidate website is fetched.

The weekly `.github/workflows/vendor-discovery.yml` workflow publishes the
report and proposed baseline as seven-day artifacts. It keeps them even when
the strict check refuses, as it does when a review is overdue, and a run that
wrote neither fails. Both files hold unreviewed candidates: the host candidates
come from a GitHub search and can include download lures, so a reviewer reads
them as untrusted data, and an unreviewed host name never enters the public
baseline. The Core maintenance seat reviews them weekly and before adding a new
integration. To promote a
candidate, assign a host-package or provider integration review. Review its
official documentation, publisher control, licence, security, protocol and
version pin, privacy/data locality, authentication, entitlement and costs.
Then run a real isolated host or API journey. A Fleet compatibility profile can consume the
accepted compatibility contract only after Core has verified it. Discovery
does not send outreach, spend API credit, publish support claims or deploy.

The 2026-09-19 first scan recorded 622 unreviewed observations: 222 provider
entries from a complete Models.dev response, 300 MCP entries from the bounded
incremental pages and 100 GitHub topic results. The latter two feeds were
partial. The first report queued all 622 for triage; a repeat against the
saved baseline queued no unchanged entries. The 0.99.27 public baseline omits
the 100 host names; their original record is retained privately for review.
These counts describe the specific dated snapshot, not available or supported
Synapse integrations.

The 2026-11-30 weekly review is partial. Models.dev was complete with 327
providers; the MCP registry (294 entries) and the GitHub host search (183
results) were partial. The scan ran without a GitHub token, so its inspection
stopped early: 14 hosts inspected and 169 not inspected, none rejected; the
MCP repository check did not finish and 6 identifiers were quarantined. The
review queue holds 737 items against the 2026-09-19 baseline: 575 new
(282 MCP, 183 host, 110 provider), 156 changed (145 provider, 11 MCP) and
6 withdrawn (5 provider, 1 MCP). No candidate was admitted, no publisher
conflict was reported, and the public baseline was left unchanged that week.

The 2026-12-01 review replaced the public baseline from an authenticated
scan by the weekly workflow. Models.dev was complete with 323 providers; the
MCP registry (294 entries, at its three-page bound) and the GitHub host search
(183 results) were partial. Even with a token, one run inspects at most 40 host
trees and checks at most 25 new MCP repository URLs, so its inspection is
partial by design: 40 hosts were inspected and 143 were not, none was rejected,
1 MCP repository was unreachable and is held, and 6 identifiers were
quarantined. The baseline records no repository reachability, so a later,
fuller check shows as a changed entry rather than a lost one. The review queue
held 763 items against the 2026-09-19 baseline: 572 new (280 MCP, 183 host,
109 provider), 181 changed (169 provider, 12 MCP), 9 withdrawn (1 MCP and 8
whose removal the publisher must confirm) and 1 MCP entry held for broken
provenance. No candidate is admitted and no publisher conflict was reported.
The December 1 baseline held 913 unreviewed signals, 582 MCP and 331
provider; the 183 host names stay in the owner-private review record.

The 2026-12-12 weekly review used the authenticated workflow snapshot from
2026-12-09. Models.dev supplied 329 providers. The MCP registry and GitHub
search returned partial results with 293 and 194 entries respectively.
Of the 194 hosts, 40 were inspected and 154 were not. All host observations
remain private. Seven MCP identifiers were quarantined and one additional
repository was unreachable.

The queue contained 424 new signals, 146 changes, four explicit withdrawals
and one new provenance hold. The review retained all four withdrawals and
both the previous and new holds. No publisher conflicts were found.
Withdrawn records and publisher conflicts no longer receive integration
suggestions. The December 12 baseline contained 1,147 observations, 810 MCP
and 337 provider records. No integration was admitted.

The 2026-12-21 weekly review was two days late and used the authenticated
workflow snapshot of the same day. Models.dev supplied 330 providers. The MCP
registry and GitHub search returned partial results with 300 and 183 entries.
Of the 183 hosts, 40 were inspected and 143 were not. Three of the 40 had a
tree too large to read; none of them was a lure candidate. Thirty were Pages
sites without source code or a licence and get no integration lane. All host
observations remain private.

The queue contained 401 new signals, 202 changes, four explicit withdrawals
and one new provenance hold. The review retained all of them, together with
the earlier withdrawals and holds. No record changed its publisher, no
publisher conflict was found and no MCP identifier was quarantined. One new
provider signal, Respan, is unreviewed like the rest. The public baseline
contains 1,370 observations, 1,032 MCP and 338 provider records. No
integration was admitted.
