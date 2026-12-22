<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<!-- Commercial license available -->
<!-- © Concepts 1996–2026 Miroslav Šotek. All rights reserved. -->
<!-- © Code 2020–2026 Miroslav Šotek. All rights reserved. -->
<!-- ORCID: 0009-0009-3560-0851 -->
<!-- Contact: www.anulum.li | protoscience@anulum.li -->
<!-- SYNAPSE CHANNEL — measured performance and qualification boundaries -->
# Benchmarks

Benchmarks are runnable, committed scripts under `benchmarks/`, with their
results checked in under `benchmarks/results/`. No number here is estimated by
hand. Run them with `make bench`.

## How certain the results are

Most results on this page come from one run each. One run cannot show how far the next
one would land, so seven timed harnesses were repeated on 2026-12-22, five runs each,
with every run a process of its own. The table gives the mean of the five runs and its
expanded uncertainty (Type A after JCGM 100:2008, coverage factor 2.78 for four degrees
of freedom, level of confidence 95 %).

| Result | Harness | Mean | Expanded uncertainty | Unit |
|---|---|---:|---:|---|
| Encode a claim frame | `coordination_wire` | 4.8 | ± 1.9 | µs |
| Decode a claim frame | `coordination_wire` | 7.4 | ± 2.8 | µs |
| Scan 1,000 held claims for a conflict | `scalability` | 2.69 | ± 0.97 | ms |
| Replay 10,000 events | `scalability` | 568 | ± 81 | ms |
| Append one event, median | `sustained_write` | 39.6 | ± 8.7 | µs |
| Append one event with `fsync`, median | `sustained_write` | 10.8 | ± 1.8 | ms |
| Append one event with `fsync`, 99th percentile | `sustained_write` | 180 | ± 170 | ms |
| Create tasks through the A2A bridge | `a2a_bridge` | 2,600 | ± 310 | per second |
| Claim in the coding fleet workload, mean | `coding_fleet` | 80 | ± 13 | µs |
| Verified completion under faults, whole harness | `verified_completion` | 26.7 | ± 3.2 | s |
| Contract conflicts, whole harness | `contract_conflict` | 22.2 | ± 1.5 | s |

The host was a workstation in shared use (Intel Core i5-11600K, 12 threads, governor
`powersave`, load between 15 and 26). Read a single figure elsewhere on this page with
the same caution: on such a host a difference of a third can be chance, and the 99th
percentile of a durable append is uncertain by nearly its own size. The uncertainty does
not cover what all five runs share, such as the disk or the steady load.

All values, also those that did not vary, are in `benchmarks/results/repeated/`. Repeat
them with `make bench-repeated`.

## Service lifetime comparison

The listener-independent service lifetime has been exercised through real hub
startup, socket traffic, shutdown, checkpoint reopening and a second serving
lifetime. Its performance qualification remains open.

Two comparisons on a Linux notebook accessing the Samsung store over SSHFS
exceeded the unchanged 25% regression tolerance. In the latest comparison,
21 alternating baseline/candidate pairs completed all four full-default
harnesses and supplied 43 metrics. The median of the per-run task-checkpoint
p95 latencies rose from 36,042.226 to 51,835.408 microseconds (+43.82%).
Earlier lease-release and short-record parsing failures are also retained;
the later comparison does not re-grade them. These non-isolated observations
do not establish the cause of the difference.

A quiet direct-storage comparison is deferred. The current source and package
have functional qualification, with no claim that the performance gate passed
or that this refactor improves throughput. The older results elsewhere on this
page remain observations of their recorded sources, rather than timings of
this lifetime refactor.

## Installed-version scorecard: `synapse benchmark`

The [retained-log observation](compliance.md) commands have no committed
throughput benchmark or cross-language implementation. Existing write/replay
numbers below do not measure export speed or establish its memory ceiling.
Export limits count selected events and encoded payload bytes; collected
metadata and JSON output still require linear memory.

The committed harnesses below measure this repository; `synapse benchmark`
(shipped in the package) measures *your* machine and *your* installed
version. Its probes run the same production code paths — durable event-store
appends, journal replay, lite relay encoding, and `who` plus claim-to-grant
round-trips over a real loopback WebSocket hub — and the scorecard records
the host context (CPU model, governor, load before/after) with an explicit
shared-workstation isolation label, so the output is honest regression
evidence rather than an isolated-core claim. `--runs N` repeats the probes
and states the expanded uncertainty of every mean. See the
[CLI reference](cli.md) for flags (`--probe`, `--iterations`, `--runs`, `--json`,
`--results`).

## JSON document depth checks

On 2026-12-12 we ran the default Python workloads on a shared Linux
workstation with CPython 3.12.16. The comparison uses `0ee55854` and
the same source with the document readers changed. Both versions use
the existing wire decoder.

