<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — group and project map
-->

# Group and Project Map

## What this group is for

**Agentic Coordination, Assurance and Continuity Systems** builds independent
projects for running AI agents as accountable engineering participants. Teams
use them to let several agents work on the same software without overlapping
changes, to check what an agent says and what it is about to do, and to keep
a verifiable record of what actually happened.

The group serves software and platform teams that run coding agents, security
and compliance teams, auditors and reviewers, AI product teams that need
grounded answers, and researchers working on agent memory and coordination.

The group answers three questions:

- **Coordination** — who is working on what, and who may change it?
- **Assurance** — is what an agent says grounded, is what it is about to do
  allowed, and does a repository hold the evidence it claims?
- **Continuity** — what does the work remember between sessions?

SYNAPSE CHANNEL is the coordination layer: the bus the agents meet on. This
page is the canonical map of the group.

_Project map reviewed on 2026-12-12. Release numbers refer to individual
projects. The [handoff example](#following-a-change-across-projects)
distinguishes local checks from proposed interfaces._

![Twelve projects by responsibility. ORDINANTIA handles work selection locally. IURISPRUDENTIA is the proposed specialist review project.](assets/acaacs_projects.svg)

[Open the twelve-project map (SVG)](assets/acaacs_projects.svg)

The group covers twelve projects. [ORDINANTIA](#ordinantia) connects a
work item to its prerequisites, evidence and outstanding obligations.
[IURISPRUDENTIA](#iurisprudentia) is the proposed place for questions
about rules, contracts and legal authority that need specialist review.
The table groups the projects by the decisions they support.

Two younger repositories are not on the map yet:
[ACAACS-FOUNDATION-TOOLS](https://github.com/anulum/acaacs-foundation-tools),
the tools that the group shares, and
[FABRICA](https://github.com/anulum/fabrica), an inventory of projects and
the versions they deliver to each other. Both are in early development and
have no release.

| Question | Projects |
| --- | --- |
| Who owns the work and what can proceed? | [SYNAPSE-CHANNEL](#synapse-channel), [SYNAPSE-CHANNEL-FLEET](#synapse-channel-fleet), [ORDINANTIA](#ordinantia), [SYNAPSE-POLICY-CHECK-ACTION](#synapse-policy-check-action) |
| What evidence supports the answer or action? | [DIRECTOR-AI](#director-ai), [DIRECTOR-CLASS-AI](#director-class-ai), [DIRECTOR-AI-CLOUD](#director-ai-cloud), [RIGOR-FOUNDRY](#rigor-foundry) |
| What needs specialist interpretation? | [IURISPRUDENTIA](#iurisprudentia) · proposed |
| Where can a team find earlier work or manage access? | [REMANENTIA](#remanentia), [REMANENTIA-PORTAL](#remanentia-portal) |
| Which command output should reach the caller? | [HushLine](#hushline) |

## What the group is becoming

The group is building a **change-integrity plane around agent work**, not a new
agent platform. People keep three things: the mission, the right to see the
evidence, and a stop. One named operation passes eight steps, from the rules
that apply to a durable record, and every step can stop. Each area keeps its own
projects and releases. Underneath sit one identifier spine across the projects,
an executor that holds the access while the agent submits only an intent, and
evidence that any third party can verify offline without trusting a vendor.

![Target architecture. People control the mission and can stop the operation. The agent declares intent, the executor holds access and a reviewer checks the result.](assets/agentic_target_state.png)

This is the target state. It is documented architecture, not a built product;
[how the projects are meant to work together](#how-the-projects-are-meant-to-work-together)
and the [development roadmap](#development-roadmap) say what exists and in what
order the rest is admitted.

## Visual guide

| If you need to… | Start here | Then check |
| --- | --- | --- |
| Choose a project | [Project roles](assets/acaacs_projects.svg) | [Availability and maturity](#status-at-a-glance) |
| Connect two projects | [Dependencies and interfaces](#how-to-read-the-schematic) | [Work outside the group](#connections-outside-the-group) |
| Review a dependency change | [Handover](#following-a-change-across-projects) | [Version comparison](assets/acaacs_pair.svg) |
| Plan an integration | [Eight decisions](#how-the-projects-are-meant-to-work-together) | [Delivery stages](#development-roadmap) |
| Evaluate a claim | [Implementation](#what-makes-the-group-different) | [Evidence](#what-the-system-must-be-able-to-prove) |

## Where to start

| You want to | Start with |
| --- | --- |
| Run several AI agents in one repository without overlapping edits | [SYNAPSE-CHANNEL](https://github.com/anulum/synapse-channel) |
| Check that an LLM answer is grounded before it reaches a user | [DIRECTOR-AI](https://github.com/anulum/director-ai) |
| Audit a repository with evidence bound to each finding | [RIGOR-FOUNDRY](https://github.com/anulum/rigor-foundry) |
| Give agents memory that survives the session | [REMANENTIA](https://pypi.org/project/remanentia/) |
| Keep noisy or sensitive command output away from an agent | [HushLine](https://github.com/anulum/HushLine) |
| Decide which work can proceed and explain a blocked item | [ORDINANTIA](#ordinantia) · local implementation |
| Identify a contract question that needs an authorised reviewer | [IURISPRUDENTIA](#iurisprudentia) · proposed workflow |
| See how far each SYNAPSE CHANNEL capability has come | [Guarantee register](guarantee-register.md) |

## How to read status

Two things are kept apart on this page: **what a project is responsible for**
and **what it has delivered**. A place on the map states a responsibility. It
does not state that a project is complete, deployed or certified.

| Label | Meaning on this page |
| --- | --- |
| **Released** | A public package or release exists. Its maturity is the one its own package metadata declares (alpha, beta, stable). |
| **Private delivery** | The software is delivered under agreement, not as a public package. The repository may be readable by everyone; the licence is still a commercial one. |
| **Unreleased** | The repository exists and is developed; no release has been made. |
| **Architecture documented** | A written design with its main interfaces exists. Implementation, qualification and release are separate milestones. |

Maturity inside a released project is a further question. For SYNAPSE
CHANNEL, the [guarantee register](guarantee-register.md) shows, per
capability, whether it is only described, implemented, wired into the running
product, qualified on a named platform, or released. A receipt for one
platform does not qualify another.

Each project has its own development, versioning and release lifecycle. No
project requires the whole group. Where two projects meet, they meet through a
declared package dependency or through an optional interface that stays off
until an operator configures it.

## Status at a glance

This snapshot uses the project tags, changelogs and package metadata
available on 2026-12-28. A source version identifies development work.
Check the dependency selected by the consumer before combining releases.

| Project | Visibility | Latest release | Maturity | How far it is proven |
| --- | --- | --- | --- | --- |
| SYNAPSE-CHANNEL | Public | 0.99.85 | Beta, before 1.0 | Per capability in the [guarantee register](guarantee-register.md): seventeen capabilities are wired and three are implemented but not yet wired; none is yet qualified, because no qualification receipt has been committed. CI runs on Linux, macOS and Windows. |
| SYNAPSE-CHANNEL-FLEET | Public source, proprietary licence; private delivery | 0.15.2 | Alpha | Fleet 0.15.2 requires Core 0.99.78. A newer Core release needs its own compatibility checks. |
| ORDINANTIA | Public | none (0.2.0 in development) | Pre-alpha | Offline work selection, reviewed handoffs and release checks, exercised locally and by hosted tests. |
| IURISPRUDENTIA | Public | none | Architecture documented | Schemas and validation tools for a proposed research and referral workflow. No product or operational service. |
| SYNAPSE-POLICY-CHECK-ACTION | Public | none; used by commit pin | — | It installs one exact, hash-verified SYNAPSE CHANNEL release; its CI audits every lock. |
| DIRECTOR-AI | Public | 4.0.0 | Beta | Its validation guide states the benchmark scope; external security testing and live deployments are gated. |
| DIRECTOR-CLASS-AI | Private delivery | 0.1.0 (0.2.0 in development) | Alpha | Local functional evidence; no deployment is claimed. |
| DIRECTOR-AI-CLOUD | Private | none (0.1.0 in source) | — | No production service, billing or rate enforcement is claimed. |
| RIGOR-FOUNDRY | Public | 1.0.0 | Pre-alpha declared; 1.0 is the compatibility contract | The CLI, stable imports and schemas have a compatibility contract; detection rules stay in probation. |
| REMANENTIA | Public package, private repository | 0.6.0 | Alpha | Benchmarks on the realistic full setting, reported in its validation guide. |
| REMANENTIA-PORTAL | Private | none (0.6.0 in source) | — | Provider activation and billing are not claimed. |
| HushLine | Public | 0.1.7 on GitHub; 0.1.5 on PyPI, crates.io and npm | — | Four cores held to identical output by shared tests. |

The guarantee register's stages apply group-wide: **described** (documented),
**implemented** (source exists), **wired** (reachable from a command),
**qualified** (a passing receipt for one platform and one artefact) and
**released** (a passing receipt for the released package). A stage counts only
when every earlier stage is reached, and a receipt for one platform does not
qualify another.

## Where your team fits

Choose the work your team does, then start with the projects and interfaces in
that row. A team may span several rows; each project keeps its single
responsibility owner.

| Your team | Projects to look at | What you would do | Interfaces to inspect first |
| --- | --- | --- | --- |
| Work planning and handover | [ORDINANTIA](#ordinantia), SYNAPSE-CHANNEL, REMANENTIA | Find the next eligible task and keep follow-up work visible after a change of owner. | Work graph, event receipts, reviewed briefs and outstanding obligations. |
| Contract and policy review | [IURISPRUDENTIA](#iurisprudentia), ORDINANTIA | Define the question, responsible reviewer and conditions for reopening it. | Proposed referral record and follow-up task. |
| Platform and developer-tools engineering | [SYNAPSE-CHANNEL](https://github.com/anulum/synapse-channel), SYNAPSE-CHANNEL-FLEET | Run several coding agents on shared repositories, on one machine or across machines. | [Coordination model](coordination-model.md), file-scope claims, [protocol](protocol.md), [MCP](mcp.md). |
| CI and release engineering | [SYNAPSE-POLICY-CHECK-ACTION](https://github.com/anulum/synapse-policy-check-action), [SYNAPSE-CHANNEL](https://github.com/anulum/synapse-channel) | Check release receipts against a policy file in CI. | [Policy engine](policy-engine.md), release receipts. |
| Security and compliance | [SYNAPSE-CHANNEL](https://github.com/anulum/synapse-channel), DIRECTOR-CLASS-AI, [HushLine](https://github.com/anulum/HushLine) | Control what agents may change, which actions need approval, and what output reaches an agent. | [Identity and ACL](identity-and-acl.md), [compliance](compliance.md), approvals, output filtering. |
| Audit and review | [RIGOR-FOUNDRY](https://github.com/anulum/rigor-foundry), [SYNAPSE-CHANNEL](https://github.com/anulum/synapse-channel) | Audit repositories and verify agent evidence offline, without trusting the tool that produced it. | Audit candidates bound to evidence, [offline AEF verification](aef-verification.md). |
| AI product and applied ML | [DIRECTOR-AI](https://github.com/anulum/director-ai), [REMANENTIA](https://pypi.org/project/remanentia/) | Check answers against sources before they reach a user; give an assistant durable memory. | Grounding and evidence packets; retrieval through CLI, MCP or HTTP API. |
| Research on agents and memory | [REMANENTIA](https://pypi.org/project/remanentia/), [SYNAPSE-CHANNEL](https://github.com/anulum/synapse-channel) | Study recall, consolidation and multi-agent coordination with reproducible records. | Memory indexing and recall; the hub's audit journal. |

## Programme connections

| Between | Interface | State |
| --- | --- | --- |
| Coordination and continuity | SYNAPSE CHANNEL can recall participant memory from REMANENTIA; REMANENTIA can mirror its recall telemetry to a hub and take findings authored on a hub into memory. | Exists in source, off until an operator configures it. |
| Assurance and continuity | DIRECTOR-AI can use REMANENTIA as a retrieval backend and send it correctness feedback; its advanced tier binds that feedback to the exact recall event and original source REMANENTIA served. REMANENTIA can score recalled answers with DIRECTOR-AI. | Exists in source, off until an operator configures it. |
| Action control and continuity | DIRECTOR-CLASS-AI's MCP gateway governs REMANENTIA's MCP memory tools: a memory write needs a signed memory contract, a high-impact memory change goes to human approval, and recalled memory is reviewed for secret-shaped content before it reaches later agent context. | Exists in source. It applies only when an operator routes REMANENTIA's MCP server through the gateway; neither project depends on the other's package. |
| Work selection and coordination | ORDINANTIA reads an exported SYNAPSE CHANNEL event batch and can run through the optional `synapse work` command. | Tested locally. The operator chooses the input and review. |
| Work selection and assurance | RIGOR-FOUNDRY generates release evidence. A trusted host can use ORDINANTIA to verify the signed statement and check a pair of distributions. | Local tests with disposable signing identities. Production trust and publication require separate decisions. |
| Obligations and specialist review | ORDINANTIA would track the question, owner, due date and review outcome. IURISPRUDENTIA would prepare the source record. | Proposed. No automatic referral or transfer of documents. |

The offline checks above leave execution with the operator. The planned
[coordination and assurance sequence](#coordination-with-assurance-the-order-and-the-gate-for-each-step)
covers a further step, controlling an action while it runs.

## What exists today

### The coordination layer

| Repository | Function | Current status |
| --- | --- | --- |
| [SYNAPSE-CHANNEL](https://github.com/anulum/synapse-channel) | Local-first coordination bus for AI agents: presence, file-scope work claims, messages, task status, receipts and an audit journal on one hub. | **Released** on PyPI and GitHub. AGPL-3.0-or-later with a commercial licence. Beta, before 1.0. Per-capability stages are in the [guarantee register](guarantee-register.md). |

### Coordination

| Repository | Function | Current status |
| --- | --- | --- |
| [ORDINANTIA](https://github.com/anulum/ordinantia) | Read dependencies, select eligible work, explain a hold and track obligations across handovers. | **Unreleased**. Local CLI and optional integration with SYNAPSE CHANNEL. |
| [SYNAPSE-CHANNEL-FLEET](https://github.com/anulum/synapse-channel-fleet) | Multi-machine operation of the bus: durable follower daemon, per-peer trust and configuration, claim forwarding and diagnostics. | **Private delivery** as a wheel under agreement; readable source, proprietary licence. Alpha. |
| [SYNAPSE-POLICY-CHECK-ACTION](https://github.com/anulum/synapse-policy-check-action) | GitHub Action that checks a SYNAPSE CHANNEL release receipt against a policy file in CI. | Public, AGPL-3.0-or-later. No tagged release; used by commit pin. |

The open-source core provides the federation primitives. Fleet operates them
across machines and does not redefine the core's contracts. The Action
installs one exact, hash-verified SYNAPSE CHANNEL release and runs its policy
check; the Action's own version decides which release that is.

### Assurance

| Repository | Function | Current status |
| --- | --- | --- |
| [DIRECTOR-AI](https://github.com/anulum/director-ai) | Response-level guardrail for LLM output: NLI and retrieval grounding, sealed evidence packets and an optional streaming contradiction halt. | **Released** on PyPI and GitHub. Apache-2.0 open core; advanced tiers are source-available under BUSL-1.1 with a text-and-data-mining reservation, from a private index. Beta. |
| DIRECTOR-CLASS-AI | Action control between an autonomous agent and its effectors: action-policy checks, human approvals, gateway enforcement and tamper-evident action evidence. | **Private delivery** by commercial engagement; BUSL-1.1 with a text-and-data-mining reservation. Alpha. Its benchmark evidence is local functional evidence; no deployment is claimed. |
| DIRECTOR-AI-CLOUD | Control plane for a hosted Director-AI API: accounts, API-key lifecycle, usage metering, plan quotas and operator exports. | **Unreleased**; private, BUSL-1.1 with a text-and-data-mining reservation. No production hosted service, billing or rate enforcement is claimed. |
| [RIGOR-FOUNDRY](https://github.com/anulum/rigor-foundry) | Evidence-bound repository auditing: inventories Git-tracked content, emits reproducible audit candidates, binds review decisions to exact evidence and prepares remediation inputs. | **Released** 1.0 on PyPI and GitHub; Apache-2.0. Its CLI, stable Python imports and versioned schemas have a compatibility contract; its detection rules remain in maturity probation, and its package metadata declares pre-alpha. It is not promoted as a fleet-wide audit authority. |

Director-AI answers whether an answer is grounded. Director-Class AI answers
whether an action may run. Director-AI Cloud holds the accounts and metering
of a hosted service; the open package does not depend on it. RigorFoundry
reads a repository and reports candidates with their evidence: a rule match is
input for human review, and a clean scan is not a clean-repository claim.

Director-AI's correctness feedback to REMANENTIA carries the guard's own
judgement of a recalled grounding. It is not independent truth, and a feedback
error does not stop an answer.

### Specialist review

| Project | Function | Current status |
| --- | --- | --- |
| [IURISPRUDENTIA](https://github.com/anulum/iurisprudentia) | Prepare legal and contractual questions for an authorised reviewer when a decision depends on them. | **Architecture documented**. Only the proposed routing rules have been exercised on synthetic examples. |

### Continuity

| Repository | Function | Current status |
| --- | --- | --- |
| [REMANENTIA](https://pypi.org/project/remanentia/) | Local-first, auditable memory for AI agents and knowledge-intensive software: project-file indexing, hybrid retrieval, consolidation and an entity graph, through a CLI, an MCP server and an HTTP API. | **Released** on PyPI; AGPL-3.0-or-later with a commercial licence. Alpha, in active development. |
| REMANENTIA-PORTAL | Account and billing or licence-request portal for the product family. It runs no customer workload. | **Unreleased**; private, AGPL-3.0-or-later. Self-service entitlement issuance, refunds and live billing are not claimed. |

Remanentia owns memory, recall and consolidation. The Portal owns customer
accounts and commercial requests, and no product runtime logic.

### Supporting tools

| Tool | Function | Current status |
| --- | --- | --- |
| [HushLine](https://github.com/anulum/HushLine) | Local command-output filter: runs a command, then limits, shapes and redacts its output before it reaches a caller. Four independent cores: Go, Rust, Python and Node. | **Released** on GitHub (0.1.7) and on PyPI, crates.io and npm (0.1.5); AGPL-3.0-or-later. Works on its own; it has no interface to the other projects. |

HushLine is the group's first supporting tool. Further tools and components
are formed and tested in the group's internal workbench and appear here once
they join the group. This page names none in advance.

## Capabilities by project

This section lists, per project, the capabilities added since the previous
review of this page (2026-11-06) and the capabilities its roadmap plans. It
names capabilities, not every change. Each project's own changelog and roadmap
remain authoritative, and a private project's capabilities reach a customer
only through its delivery agreement.

| Label | Meaning in this section |
| --- | --- |
| **Released** | Carried by a published release or delivery, named in brackets. |
| **Unreleased** | In the project's source and recorded under "Unreleased" in its changelog. No release carries it yet; it reaches users with the project's next release. |
| **In review** | Built and under independent review, not yet in the project's source. |
| **Planned** | Named in the project's roadmap or in an agreed design. No date is given, and nothing planned is delivered until its evidence exists. |

### SYNAPSE-CHANNEL

**Released** (0.99.46 to 0.99.71):

- **Governed operations.** A claim holder declares an operation and its
  effect before acting. One approval by another identity admits one attempt,
  a silent attempt can be sealed, a stop or resume acts on a scope, and
  outcome and verification records tell whether an effect was verified, found
  absent or is still unknown. `synapse ops run --hub` takes a catalogue
  operation through this path, and an effect-safety suite runs its variants
  against the package's own stack.
- **Autonomy levels per scope.** A level is set by hand or raised one step on
  a judged and recounted record, and is lowered by a missed deadline, an
  overlong stop or an incorrect acceptance.
- **The cockpit as the dashboard's front door.** It shows each operation's
  chain, checks the recorded intent digest in its approval view, names refused
  operations and silent attempts, takes declared groups and observed peer hubs
  as scopes, and applies a setup plan once, after explicit confirmation, with a
  receipt for every outcome.
- **Identity and transport.** Rotating connect tokens with expiry policies and
  audit rows; Ed25519 frame signatures bound to each connection's session,
  signed by the Python and JavaScript clients; required identity proof;
  per-message HMAC key sets, metrics token sets and peer tokens that rotate
  without a restart.
- **Evidence.** AEF signed tree heads and chain-continuity checks, a
  post-quantum countersignature for tree heads (Ed25519 with ML-DSA-65),
  signed and versioned policies for `policy-check`, and `synapse export`, which
  takes the journal out as JSON Lines or plain SQLite.
- **Seats that survive a crash or a reboot.** A seat holder, a per-host
  session ledger and `synapse ledger restore`.
- **Safe reading beside a running hub.** The event log records its store
  format, a release refuses a newer one, and offline readers open it read-only.
  An experimental forward event feed serves findings to memory consumers.
- **Mailboxes.** Role mailboxes, and finding, handing over or closing mail
  nobody will collect.
- **Federation.** One import surface for federation consumers, a follower that
  quarantines a peer whose journal instance changes, public claim views between
  hubs, and grants scoped to a request's namespace.
- **Integrations.** Remote MCP clients through a stable-bearer gate, local-only
  model routing, more agent command-line tools as providers, an interop lane
  run by the official MCP and A2A SDKs, and a correlation contract that places
  model calls, policy decisions and operations into one task trace.
- **Supply chain.** A release payload signed only when a second runner
  rebuilds the same bytes, and CI jobs under an outbound-connection monitor.

**Released in 0.99.68:**

- Under the autonomy ladder a level never rises above the ratified cap, and an
  automated approval cannot act at the lowest level.
- A cross-domain grant covers only the namespace each target lies in, and a
  delivery request is authorised on its target.
- A SQLCipher rekey rotates the replay store with the event store, and threshold
  key escrow binds each share by digest and the key's fingerprint to its
  metadata, and can escrow the row-MAC key.
- The systemd service reports readiness and feeds a watchdog, and the
  forward-backlog alert pages by the age of the oldest forward.

**Released in 0.99.69:**

- Replay protection: a replay timestamp is stored only when it is finite and
  fresh, an evicted nonce stays inadmissible across wall-clock steps, every
  mutating frame must be signed when message authentication is required, and
  first-use registration floods cannot crowd out a pinned identity.
- A slow reader's mailbox replay is bounded and no longer stalls or drops
  broadcasts to other readers.
- Receipts: an AEF receipt verifies only under its own log's key, and a release
  receipt's signature covers its whole body, not only its log commitment.
- Storage: a hub-lifetime writer lock keeps backups and rekeys away from a
  serving hub, backups include the whole store family, and the write-ahead log
  is flushed before a checkpoint is anchored.
- Identifiers follow a strict ASCII grammar at registration and for channels
  and roles, a task's project scope is set once and stays inside its namespace,
  and a private channel's chat stays out of the public history after a restart.

- Receipts can be bound into the coordination log they cite, with an
  inclusion proof, and an open replay ledger follows the high-water mark that
  another process sharing it committed.
- An A2A bridge hands work only to its configured seat, or to a seat on its
  explicit allow-list, which is empty by default.
- Contracts and keys: a stateless principal composition envelope,
  narrow-waist compatibility rules with signature-suite vectors, context-bound
  at-rest envelopes with overlap key rings, a key-id-indexed row-MAC key ring
  that rotates live or offline, and AWS KMS keys bound to their encryption
  context.
- Operations: a seat that holds live work without a waiter is reported and
  its abandoned claims are swept, an approval-load rule can keep an emergency
  reserve, the spend ledger uses SQLite WAL with `synchronous=FULL` for local
  durability, and the cockpit meets WCAG 2.2 AA contrast.

**Released in 0.99.70:**

- Claims and progress: a claim set is granted whole or refused whole, a stalled
  claim is noticed from its execution progress, and a lapsed lease is released
  in the journal before the claim leaves memory.
- Settlement: spend reservations bind to an operation attempt and can be
  released by its seal, result verification v2 is scoped to one attempt and
  refuses the operation's own actors, and a durable settlement ledger bounds
  each attempt.
- Approvals: signed approval and policy-generation envelopes with Python and
  TypeScript vectors, homogeneous approval batches journalled per item, a
  by-hand level raise of one level recorded only by a person, and a dashboard
  scope stop.
- Evidence and operations: signed forensic evidence bundles and qualification
  receipts that verify offline, hub backups with a manifest and an external
  witness, hub cells recorded once in the journal, and a systemd watchdog that
  vouches only for a healthy hub. A journal written by 0.99.70 moves to store
  format 2, which 0.99.69 refuses.

**Released in 0.99.71:**

- Session identity: `synapse mcp --native-client claude` binds the bridge name
  and role prefixes to the Claude Code session, `--name-suffix` names a Codex
  seat's bridge after its forwarded seat identity, and `synapse adapters
  claude-plugin install --native-session` binds the plugin's bridge and claim hook to the
  session, so several sessions of one client on a host no longer share one hub
  name or one claim.
- Federation and tooling: twelve scoped modules under
  `synapse_channel.federation_api` expose the names Fleet consumes while the
  existing facade keeps every export and object, a workflow pin check and a
  relay confidentiality marker join the tools, and Antigravity CLI gets a
  native live-claim guard.
- Hardening: the shared-spend ledger and its grant check, cross-hub claim and
  message forwarding, signed-event project scope, headless participant options
  and the standing multi-hub watch. The public multi-hub view is now
  `public-v3`, and every released view stays available by version.

#### Released through 0.99.85

- The session ledger can restore seats across supported agent clients.
  Version 0.99.76 uses a shared process launcher with deadlines and bounds
  the depth of more JSON inputs. Version 0.99.77 checks runtime types in
  CI, adds work filters and reports to the Cockpit, and tightens delivery
  and receipt checks. Version 0.99.78 adds continuity hooks for Claude Code,
  requests that expect a reply, and enforced stream lifetimes. Version
  0.99.79 routes signed calls to operator-enrolled services and keeps
  federation working on CPython 3.14.11. Version 0.99.80 replaces a
  vulnerable container base, signs the release image, issues seats' git
  signing keys and carries VEX and lifecycle documents. Version 0.99.81
  makes REMANENTIA recall strict and type-exact by default, reads the event
  store's journal instance exactly as stored, and ends a parent-bound wait on
  Windows when its parent exits. Version 0.99.82 no longer lets the verdict
  of an author approve the author's own work, closes private files to other
  accounts before their first byte, keeps a hub with a long log quick and
  small, and lets the owner make an offline root key and certify role keys
  with it. It also lets a hub settle a governed change: an approver reads
  exactly what the approval names, a seat that took no part judges the
  finished attempt, and a custodian keeps its result. Version 0.99.83
  refuses the approval of an object by one of its authors, keeps credentials
  out of Git publication records, and tells a sender which of several names
  a message did not reach. Version 0.99.84 writes a lease that runs out
  into the journal, brings mail for the send-only name of a seat to that
  seat, and lets a sender mark a message that expects nothing. Version
  0.99.85 ends the command of a terminated `synapse lock` before it tries
  to give the lease back, and lets an operator name the program that
  answers for a service prefix. See the
  [release history](https://github.com/anulum/synapse-channel/blob/main/CHANGELOG.md)
  for the changes between the earlier milestones and this release.

**Planned** (roadmap, before 1.0):

- A smaller golden path from install to a verified receipt, a frozen 1.0 wire
  and API contract with version-negotiation fixtures, exercised backup,
  restore, migration and soak evidence, and published external validation.

**Planned** (roadmap research candidates, each with its own threat model):

- An agent change transaction: a declared intent, scoped authority, an approval
  bound to that exact intent, one application of it, and verifiable receipts.
- Consistency proofs between signed tree heads, an executor profile with a
  per-run isolation record, and semantic claims beyond paths and Python
  symbols.
- Per-operation, non-transferable capability tokens, and managed workload
  identity after demonstrated demand.

### ORDINANTIA

#### Unreleased · local implementation

A work graph records tasks, dependencies and the conditions for accepting
a result. A team can inspect why an item is blocked, pass it to a successor
and compare two snapshots to find outstanding work. Closing a task can
leave a review, renewal or correction due later.

- **Intake.** An external file or exported event batch starts on hold.
  A receipt identifies the input. The host checks a separately reviewed
  brief against its recipient, source, validity window and withdrawals.
  Text inside the source cannot authorise an action.
- **Continuity.** The next worker can read a verified change to an earlier
  queue or the complete snapshot. Use the smaller form only if it reproduces
  the same reviewed result. Recheck the source before reusing recalled work.
- **Release checks.** A host can compare independently regenerated documents
  with a signed statement, then check two wheels against their manifests,
  the consumer's dependency lock and its packaged compatibility record.
  A changed host decision invalidates the pair.

Local trials used the standalone command and the optional SYNAPSE CHANNEL
plugin. The release checks run in a host application. Installing the plugin
does not enable a signing service or automatic publication.

### IURISPRUDENTIA

#### Architecture documented · proposed on-demand review

A team may need to know which version of a rule applies, what a contract
requires or whether a proposed act needs a qualified professional. The
proposed workflow starts with a specific question and the minimum material
the reviewer is authorised to read.

| Review step | Record to retain |
| --- | --- |
| Establish scope | Jurisdiction, relevant date, parties, mandate and missing facts. Leave unresolved scope open. |
| Check sources | Official text or contract version, effective dates, relevant passages and conflicting interpretations. |
| Prepare a decision | Separate quoted terms from interpretation, identify uncertainty and name the person responsible for review. |
| Refer or follow up | Route signature, certification or notarial work to the authorised person. Track deadlines, corrections and changes to the underlying rule. |

Synthetic routing cases exercise how incomplete records are held. They
establish no legal conclusion. The project has no live service, signing
authority or notarial function.

### SYNAPSE-CHANNEL-FLEET

**Released** (private deliveries 0.9.0 to 0.12.0):

- An incident timeline that reads a hub's operation records and gives one
  verdict per task: safe to retry, already happened, unknown, or stale node.
- OpenTelemetry export of model usage, claim denials and operation records into
  task traces under the core's correlation contract.
- `synapse-fleet ops`, which reports each check on its own: daemon alive, peer
  authenticated, replication fresh, participant reachable, message
  acknowledged and task outcome.
- The live headroom of shared spend pools, read from their owner hubs.
- Attachment transfer from a peer hub's grant, with resumable owner-only
  staging and an optional import into the local hub's store.

#### Private delivery through 0.15.2

- The follower reports readiness and watchdog updates to systemd.
  Fleet 0.14.0 selects Core 0.99.74 in its package and compatibility record.
  The Core release number at the top of this page describes a separate
  release line.
- Fleet 0.15.2 of 2026-12-20 selects Core 0.99.78.

### SYNAPSE-POLICY-CHECK-ACTION

**Unreleased** (used by commit pin):

- The Action lives in its own repository and installs one exact,
  hash-verified SYNAPSE CHANNEL release.
- Inputs can no longer reach command-line flags, a malformed `enforce` value or
  an empty required input fails closed, and the report output uses a random
  delimiter per run.
- A blocking advisory audit of every committed lock in CI.

### DIRECTOR-AI

#### Capabilities through 4.0.0

- A production support contract: a typed catalogue that classifies every
  public export and command once, and one generated support block in the
  README and the deployment guides.
- A model lifecycle contract, row-level training provenance with source-cluster
  splits, a post-training anti-regression check against a general benchmark,
  and INT8 range options for ONNX export.
- Conformal calibration that records source clusters and its target coverage.
- Streaming: the delivered text and the halt verdict are returned together, and
  every halt latches both the Rust and the Python kernels.
- The Go gateway serves metrics of its scoring outcomes by reason.
- Privacy-budget accounting, passport validity, tenant-scoped contradiction
  checks and key handling fail closed on malformed or out-of-range input.

**Planned** (roadmap):

- Qualification of a complete autonomous workflow: authorised execution,
  approval consumption, independent verification and durable retention of the
  complete result. A feedback receipt alone does not establish these.
- Repairs and retries as new attempts under the original, cumulative time,
  token, cost and effect budgets.
- External security testing, benchmark claims and live deployments, each behind
  its evidence gate.

**Planned** (design under review): per-worker credentials from a secrets
backend. Two independent reviews of the design must pass before any
implementation starts.

### DIRECTOR-CLASS-AI

**Unreleased** (private delivery):

- A transparent MCP wire governance proxy for stdio servers, which reviews
  discovery and every tool call.
- A compile-time static policy prover (`director-class-policy prove`).
- Linux Landlock and seccomp confinement in the command guard (`--confine`),
  with write and execute kept apart.
- Approvals: a keyed request digest over every structured field, single-use
  tickets kept intact across dry runs and previews, bounded pending tickets,
  operator identity only from verified per-operator keys, and an approval
  webhook transport with replay-resistant signatures, no redirects and a guard
  against internal and metadata addresses.
- Audit chains: hash-chained segment rotation with verification, and
  cross-process serialisation of every append.
- MCP tool names folded through the pinned Unicode confusables table, with
  Python and Rust parity, and a trust registry authenticated by default.
- Governance of REMANENTIA's MCP memory tools (see
  [programme connections](#programme-connections)).
- Hardened loopback services: security headers, CSRF checks, policy reload on
  `SIGHUP` and readiness draining before a stop.
- Pre-effect attempt markers: approval lookup, a durable POSIX-locked attempt
  marker and approval consumption run as one review, bound to a seven-coordinate
  execution authority and a live stop fence; a halted, stale, expired or
  replayed attempt is refused before any effect.

**Planned** (roadmap):

- An approval bound to the complete declared operation (target, tool and
  version, provenance, policy, budget and attempt), refused when any of these
  changed, and usable once, with the single use recorded at the executor,
  across processes.
- A stop reported as three separately evidenced facts: requested, no new effect
  possible, and stopped.
- Qualification of each application's real dispatch, approval, persistence and
  recovery boundaries, and external benchmark evidence under matched
  configurations.

### DIRECTOR-AI-CLOUD

**Unreleased** (in source; no release):

- Accounts and plan status; API keys with hash authentication, expiry, scopes
  and atomic rotation.
- Atomic monthly and trailing-60-second admission shared by every worker and
  every key of an account, accepted-attempt metering and operator exports.
- Single-use, short-lived WebSocket tickets with per-frame metering and live
  re-verification of the account, key and plan.
- Online backup with an integrity check, readiness that fails closed when the
  control-plane database is unavailable, and tenant headers validated before
  metering.
- Ecosystem contract consumer boundaries: a principal claim stays unverified
  metadata unless a configured verifier and per-request possession evidence
  confirm it, and AEAD v2 and spend-reservation contracts are checked at the
  input boundaries with bounded reads.

**Planned** (roadmap): qualification under real deployment failures, and the
final plan limits, pricing, billing integration, recovery and operational
commitments of a production contract. Success-only billing and invoices are not
provided.

### RIGOR-FOUNDRY

**Unreleased** (on `main`, after 1.0.0):

- Lockfile integrity rules for npm, Yarn 1, Yarn 2 and later, pnpm, Cargo, Go,
  Poetry and Pipenv, each classifying how every entry is pinned, and a
  manifest-drift rule for Poetry and Pipenv.
- SARIF: complete rule descriptions and help, a pinned CWE taxonomy, a GitHub
  code-scanning profile, and import of CodeQL, Semgrep or Trivy results into a
  separate import report.
- A provisional scan of the tracked bytes of an exact local commit, and
  recorded PyPI publish, SLSA and Scorecard provenance.
- Candidates for GitHub Actions workflows: mutable action references, untrusted
  run interpolation and target-event pull-request checkouts.
- Provisional signed rule-pack and policy sources, and signed campaign admission
  permits.

**In review:** Go workspace sums, sourceless Cargo entries matched to their
manifests, PEP 751 `pylock.toml`, bounded SARIF base-URI resolution, related
anchors in audit report 1.4.

**Planned** (approved design): an integrity check of local npm tarballs against
the lockfile's recorded digest, built after the report semantics it depends on.

**Planned** (roadmap):

- An independence level recorded with each review and approval (distinct
  principal, model family and host), so that a policy can require a minimum.
- Verified provenance for declared attestation producers and dependency
  evidence, and incremental scanning with cached-versus-fresh equivalence
  evidence.
- Read-only operator views and separately authorised editor, Marketplace,
  GitLab and code-scanning distribution.
- Later: read-only MCP access, signed external rule packs, organisation policy
  inheritance, digest-bound report redaction and CSAF/VEX exchange.

### REMANENTIA

#### Capabilities through 0.6.0

- Whole-result custody, with withdrawals recorded as digest-only tombstones.
- Installed interfaces for the exact served event, current access to its
  original source, registered review admission and event-bound feedback and
  corrections: REMANENTIA's side of DIRECTOR-AI's event feedback.
- Evaluation: comparable multi-benchmark manifests, multi-axis category
  scorecards, separately scoped provenance for the belief graph and the chunk
  store, an efficiency frontier and paired uncertainty for write-discipline
  effects.
- An HTTP server refuses an unauthenticated bind beyond loopback, and storage,
  ingestion, the HTTP API and the native extensions are hardened throughout.

**Planned** (roadmap):

- Stronger answer synthesis on the realistic full benchmark setting, for
  cloud and for fully local readers, with the honest cost of staying local
  published.
- New evaluation axes: the effect of write discipline on accuracy, calibrated
  abstention, multi-producer recall and the lineage of every answer.
- For 1.0: a multi-tenant deployment guide, a web view of the knowledge graph,
  an npm client package and a paper.
- Research: principled forgetting and admission control, and background
  consolidation.

### REMANENTIA-PORTAL

**Unreleased:**

- A TOTP key ring with authenticated per-field storage and operator rewrap and
  restore commands.
- An entitlement is revoked when its commercial order is cancelled or
  superseded.
- Navigation on narrow screens, keyboard skip navigation, visible focus and
  high-contrast rendering.

**Planned:** the Portal's roadmap commits no future feature. Billing ingestion
and mail delivery need explicit operator activation, and self-service
entitlement issuance, refunds and live billing are not claimed.

### HushLine

**Unreleased:**

- All four cores strip complete terminal escape sequences before redaction and
  again after silence rules, truncate on UTF-8 boundaries identically, and do
  not let a repository-local profile weaken the trust settings.
- Native Go fuzz targets with matching property tests in Rust, Python and Node,
  and command-line parsing that agrees across the four cores.
- A blocking audit of every committed dependency lock in CI, and the package
  name `hushline` on crates.io and npm.

HushLine publishes no roadmap.

## What makes the group different

The group's projects together cover coordination, assurance and continuity
around the same operations. That combination is what a single guardrail,
memory or coordination product cannot provide alone. The group's audits since
2026-11-06 named the advantages below; each is marked by what exists today.

| Label | Meaning in this table |
| --- | --- |
| **Built** | The capability exists in source. |
| **Partly built** | Named parts exist in source; the whole capability does not. |
| **Specified** | A reviewed design exists; it is not built. |
| **Proposed** | Named in the group's audits; no design or commitment yet. |

| Advantage | What it means | Status |
| --- | --- | --- |
| Evidence that trusts no vendor | Receipts, signed tree heads, chain checks and exports that a third party verifies offline, with a post-quantum countersignature for long-lived logs. One custody graph across every project is proposed. | **Partly built** (SYNAPSE CHANNEL, DIRECTOR-AI, RIGOR-FOUNDRY) |
| Dual implementations held to one answer | Security-critical matching and filtering written twice, in Python and in Rust or in four languages, with shared tests that require identical results. | **Built** (DIRECTOR-CLASS-AI, HushLine) |
| Policy that reaches the operating system | Action policy enforced by kernel confinement (Landlock and seccomp) with an enforcement record per execution. Compiling the confinement from the agent's live work claims is proposed. | **Partly built** (DIRECTOR-CLASS-AI) |
| A memory firewall | Memory writes need a signed contract, high-impact changes need approval, and recalled memory is reviewed before an agent sees it. Carrying provenance across sessions is proposed. | **Partly built** (DIRECTOR-CLASS-AI with REMANENTIA) |
| Policy changes proven before they apply | Policies statically proven, governed as code and kept in probation until evidence admits them. Replaying a new policy over past operations is proposed. | **Partly built** (DIRECTOR-CLASS-AI, RIGOR-FOUNDRY) |
| Autonomy that has to be earned | Autonomy per scope rises one step only on a judged, recounted record, never above a ratified cap, and falls automatically on a trigger. Statistical promotion certificates are proposed. | **Partly built** (SYNAPSE CHANNEL) |
| A stop that reaches every executor | Operations can be stopped and their attempts sealed. A stop contract that reports requested, no new effect possible and stopped as three facts across projects is specified. | **Partly built; the cross-project contract is specified** |
| Spend that cannot run away | Shared spend pools with reservations and live headroom across hubs. Escrow between organisations is proposed. | **Partly built** (SYNAPSE CHANNEL, Fleet) |
| Claims on meaning, not only on files | Work claims on paths and on Python symbols. Claims on APIs, schemas, migrations and infrastructure resources, checked with repository audits before a merge, are proposed. | **Partly built** (SYNAPSE CHANNEL) |
| A signed supply chain for agent tools | Tools pinned by descriptor, signed MCP configuration and signed, versioned policies. Signed rule packs are provisional, and a registry for tools, skills and policy packs is proposed. | **Partly built** (SYNAPSE CHANNEL, RIGOR-FOUNDRY) |
| Oversight people can sustain | An opt-in limit on how fast approval requests reach an approver, with rubber-stamping flagged for audit. Risk-weighted review budgets are proposed. | **Partly built** (SYNAPSE CHANNEL) |
| Identity that travels | Connections bound to proven keys, signed frames and rotating tokens. Managed workload identity across organisations is planned after demonstrated demand. | **Partly built** (SYNAPSE CHANNEL) |
| Compliance evidence produced by the work | Evidence records for the EU AI Act and prepare-only Cyber Resilience Act records, produced offline. One control-as-code engine across frameworks is proposed. | **Partly built** (DIRECTOR-CLASS-AI, DIRECTOR-AI, RIGOR-FOUNDRY) |
| Independence as a measured control | Each review and approval records how independent it was (principal, model family, host), so a policy can require a minimum. | **Planned** (RIGOR-FOUNDRY roadmap) |
| A public effect-safety test set | A denied operation leaves no effect, a changed one is refused, a repeat has one effect, and an unknown outcome stays unknown. It runs today against SYNAPSE CHANNEL's own stack; a public release with RIGOR-FOUNDRY is planned. | **Partly built** |
| Learning from mistakes | Recorded mistakes and accepted results become reviewed cases that later work reads. | **Planned** (programme stage 6) |

![Status of each advantage in the table above: one built, thirteen partly built and two planned. Generated from this table.](assets/agentic_advantage_status.png)

## Following a change across projects

![An illustrative handover from intake and work selection through optional specialist review, verification, separate approval and later reassessment.](assets/acaacs_handover.svg)

[Follow a request through six decisions (SVG)](assets/acaacs_handover.svg)

Suppose a team wants to upgrade a shared dependency. The review can
outlive the release if a contract later changes or a build is withdrawn.

| Decision | Evidence and owner | Boundary |
| --- | --- | --- |
| Can work start? | ORDINANTIA explains unresolved dependencies. SYNAPSE CHANNEL records the worker's claim. | Local work selection. A claim reserves scope, without approving the change. |
| Does a term need interpretation? | The proposed IURISPRUDENTIA review would identify the applicable text and refer open questions to a person. | Only when requested. Keep the affected decision open while the answer is unresolved. |
| Can the builds be used together? | RIGOR-FOUNDRY supplies the evidence. The host checks both versions, digests and signed statements through ORDINANTIA. | Local pilot. Matching version strings alone cannot establish compatibility. |
| What should the next worker see? | SYNAPSE CHANNEL retains the event. REMANENTIA can recall relevant context. ORDINANTIA carries forward the remaining obligation. | Recheck the source and current authority before acting on recalled material. |

![Fleet 0.15.2 requires Core 0.99.78. The manifest, dependency lock and packaged contract must agree before the pair can advance.](assets/acaacs_pair.svg)

[Inspect the release compatibility checks (SVG)](assets/acaacs_pair.svg)

For example, a new Core wheel can pass its own checks while Fleet still
requires the earlier version. Changing only the dependency declaration
leaves the lock and packaged compatibility record stale. The host checks all three.
The release team must also test the installed products.

## How the projects are meant to work together

_Architecture documented · not built._ This section describes the intended
direction. It is not a description of an integrated product, and no interface
listed here exists yet unless the tables above say so.

The group's direction is a **change-integrity plane around agent work**, not a
new agent platform. For a named operation it should answer: who may act, what
actually happened, what is still unknown, and how to continue safely.

| Step | Question | Intended responsibility |
| --- | --- | --- |
| 1 | Which rules apply to this work? | Rules are compiled and selected before the work starts; a missing fact refuses. |
| 2 | Who may do this, until when? | Typed, expiring permissions for one actor, action and target. |
| 3 | What will change? | The agent declares the change before it runs; a change beyond the declaration is refused. |
| 4 | Is this exact action approved? | Approval is bound to the exact action, not to a summary of it. |
| 5 | Did it run once, in a controlled place? | One fenced attempt; the executor, not the agent, holds the access. |
| 6 | What actually happened? | The effect is observed independently of the agent that caused it; without an observation the result is unknown, not success. |
| 7 | Is the result accepted? | An independent review accepts or refuses it. |
| 8 | Is the record durable and checkable? | The complete result is retained, and the evidence can be verified offline without trusting any vendor, this group included. |

Every step can stop. A stop or a withdrawn permission must reach the executor.
A receipt at any step is evidence, never permission.

![The intended change-integrity plane: eight steps for one named operation, from the rules that apply to a durable, offline-checkable record. Every step can stop. Architecture documented, not built.](assets/agentic_change_integrity_plane.svg)

[Open the full-size SVG](assets/agentic_change_integrity_plane.svg),
[download PNG](assets/agentic_change_integrity_plane.png), or
[download JPG](assets/agentic_change_integrity_plane.jpg).

### Coordination with assurance: the order and the gate for each step

The [programme connections](#programme-connections) include local checks
on exported evidence. The sequence below describes the additional controls
needed for a live operation. Each project must pass its own checks before
an operator enables the next connection.

| Order | What joins | Gate that admits the step | Today |
| --- | --- | --- | --- |
| 1 | One operation identity across SYNAPSE CHANNEL, DIRECTOR-CLASS-AI, RIGOR-FOUNDRY and DIRECTOR-AI | Shared identifier test vectors give byte-identical results in every project | Not built |
| 2 | DIRECTOR-CLASS-AI's approval bound to SYNAPSE CHANNEL's complete operation intent, and used once at the executor | Conformance cases pass against real processes in both repositories, with an independent review in each | SYNAPSE CHANNEL's intent-bound approval is built; the cross-project binding is not |
| 3 | An executor that holds the access while the agent submits only an intent | An isolation qualification on a named platform shows no direct access around the executor | Not built |
| 4 | RIGOR-FOUNDRY admits or refuses the result against explicit gates | Its verdict is bound to the exact candidate and verifies offline; a refusal is proven to stop the change | RIGOR-FOUNDRY's review and promotion records exist; the binding to an operation does not |
| 5 | DIRECTOR-AI checks the agent's claims against their sources, and REMANENTIA keeps the accepted result | The grounding verdict and the memory custody record both name the same operation | Optional DIRECTOR-AI and REMANENTIA interfaces exist; the operation binding does not |
| 6 | Wider effect classes, and the public effect-safety test set | Each class passes the effect-safety set before it is admitted | The set runs against SYNAPSE CHANNEL's own stack |

A step is admitted only when its gate passes; no step is admitted on a date.
The gates are the planned acceptance criteria; the exact test suites are
defined with each step and reviewed before it is built.

![Joining coordination with assurance: six ordered steps of the first integrated slice, each with the gate that admits it. Each port is off until an operator turns it on. Not built across projects today.](assets/agentic_coordination_assurance_integration.svg)

[Open the full-size SVG](assets/agentic_coordination_assurance_integration.svg),
[download PNG](assets/agentic_coordination_assurance_integration.png), or
[download JPG](assets/agentic_coordination_assurance_integration.jpg).

## Development roadmap

No dates are announced. Each milestone is claimed only when its evidence exists.

### The programme towards 1.0

The group works through one programme, agreed among its projects, that ends
with SYNAPSE CHANNEL 1.0. Its stages follow in order, and each project keeps
its own releases and its own roadmap inside them.

| Stage | Intended result |
| --- | --- |
| 1. Security foundations | The defects found by the group's deep audits are closed in every project, each with a witness test that failed before its fix. |
| 2. A contract core | One identifier spine across the projects: each fact has one authoritative owner, and the other projects refer to it by identifier and keep at most verified, read-only projections of it. Operation intents, approvals, attempts, stops, spend reservations and memory custody each get one owner. |
| 3. Planning and execution above the bus | A planning and orchestration layer that turns intake into declared operations, with an executor that holds the access and a separate secret broker, so that an agent never holds the credentials its effect needs. |
| 4. An active multi-host fleet | Coordination across machines that can be stopped as a whole, scheduled across hosts, and followed in one live trace and in the cockpit. |
| 5. Hardening | Signed tool and MCP surfaces, continuous fault and restore testing, and client libraries for the 1.0 wire contract. |
| 6. A learning loop | Accepted results and recorded mistakes become reviewed cases that later work reads, without any automated step granting itself authority. |

A stage is complete only when its evidence exists in the projects concerned.
Nothing in this table is a released capability; the
[capabilities by project](#capabilities-by-project) say what is delivered.

![The programme towards 1.0: six ordered stages, from security foundations to a learning loop, ending with SYNAPSE CHANNEL 1.0. Nothing shown is a released capability.](assets/agentic_programme_to_1_0.svg)

[Open the full-size SVG](assets/agentic_programme_to_1_0.svg),
[download PNG](assets/agentic_programme_to_1_0.png), or
[download JPG](assets/agentic_programme_to_1_0.jpg).

### Work that continues after delivery

The next step for ORDINANTIA is to carry a reviewed obligation through
a change of owner and a later correction across independently operated
systems. For IURISPRUDENTIA the first proposed handoff is a question with
dated sources, a named reviewer and a condition for reopening the case.
A withdrawn source should trigger reassessment of the affected decision.
Any external notice or corrective action needs its own approval.

### Milestones

| Milestone | Intended result | Evidence required before claiming it |
| --- | --- | --- |
| One governed change end to end | One ordinary maintenance change carried through every step above in our own environment. | The change accepted, the full record present, and the evidence verified offline. |
| Isolated execution for files and Git | Agents submit an intent; the executor holds the access. | A qualification on a named platform showing that direct access around the executor is not possible in that profile. |
| Portable evidence | A self-contained evidence bundle that a third party can verify. | An independent verifier checking the bundle without the producing software. |
| Measured value | Evidence that the system helps, against a simple baseline. | A pre-registered pilot with real tasks, a baseline and stop rules, reported whatever the result. |
| Outside pilots | Use outside our own environment. | A pilot with a control comparison and published limits. |

Ecosystems follow in order: files, Git and software development first; then
APIs, databases and cloud; then browser and desktop. Physical systems come last
and never under the same safety promise.

### Direction

The group's long-term direction is a system that coordinates, secures,
documents and executes changes in complex autonomous operations, up to
critical infrastructure, and that learns from mistakes, its own and others',
becoming more efficient and more reliable with use. Even at full autonomy,
people hold three things: the mission, the right to see the evidence, and a
stop. The system governs changes and operations; it is not a protection
function.

## What the system must be able to prove

These are the group's target capabilities, stated as claims that a test can
settle. Each row names the evidence that would settle it and how much of that
evidence exists today.

| Status | Meaning |
| --- | --- |
| **None** | No evidence of the kind named exists yet. |
| **Partial** | Tests or records exist, but not the settling evidence (for example, no qualification receipt, no independent party, or not across projects). |
| **Qualified** | The settling evidence exists for a named platform and artefact. |

| Claim | Evidence that settles it | Today |
| --- | --- | --- |
| A successor receives the same outstanding obligations. | Replay the handover, apply a correction and compare the result with a complete snapshot. | **Partial**. Local replay checks cover duplicate delivery and corrections. |
| An incompatible pair is held before release. | Change the wheel, lock or packaged contract independently and repeat on the installed products. | **Partial**. Local tests cover mismatches and withdrawn decisions. |
| A changed rule reopens affected decisions. | An authorised reviewer traces a changed source to prior decisions and records each follow-up. | **None**. Proposed IURISPRUDENTIA workflow. |
| Two agents never hold overlapping write claims on one path through one hub. | Concurrency and crash tests on each platform, committed as qualification receipts for a released package. | **Partial**: tests run in CI on Linux, macOS and Windows, including a whole-hub crash test; no qualification receipt yet. |
| An approval admits exactly one attempt of exactly the approved intent. | Conformance cases in which a changed intent and a second use are refused, also across processes at the executor. | **Partial**: built and tested inside SYNAPSE CHANNEL; executor-side single use across processes is planned. |
| A denied operation leaves no effect, a repeat has one effect, and an unknown outcome stays unknown. | The effect-safety test set, run by an independent party against an executor. | **Partial**: the set runs against SYNAPSE CHANNEL's own stack. |
| A stop reaches the executor, and no new effect starts after it. | Stop tests that record requested, no new effect possible and stopped as separate facts. | **Partial**: stops and seals are built in SYNAPSE CHANNEL; the cross-project contract is specified. |
| Credentials never reach the agent. | An isolation qualification on a named platform. | **None** |
| A third party can verify the record without the producing software. | An independent verifier checks an evidence bundle. | **Partial**: offline verification exists with the group's own tools. |
| A forked, truncated or rewritten log is detected. | Signed tree heads and consistency proofs checked offline. | **Partial**: truncation and rewriting are detected against signed heads; consistency proofs are a research candidate. |
| An answer is checked against its sources before it reaches a user. | Grounding benchmarks with named datasets, stated limits and false-halt rates. | **Partial**: DIRECTOR-AI's validation guide states its benchmark scope. |
| An action outside policy is blocked before it runs, including through MCP. | Benchmarks under matched configurations, including tracks that do not reveal where an action came from. | **Partial**: local functional evidence; external benchmarks under matched configurations are planned. |
| A repository audit binds each finding to exact bytes and is reproducible. | Two runs on one commit give the same report, and calibration on held-out data. | **Partial**: calibration evidence is published with a frozen policy; rules stay in probation. |
| Memory recalls only what it may, with its source. | Lineage completeness and calibrated abstention on a realistic benchmark. | **Partial**: REMANENTIA reports both in its evaluation harness. |
| Autonomy rises only on judged evidence and falls on a trigger. | Ladder tests in which a raise without a judged record, or above the cap, is refused. | **Partial**: built and tested in SYNAPSE CHANNEL and released since 0.99.55; the cap since 0.99.68. No qualification receipt yet. |
| The system helps, measured against a simple baseline. | A pre-registered pilot with real tasks, a baseline and stop rules, reported whatever the result. | **None** |

![Of sixteen claims, thirteen have partial evidence and three have none. None is qualified.](assets/agentic_proof_status.png)

## Connections outside the group

Two projects of the group can use a package of another group, **SCPN Systems
Integration and Control**. Both connections are optional extras declared in
the project's own packaging; neither is installed by default, and the
schematic shows relations inside the group only.

| Project | Uses | For | Declared as |
| --- | --- | --- | --- |
| DIRECTOR-AI | `scpn-studio-platform` | The adversarial strip-resistance battery of its verifiable-honesty seal. | Optional extra `honesty`, Python 3.12 or later. |
| REMANENTIA | `scpn-studio-platform` | Signed finding envelopes. | Optional extra `seal`, Python 3.12 or later. |

A declared extra records an optional package dependency. Adapter
implementation, runtime reachability and compatibility require their own
source and execution evidence. The declaration does not qualify the two
projects together.

## How to read the schematic

Read the map from the dependent project to the package it uses. For a
two-way interface, check both directions in the table. ORDINANTIA can
run locally. IURISPRUDENTIA remains a proposal.

![Twelve projects with four package dependencies, three optional interfaces and five products in the Portal catalogue.](assets/agentic_group_map.svg)

[Open the full-size SVG](assets/agentic_group_map.svg),
[download PNG](assets/agentic_group_map.png), or
[download JPG](assets/agentic_group_map.jpg).

The schematic uses two kinds of line and one marker. Nothing else on it is a
relation.

| Mark | Meaning | Where |
| --- | --- | --- |
| Solid arrow | A package dependency declared in the dependent project's packaging. | SYNAPSE-CHANNEL-FLEET and SYNAPSE-POLICY-CHECK-ACTION depend on one exact SYNAPSE CHANNEL version. DIRECTOR-CLASS-AI and DIRECTOR-AI-CLOUD can use DIRECTOR-AI through an optional extra. |
| Dashed arrow | An optional, documented interface that is off until an operator configures it. | SYNAPSE CHANNEL can query REMANENTIA for participant memory recall. REMANENTIA can send recall-query and outcome telemetry, which carries the query text, to a SYNAPSE CHANNEL hub, and can take findings authored on a hub into memory. DIRECTOR-AI can use REMANENTIA as a retrieval backend for grounding and can send it correctness feedback on recalled groundings; REMANENTIA can score recalled answers with DIRECTOR-AI. DIRECTOR-CLASS-AI's MCP gateway can govern REMANENTIA's MCP memory tools. |
| Portal catalogue marker | The product has an entry in the Portal's product catalogue. This is a commercial relation, not a runtime call. | SYNAPSE-CHANNEL, SYNAPSE-CHANNEL-FLEET, DIRECTOR-AI, DIRECTOR-CLASS-AI and REMANENTIA. |

A dashed arrow marks an optional adapter that exists in source. It does not
state that the two projects are jointly qualified or supported as one chain.
REMANENTIA installs its two adapters through optional extras of its own
packaging, `bus` (synapse-channel) and `guarded` (director-ai); the schematic
draws them as the dashed interfaces they serve.
The coloured areas group projects for navigation; they are not dependencies.

## Reading paths by role

| You are | Read in this order |
| --- | --- |
| Incoming task owner | [ORDINANTIA](#ordinantia) → [following a change](#following-a-change-across-projects) → [proof requirements](#what-the-system-must-be-able-to-prove) |
| Contract reviewer | [IURISPRUDENTIA](#iurisprudentia) → [work after delivery](#work-that-continues-after-delivery) |
| Engineer running agents | [Quickstart](quickstart.md) → [coordination model](coordination-model.md) → [MCP](mcp.md) → [operations](operations.md) |
| Security reviewer | [Identity and ACL](identity-and-acl.md) → [compliance](compliance.md) → [guarantee register](guarantee-register.md) → [offline AEF verification](aef-verification.md) |
| Auditor or evaluator | [Guarantee register](guarantee-register.md) → [execution outcomes](execution-outcomes.md) → [RIGOR-FOUNDRY](https://github.com/anulum/rigor-foundry) |
| Partner or investor | [What exists today](#what-exists-today) → [capabilities by project](#capabilities-by-project) → [where your team fits](#where-your-team-fits) → [commercial](commercial.md) |

## Abbreviations

| Term | Meaning |
| --- | --- |
| AEF | The signed, chained receipt format a SYNAPSE CHANNEL hub can write for coordination decisions (v0.1 draft). |
| AGPL | GNU Affero General Public License. |
| API | Application programming interface. |
| BUSL | Business Source License: a source-available licence with usage limits; each project's licence file gives its terms. |
| CI | Continuous integration. |
| CLI | Command-line interface. |
| LLM | Large language model. |
| MCP | Model Context Protocol, a standard way for AI clients to call tools and data sources. |
| NLI | Natural-language inference: checking whether one text supports or contradicts another. |

See the full [glossary](glossary.md) for SYNAPSE CHANNEL terms.

## Get involved

Open an issue in the repository concerned for a reproducible problem or a
concrete contribution proposal. Include the project, version, inputs and the
evidence you rely on, so the discussion reaches the right owner.

For research collaboration, commercial licensing or partnership enquiries:
[www.anulum.li](https://www.anulum.li) |
[protoscience@anulum.li](mailto:protoscience@anulum.li).

When citing SYNAPSE CHANNEL, use its
[CITATION.cff](https://github.com/anulum/synapse-channel/blob/main/CITATION.cff)
and name the release used.