| Measurement | Baseline | Bounded documents |
| --- | ---: | ---: |
| Directed chat receipt p50 (µs) | 38,352.93 | 36,279.61 |
| Claim p50 (µs) | 14,725.54 | 23,493.14 |
| Update p50 (µs) | 23,864.06 | 43,463.32 |
| Checkpoint p50 (µs) | 18,991.36 | 41,982.50 |
| Handoff p50 (µs) | 23,515.23 | 44,790.01 |
| Release p50 (µs) | 19,111.74 | 24,270.36 |
| Native record, 256 bytes, p50 (µs) | 17,678.21 | 14,916.73 |
| Native record, 32,768 bytes, p50 (µs) | 19,878.13 | 16,726.59 |
| Claim p50 (µs), static keys | 19,258.71 | 23,147.85 |
| Loop lag p99 (ms), static keys | 2.04 | 3.17 |
| Claim p50 (µs), rotating keys | 18,401.42 | 30,038.39 |
| Loop lag p99 (ms), rotating keys | 1.63 | 6.21 |
| JSON share of profile (%) | 0.77 | 0.84 |
| SQLite durable commit share of profile (%) | 83.82 | 79.93 |
| Sixteen worker and verifier runs (s) | 14.60 | 10.52 |

The chat, lease and key rotation figures are medians of three alternating
pairs of runs. The profiler ran three times per version. Native records
and verified completion ran once per version. All six chat and lease runs
ended with an empty operation outbox. Both versions stored all 700 native
records. Both verified the requested bytes in all four ordinary runs and
all four crashes after the write. Neither verified an absent or incorrect
file.

All five lease operations took longer in the first comparison.
We repeated the same coordination workload in three more alternating
pairs, starting with the changed version. GNU `time` measured user and
system CPU time for each process, including startup. The pressure figure
is the median of the ten-second Linux I/O pressure readings (`some`)
before launch. All six additional runs drained the operation outbox.

| Repeat measurement | Baseline | Bounded documents |
| --- | ---: | ---: |
| I/O pressure before launch (%) | 27.22 | 20.62 |
| Process CPU (s) | 1.07 | 1.13 |
| Elapsed time (s) | 7.18 | 11.64 |
| Directed chat receipt p50 (µs) | 25,561.46 | 36,467.58 |
| Claim p50 (µs) | 12,303.84 | 12,692.77 |
| Update p50 (µs) | 24,836.64 | 22,295.00 |
| Checkpoint p50 (µs) | 16,553.77 | 19,054.78 |
| Handoff p50 (µs) | 19,089.32 | 27,576.62 |
| Release p50 (µs) | 17,123.62 | 19,923.72 |

These timings include the scheduler and storage load of other sessions.
They cannot isolate the cost of checking JSON depth. The five result
files under `benchmarks/results/` retain the paired runs under
`bounded_document_comparison`. Earlier comparisons below describe their
original revisions.

## Storage transaction and replay comparison

The four storage-dependent committed harnesses were rerun at their full default
counts against parent `a1b6fe8d` and the separated table-family/replay code, with
identical runtime dependencies. Results retain the full baseline under
`storage_comparison.baseline`, the candidate source-manifest digest and the
harness digest. Candidate measurements use a frozen parent tree with only the
storage changes, excluding concurrent uncommitted wake-adapter work.

| Measurement | Parent | Table families |
| --- | ---: | ---: |
| NORMAL append p50 (us) | 26.780 | 23.365 |
| FULL append p50 (us) | 2,933.832 | 2,932.999 |
| Short durable record p50 (us) | 8,276.162 | 8,427.158 |
| Long durable record p50 (us) | 10,807.462 | 11,014.485 |
| Read 50,000 rows (ms) | 352.756 | 388.728 |
| Replay 100,000 events (ms) | 1,759.928 | 2,304.936 |

These serial nice-19 runs share the workstation and its storage; they have no
reserved cores or discarded warm-up samples. The slower large read/replay
observations are retained, rather than described as an improvement. A single
paired run is functional regression evidence, not an isolated performance
verdict or a production throughput claim. The partial MAC index and additional
ownership/dispatch boundaries are included in the measured code.

Every existing store builds `event_row_mac_idx` at its next writable open.
That first-open build has a one-time cost; subsequent authenticated inserts
maintain the index. Older versions ignore the additive index. The read-only
projection never installs it.

`authenticated_write_benchmark.py` measures fresh MAC-enabled stores using a
fixed public fixture key and verifies every measured row. Three alternating
parent/candidate pairs (500 NORMAL and 100 FULL events each) gave these medians
of the per-run median latency, on the same shared host:

| Authenticated append | Parent p50 (us) | Table families p50 (us) |
| --- | ---: | ---: |
| NORMAL | 35.423 | 34.954 |
| FULL | 5267.937 | 5767.605 |

All raw pairs and the harness digest are retained in
`sustained_write_benchmark.json` under
`storage_comparison.authenticated_write_probe`. These observations include
index maintenance and filesystem noise and establish no isolated throughput
claim. Reproduce with `PYTHONPATH=src python benchmarks/authenticated_write_benchmark.py`.

The earlier frame-pipeline comparison is retained under
`historical_frame_pipeline` in the native-message JSON; its earlier
composition-root comparison is nested under
`historical_frame_pipeline.historical_composition_root`. Their old source
fingerprints remain attached to those measurements, not the current storage
results.

## Coordination wire baseline

`coordination_wire_benchmark.py` measures six fixed version-two baseline frames
and three representative version-three delivery frames using standard JSON
encoding and the production bounded decoder. The committed result in
`benchmarks/results/coordination_wire_benchmark.json`
records per-frame bytes and local median codec time for 1,000 iterations.
The 2026-09-19 Python 3.12.3 shared-host run measured 1,168 bytes for the
unchanged six-frame baseline and 1,498 bytes for the three new delivery frames
(request 441, offer 546, status 511). The nine frames total 2,666 bytes with
default spacing and 2,485 bytes minified. These small control
frames do not establish network throughput or justify a new wire encoding;
the [compatibility guide](protocol-compatibility-plan.md) describes the JSON wire.
This dated fixture sample does not cover all current version-seven frames.

## Signed frames

`frame_signature_benchmark.py` measures what `--require-signed-frames` costs.
The gate workload signs 2000 claim frames on one session and runs the hub
gate's full check on each: RFC 8785 bytes, Ed25519 verification, key lookup,
and session and sequence binding. The hub workload sends 120 claims over a
real loopback WebSocket to a real hub and waits until each is granted, first
with the requirement off and plain frames, then with it on and signed frames.
Each claim's time includes signing it on the client. Three consecutive runs
on one shared workstation (Python 3.12, cryptography 50.0.2) gave these
medians:

| Run | Sign p50 (us) | Gate check p50 (us) | Hub claim, plain p50 (us) | Hub claim, signed p50 (us) |
| --- | ---: | ---: | ---: | ---: |
| 1 | 75.6 | 140.4 | 350 | 580 |
| 2 | 76.0 | 140.7 | 317 | 572 |
| 3 | 73.2 | 137.0 | 307 | 552 |

Raw results are in `benchmarks/results/frame_signature_benchmark.json`. The
numbers establish no production throughput claim. Reproduce with
`PYTHONPATH=src python benchmarks/frame_signature_benchmark.py`.

### Key-set rotation and the serving loop

`--workload key-set` runs a real hub with a journal and a per-message key set.

- **Load:** claims signed with one key arrive every 20 ms, each released after its grant.
- **Probe:** a loop-lag probe sleeps 5 ms and records how late it wakes.
- **Runs:** once with no key change, and once while another key's secret file is
  replaced every 0.5 s.

**The comparison:** the version that checks the files at each verification and journals the audit
rows on the loop, against the version that reads them and writes the rows in worker threads. Rounds
alternate between the two, on one shared Linux server (Python 3.12). Medians:

| Storage | Version | Rotation | Loop lag, largest (ms) | Loop lag, p99 (ms) | Claim p50 (ms) | Claim p99 (ms) |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| SAS disk, 4 rounds | checks at verification | no | 7.2 | 2.14 | 4.73 | 6.66 |
| SAS disk, 4 rounds | checks at verification | yes | 37.2 | 2.50 | 4.44 | 6.97 |
| SAS disk, 4 rounds | worker threads | no | 7.6 | 2.02 | 4.23 | 7.07 |
| SAS disk, 4 rounds | worker threads | yes | 41.0 | 2.33 | 4.38 | 6.53 |
| tmpfs, 3 rounds | checks at verification | yes | 3.8 | 2.12 | 3.94 | 5.68 |
| tmpfs, 3 rounds | worker threads | yes | 2.4 | 1.93 | 3.89 | 5.28 |

**On healthy storage the two versions do not differ measurably.** A key change
on the SAS disk adds a stall of about 35 ms to the loop in both versions, and none on tmpfs.

**Where the stall is not:** asyncio's debug mode, at a 20 ms threshold, finds no
callback that long while claims run. A writer replacing a file the hub does not
watch causes no stall either. The stall lies outside the loop's callbacks, and
moving the key-set work to worker threads does not remove it.

**What the worker threads do guarantee:** a verification never waits for a file or
the journal, whatever they cost. Tests that slow the read or the journal to one
second show the verification answering at once.

Raw results are in `benchmarks/results/frame_signature_key_set_benchmark.json`.
Reproduce with `PYTHONPATH=src python benchmarks/frame_signature_benchmark.py --workload key-set`.

## Relay token benchmark

`relay_token_benchmark.py` measures how much the lite relay encoding shrinks a
channel feed for a token-budgeted observer. It replays a fixed trace of broadcast
envelopes and reports three serialisations so the saving is decomposed honestly,
not quoted as one inflated figure: the full envelope on the wire, that same full
envelope minified, and the version-2 lite encoding.

On the committed 12-message trace, the lite log is **2498 of 2826 bytes (88%)**
and **807 of 919 tokens (88%)** of the raw wire form. Against the same full
envelope minified, it is **2498 of 2617 bytes (95%)**. Every payload and
auxiliary field present in the trace round-trips; timestamps are normalised to the
documented millisecond precision. The older 59% byte result counted dropped grant
and presence fields as a saving and is intentionally superseded. Byte counts are
exact; token counts use `tiktoken` when installed.

## Routing benchmark

`routing_benchmark.py` measures how the task-class router classifies a fixed
prompt set and verifies that a tiered client dispatches each prompt to the
backend for its class. On the committed 15-prompt set the split is **4 rule / 4
slm / 7 heavy**, and dispatch is verified.

Per-tier model latency needs a live model server, so it is out of the offline
scope and is documented as such rather than fabricated.

## Scalability benchmark

`scalability_benchmark.py` profiles the hub costs that grow with the amount of
work it holds:

- **Lease expiry.** Since 0.40.0, stale leases are expired through a min-heap
  keyed by lease expiry. A heartbeat over live claims checks the heap top and is
  near-constant in the claim count; a mass-expiry event drains the due heap
  entries. The benchmark describes the current heap-indexed implementation, not
  the older linear expiry model.
- **Event replay.** A hub with a durable log rebuilds state on start-up by
  replaying events.
- **Scope-conflict scan.** A new non-overlapping claim checks its file scope
  against live claims in the same worktree. That scan remains
  `O(active_claims)`.

On the committed reference host (Intel i5-11600K, Python 3.12), the current
results are:

| Active claims | Steady heartbeat expiry (us) | Mass expiry (us) | Non-overlap claim scan (us) |
| ---: | ---: | ---: | ---: |
| 10 | 0.788 | 15.000 | 52.032 |
| 100 | 0.750 | 82.700 | 352.664 |
| 1,000 | 0.710 | 1,117.430 | 2,864.720 |
| 10,000 | 0.956 | 22,135.310 | 30,417.658 |
| 100,000 | 0.682 | 138,498.600 | 321,395.649 |

Replay also scales with event count on the same reference run:

| Events | Replay time (ms) | Events/s |
| ---: | ---: | ---: |
| 100 | 2.028 | 49,320 |
| 1,000 | 24.389 | 41,001 |
| 10,000 | 194.883 | 51,312 |
| 100,000 | 2,304.936 | 43,385 |

**Reading it honestly.** At the local-first design scale — a handful to a few
dozen agents holding tens to low-hundreds of claims — steady lease expiry is
effectively flat, because no live lease is due. Mass expiry and durable replay
scale with the amount of work being drained or replayed. The remaining linear
hot path is the scope-conflict scan for a new non-overlapping claim; it is
measured separately so any future indexing work can be justified by data rather
than by the old, now-stale expiry model.

**Indexing decision.** Loaded workstation evidence from the committed benchmark
shows why we keep the scope-conflict scan linear inside the local-first
envelope. The decision uses a local-first ceiling of 100 active claims in one
worktree; this run measured 213.846 µs per non-overlapping probe claim at that
ceiling, below
the 10,000 µs threshold encoded in the benchmark. Operators should revisit
indexing when one worktree regularly holds 1,000 or more active claims, where
this run measured 2,947.048 µs per probe claim and the linear shape becomes
visible. This benchmark is non-isolated functional evidence, not a production
throughput claim.

## A2A bridge benchmark

`a2a_bridge_benchmark.py` measures the local HTTP+JSON bridge logic without a
network server: task creation, SYNAPSE reply correlation, task listing, push
delivery callback dispatch, and bounded subscriber fanout.

The [recorded reference artifact](https://github.com/anulum/synapse-channel/blob/main/benchmarks/results/a2a_bridge_benchmark.json)
retains the earlier 250-task, 32-subscriber reference in its top-level fields.
The current comparison is separately recorded under `execution_outcome_contract`.
The following figures are the earlier reference, not a fresh current-build result:

| Operation | Result |
| --- | ---: |
| Task creation | 4,187 tasks/s |
| Reply correlation and evidence | 3,158 tasks/s |
| Task listing | 250 tasks listed |
| Push delivery callbacks | 250 delivered |
| Subscriber fanout | 32 terminal events delivered |

**Reading it honestly.** These are in-process bridge numbers, useful for spotting
local regressions and sizing the single-process edge. They do not measure remote
HTTP server throughput, real webhook receiver latency, TLS, DNS, third-party A2A
conformance, or multi-replica behaviour.

### A2A event snapshots

The [twenty runs and source hashes](https://github.com/anulum/synapse-channel/blob/main/benchmarks/results/a2a_event_snapshots.json)
compare `514c0a5d` with the store that detaches nested event data and
replaces only the affected task's history list on append. Pruning now skips
rollback copies when nothing expires. For removals, the store keeps the
previous mappings without copying each event. Each pair ran
`a2a_bridge_benchmark.profile(task_count=250, subscriber_count=32)` and
`external_surfaces_benchmark.measure_a2a(200)` in a fresh Python process
per version. Even-numbered pairs reversed the order. The table gives the
median of each version's ten results.

| Operation | Parent | Candidate |
| --- | ---: | ---: |
| Task creation (tasks/s) | 1,342.61 | 1,932.26 |
| Reply correlation (tasks/s) | 893.66 | 3,506.71 |
| Subscriber delivery (events/s) | 4,217.69 | 4,648.19 |
| Accepted message p50 (us) | 2,687.87 | 2,503.86 |
| Accepted message p95 (us) | 7,173.91 | 7,295.14 |

Each run correlated all 250 replies, delivered 32 terminal events and
completed all 200 requests of each kind on loopback. The shared host had
variable load. These in-memory runs measure the bridge and local HTTP path.
They do not measure file sync latency or establish a production speedup.

### Scoped execution outcomes

One serial baseline/candidate pair compares source `06c53087` with the scoped
execution observations. Both runs use the unchanged full workload: 250 tasks,
250 replies, 250 push callbacks and 32 subscriber events. The results record
complete source and harness digests, common interpreter/dependency versions,
host load before/after and the explicit source-checkout artefact class.

| Operation | Baseline tasks/s | Candidate tasks/s |
| --- | ---: | ---: |
| Task creation | 2,130.567 | 1,630.742 |
| Reply correlation | 1,153.101 | 913.169 |

The observed creation throughput fell 23.46%, equivalent to a 30.65% increase
in time per task; correlation throughput fell 20.81%. These are serial nice-19
measurements on a shared workstation, without an isolated performance claim.
The unchanged fixture sends legacy task/context replies; it measures compatible
protocol completion, not business-effect confirmation or native vendor work.

## Coding fleet benchmark

`coding_fleet_benchmark.py` measures a deterministic five-agent parallel-edit
session over the real `SynapseState` claim, scope-conflict, release, and journal
replay code. The committed scenario runs seven claim attempts: five disjoint
edits are granted and two deliberate overlapping file-scope attempts are refused.

On the committed reference run:

| Metric | Result |
| --- | ---: |
| Agents | 5 |
| Claim attempts | 7 |
| Granted claims | 5 |
| Refused overlaps | 2 |
| Conflict rate | 28.57% |
| Replay events | 10 |
| Post-release claims | 0 |

**Reading it honestly.** This is a local functional benchmark for claim
coordination evidence: conflict rate, claim latency, release cleanup, and replay
recovery. It does not measure model latency, editor integration latency, remote
coding-agent services, GitHub PR throughput, or external A2A/MCP conformance.

## Contract conflict benchmark

`benchmarks/contract_conflict_benchmark.py` measures `synapse contracts check`
against real merges. It builds fifteen labelled scenarios in disposable git
repositories, runs the check first, then merges the branches in a scratch
clone. An oracle independent of the digests decides whether the merged clients
call, and the merged deployment routes, only endpoints the merged spec defines.
Three composed scenarios put an interface change, a client built on the old
version and a deployment on separate branches with no shared file.

| Outcome | Count | Scenarios |
| --- | ---: | --- |
| caught | 4 | removed endpoint vs usage built on the old spec; spec change without regeneration; removed endpoint vs a deployment routing it, built on the old spec; the same with a client and a deployment both built on the old spec |
| missed | 3 | a client not declared in `contracts.json`, including a sibling directory outside the declared path; a deployment not declared in `contracts.json` |
| false block | 5 | added endpoint; whitespace-only spec change; usage that avoids the removed path; malformed record next to a correct regeneration; added endpoint vs a deployment that only scales |
| clear | 2 | unrelated docs; two independent contracts |
| refused | 1 | a branch that drops a declaration |

Lost parallelism under a counterfactual "block on any finding" policy: 5 of
the 7 mergeable scenarios. The check itself blocks nothing. These are chosen
cases, not a sample of real work, and the counts are not a rate. Run with
`PYTHONPATH=src python benchmarks/contract_conflict_benchmark.py`; the record
is `benchmarks/results/contract_conflict_benchmark.json`.

## Socket chat and keyed lease handlers

`PYTHONPATH=src python benchmarks/coordination_handlers_benchmark.py` runs
100 receipt-requested directed chats and 20 complete keyed lease cycles through
two actual clients and an isolated durable loopback hub. Every cycle claims,
updates, checkpoints, hands off and releases; the harness verifies stored chat
and claim counts, an empty final claim set and zero pending operation outbox.

Three alternating parent/candidate pairs compare source `0184a1d8` with the
local delivery and lease-stage decomposition. Each row is the median of the
three measured per-run medians, in microseconds:

| Operation | Parent p50 (us) | Handler stages p50 (us) |
| --- | ---: | ---: |
| Directed chat receipt | 16363.081 | 19226.958 |
| checkpoint | 7635.498 | 7347.682 |
| claim | 8687.961 | 8212.138 |
| handoff | 11616.502 | 10480.377 |
| release | 7575.021 | 7834.439 |
| task_update | 8490.360 | 7558.549 |

These serial nice-19 runs share CPU and storage with other workstation sessions.
They establish functional regression evidence, without an isolated performance
claim. The slower directed-chat and release observations remain visible. Full distributions, source and harness digests, observed CPU and load
context are retained in `coordination_handlers_benchmark.json`. The earlier stage
comparison, including its initial measurements, is retained under
`earlier_handler_stage_comparison`;
no observation was discarded. Existing record, store, wire and state-only
harnesses measure different unchanged paths.

### Receiver evidence comparison (2026-10-14)

Three alternating runs compare `c1d3856` with the receiver-evidence integration.
Each run uses the unchanged default 100 directed chats and 20 lease cycles.
The following values are medians of the three per-run medians, in microseconds:

| Operation | Baseline p50 (us) | Receiver evidence p50 (us) |
| --- | ---: | ---: |
| chat | 23386.356 | 18652.875 |
| checkpoint | 7801.187 | 8701.878 |
| claim | 8290.753 | 8367.819 |
| handoff | 12383.050 | 13465.151 |
| release | 8540.601 | 8955.476 |
| task_update | 8126.730 | 9389.813 |

All six actual loopback runs completed with the expected journal and operation
counts. They share CPU and storage with other workstation sessions; these
measurements support functional regression assessment without a performance
improvement claim. The JSON record retains all six distributions, exact source
and harness hashes, and the complete earlier handler-stage comparison. CPU/load
snapshots were not recorded for this comparison. The routing hub implementation
is Python; optional receipt metadata remains opaque to the other language SDKs.

The decomposition changes the two original handler modules (2,262 lines)
to five modules (2,981 lines, including native documentation and typed
stage boundaries). Shorter procedures do not imply fewer source lines.

## Hot path profile and the Rust core decision

`PYTHONPATH=src python benchmarks/hot_path_profile.py` runs the workload of the
previous section (100 receipt-requested directed chats and 20 keyed lease
cycles) three times under the deterministic profiler. It splits the time into
stages. On 2026-11-06 the workstation ran Python 3.12 with a load average of
2.6, shared with other sessions. The median share of profiled time per stage
was:

| Stage | Share |
| --- | ---: |
| SQLite durable commit | 54.2 % |
| `fsync` (outside SQLite) | 5.0 % |
| other SQLite statements | 2.8 % |
| socket I/O | 2.9 % |
| WebSocket framing | 3.6 % |
| JSON | 2.7 % |
| hub logic | 8.4 % |
| client logic | 0.5 % |
| `asyncio` | 6.2 % |
| other (standard library) | 12.1 % |

The median was 2.51 durable commits per operation. The median p50 was
4,766 µs for a claim grant and 6,827 µs for a directed chat with its delivery
receipt.

**Decision: no Rust core and no sharding for these paths.**

- **What a faster core could save.** The Python code the profile names on
  these paths (hub logic, client logic, WebSocket framing, JSON and
  `asyncio`) takes 21.1 % of the time. The "other" stage is mostly the rest
  of the standard library, which is Python code too, so the bound is the sum
  of the two: at most 33.2 %, about a third. A rewrite that made all of it
  free would save no more than that.
- **What dominates.** Durable SQLite commits take more than half, more than
  that whole bound, and a
  rewrite in any language keeps them. They come from the guarantee that a
  grant is on disk before it is acknowledged (INV-JA-1).
- **Where speed would come from instead.** A real gain would mean fewer
  commits per operation, for example group commit across concurrent
  requests. That changes when a client may see an acknowledgement relative
  to durability, so it is a behaviour decision for the project lead, not a
  performance fix.
- **Sharding.** At the local-first scale, a handful to a few dozen agents per
  hub, one hub is far from saturated, and the scalability section above shows
  the linear scope scan stays inside its budget up to 100 claims per
  worktree.
- **When to revisit.** Revisit with this profile if Python code grows above
  about half of the time, or if a deployment regularly holds 1,000 or more
  claims in one worktree.

The full figures, each run and the host load are in
`benchmarks/results/hot_path_profile.json`.

## A2A edge, dashboard edge and pane wake

`PYTHONPATH=src python benchmarks/external_surfaces_benchmark.py` serves the
A2A bridge and the dashboard with the product's own servers on loopback and
sends 200 requests of each kind, one real TCP connection per request, each
read to its end: the agent card, an accepted message, a message refused for
its `Host` before the body is read, the dashboard snapshot document and the
classic page, the last two against a live hub. It then injects 5 wakes,
each into a new owned tmux session running a harmless composer; where tmux is
absent the result says so and no wake is measured. A request whose connection
is reset before its answer is complete is counted, not timed.

Three alternating parent/candidate pairs compare source `84a6d9f8` with the
separated handler, page, live-stream and pane-wake owners and the orderly
connection close. Each row is the median of the three measured per-run
medians, in microseconds:

| Operation | Parent p50 (us) | Candidate p50 (us) |
| --- | ---: | ---: |
| A2A agent card | 379.345 | 286.317 |
| A2A accepted message | 1043.190 | 709.921 |
| A2A refusal before the body | 397.556 | 261.321 |
| Dashboard snapshot document | 30440.062 | 29991.340 |
| Dashboard classic page | 30616.040 | 29941.900 |
| Pane wake | 821563.961 | 826091.809 |

These serial nice-19 runs share CPU and storage with other workstation
sessions. They are functional regression evidence, without an isolated
performance claim. The pane wake was the slower observation here; in an
earlier set of three pairs, retained under `earlier_set`, the refusal was. No
request of any run was reset. On Linux the parent's immediate close after a refusal
still left the client its answer, so this workload does not show the reset
that Windows clients met; that defect is covered by the connection tests, not
by these numbers. Full distributions, source and harness digests, the load
before each run and the host are retained in
`external_surfaces_benchmark.json`; no observation was discarded. The pane
wake time includes the fixed 0.4-second submit delay.

### Provider pane classification extraction

The 2026-10-18 comparison runs the unchanged Python pane harness before
extraction at `55d4050f` and after extraction with source digests recorded under
`pane_classifier_extraction` in the results JSON. Each run delivered all five
wakes through actual owned tmux sessions and the same harmless shell composer.
No external model or native vendor client participates in this workload.

| Operation | Before p50 (us) | After p50 (us) |
| --- | ---: | ---: |
| Pane wake | 838663.773 | 852604.638 |

The observed median increased by 1.66%. These are two serial
nice-19 runs on the shared workstation, with different observed host loads;
they establish functional completion of the same workload, without an isolated
performance or throughput claim. The fixed submit delays are unchanged.
The HTTP measurements above remain historical observations of their recorded
sources; this extraction comparison covers only the affected pane path.

### Native editor profile with the default transport retained

The 2026-10-18 comparison measures baseline `ad3bc70b` against the installed
wheel containing managed native editor readback, with that opt-in **disabled**.
The unchanged Python pane harness delivers five wakes through owned tmux
sessions and the same harmless composer in each serial run.

| Operation | Before p50 (us) | After p50 (us) |
| --- | ---: | ---: |
| Default pane wake | 853155.561 | 861593.765 |

The measured median increased by 0.99%. Host load differed between runs, and
the sample contains one pair of five wakes: it does not establish an isolated
regression or a performance guarantee. All ten wakes were injected. This
comparison covers the retained default transport; it does not measure native
editor readback latency or a model turn. Source/harness digests, wheel digest,
loads and full distributions are in `native_readback_default_profile` in
`external_surfaces_benchmark.json`. The terminal transport has no second
language implementation; this measurement does not qualify the JS/Go wire
clients or cockpit.

### Staged-wake recovery

The 2026-11-20 comparison measures source `5d7f518d` against the change that
matches a wake hint across the edges of a boxed composer, counts a Grok hint as
delivered only beside an empty composer row, and adopts a stage the registry
lost. The unchanged Python pane harness delivers five wakes per run, each into a
new owned tmux session running the same harmless composer, in three alternating
before/after pairs on ML350 (Xeon E5-2640, shared, load about 26 to 29, serial
nice-19). Each row is the median of the three per-run medians, in
microseconds:

| Operation | Before p50 (us) | After p50 (us) |
| --- | ---: | ---: |
| Pane wake | 854153.737 | 852344.847 |

All 30 wakes were injected. The medians differ by 0.21 %, inside the spread of
the runs, so no regression is shown and no improvement is claimed. The harness
composer is not boxed, so this measures the cost of the wider match on the
default path; the recovery itself is exercised by the real tmux tests, not by
these numbers. Every run, its load and the source digests are in
`staged_wake_recovery` in `external_surfaces_benchmark.json`. The terminal
transport has no second language implementation.

### Grok pane classification

The 2026-11-20 comparison measures source `4f27efe2` against the change that
reads a Grok pane from its last finished turn and treats Grok's running-turn
footer as busy. The unchanged Python pane harness delivers five wakes per run
into a new owned tmux session with the same harmless composer, in three
alternating before/after pairs on ML350 (Xeon E5-2640, shared, load about 11 to
14, serial nice-19). Each row is the median of the three per-run medians, in
microseconds:

| Operation | Before p50 (us) | After p50 (us) |
| --- | ---: | ---: |
| Pane wake | 845104.937 | 846494.148 |

All 30 wakes were injected. The medians differ by 0.16 %, inside the spread of
the runs. The harness composer is not Grok, so this measures the cost on the
default path. Every run, its load and the source digests are in
`grok_live_region` in `external_surfaces_benchmark.json`.

### Grok wake settlement

The 2026-12-02 comparison measures source `ca033108` against the change that
settles a Grok wake only on visible turn start, adds one bounded Grok submit
retry and records closed-vocabulary pane classification fields in the local wake
registry at each step. The unchanged Python pane harness delivers five wakes per
run into a new owned tmux session with the same harmless composer, in three
alternating before/after pairs on the workstation (shared, load about 9.2 to
9.8, serial). Each row is the median of the three per-run medians, in
microseconds:

| Operation | Before p50 (us) | After p50 (us) |
| --- | ---: | ---: |
| Pane wake | 833127.438 | 827997.657 |

All 30 wakes were injected. The medians differ by -0.62 %, inside the spread of
the runs, so no regression is shown and no improvement is claimed. The harness
composer is not Grok, so this measures the registry-classification and capture
consolidation cost on the default path; Grok settlement and one-time submit
retry are exercised by the real tmux tests. Every run, its load and the source
digests are in `grok_wake_settlement` in `external_surfaces_benchmark.json`. The
terminal transport has no second language implementation.

### Scoped execution observations

The `execution_outcome_contract` section records a new baseline `06c53087` and
candidate source-checkout pair with full source/harness digests and observed
host loads. Every measured HTTP kind completed all 200 requests with zero
resets; both runs injected all five fixture pane wakes.

| Operation | Baseline p50 (us) | Candidate p50 (us) |
| --- | ---: | ---: |
| A2A agent card | 2125.782 | 2063.226 |
| A2A accepted message | 2848.748 | 3024.711 |
| A2A refusal before the body | 1810.699 | 2018.672 |
| Dashboard snapshot document | 36022.201 | 35129.483 |
| Dashboard classic page | 35637.467 | 35447.697 |
| Pane wake | 871165.637 | 872547.332 |

Accepted-message p50 increased 6.18% in this pair. Other operations also varied;
one shared-host pair does not isolate the cause or establish a performance
guarantee. The overhead is retained rather than presented as a speedup. The
pane workload uses a harmless composer, not a vendor client or model turn;
these measurements do not qualify Windows, JS/Go clients or third-party A2A.

## Verified completion under faults

`verified_completion_benchmark.py` runs each task through `synapse worker-session`
(`--no-arm`, `--outcome-file`) and counts `verified` from `synapse verify-result file`.
The worker, not the counter, writes the file or skips it. `confirmed_done` and
`unknown` are read from the outcome report. The baseline writes the requested
bytes and exits 0. `wrong_content` writes other bytes and exits 0.
`absent` exits 0 without the file. `crash_after_effect` writes the bytes and
kills the session, so the report stays unknown while the file still verifies.
The wake sidecar is off because arming needs a hub; this run does not measure
it. It also does not measure network faults, restart, duplicate delivery, or
withdrawn authority, and it is not the reproducible public fault-and-effect benchmark (baseline, Core and Core with Fleet). Python only: there is no JS or Go
implementation. Reproduce with
`PYTHONPATH=src python benchmarks/verified_completion_benchmark.py`. Counts and
the host timing are in `benchmarks/results/verified_completion_benchmark.json`.
The timing is one shared-host run, not an isolated performance guarantee.
