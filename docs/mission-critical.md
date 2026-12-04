<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — mission-critical workflows
-->

# Mission-critical workflows

**Mission-critical coordination for AI agent fleets.**

For complex, specialised systems where a wrong agent action is expensive.
SYNAPSE CHANNEL has consequential steps claimed before they happen, approved by
an authorised operator when policy requires it, recorded in an append-only
journal, and reconstructable afterwards — local-first, on infrastructure you
control.

## What "mission-critical" means here

It does not mean uptime. It means work where a wrong, unauthorised or
unexplainable agent action costs a great deal. Examples:

- a broken release;
- a changed production configuration;
- a wasted fabrication or instrument run;
- a corrupted dataset;
- a review finding;
- a lost week of a team's work.

In that kind of work, four questions matter as much as whether the agent
finished:

1. **Was the step allowed, and by whom?**
2. **Could it overlap with another agent or person acting on the same thing?**
3. **Can you show afterwards what happened, in what order and why**, without
   relying on the agent's own account?
4. **Does the work survive a crash, a restart or a lost message?**

SYNAPSE CHANNEL is built around these four questions.

## Who it is for

Teams that run AI agents against specialised, complex systems:

| Field | The expensive mistake | What SYNAPSE CHANNEL contributes |
|---|---|---|
| Regulated software delivery | an unreviewed change reaching a release; missing traceability | claims on paths, operator approvals, receipts, a journal export for your review process |
| Platform and infrastructure operations | an agent changing live configuration at the wrong time, or two at once | lease-held locks, fencing epochs, the operations catalogue with qualification and admission, the strict `--secure` preset |
| Hardware and electronics engineering | long toolchain runs clobbered or repeated; scarce boards or licences double-booked | claims on shared resources, serialised side effects, wake relay |
| Research laboratories and instrument automation | irreproducible runs; one instrument driven by two agents | admission gates, evidence bundles, offline evidence verification |
| Large multi-vendor agent fleets across many repositories | agents from different vendors overwriting each other's work; lost hand-offs | one hub as the source of truth, delivery receipts and recovery, the cockpit |

## Five properties, and where to check each one

Every row links to the page that documents the shipped behaviour and its
limits.

| Property | What it means | Documented in |
|---|---|---|
| **Contain** | Authority over files and resources is declared before it is used. The hub refuses a second overlapping live claim; covered provider hooks and the staged Git gate enforce that authority on their documented mutation surfaces. | [Coordination model](coordination-model.md), [Git-native claims](git-claims.md), [provider mutation claim hooks](claim-guard-hooks.md), [team-secure fencing](team-secure.md) |
| **Authorise** | Consequential operations wait for an operator whose role grants the approval, when policy requires it. An opt-in approval-load policy bounds request rates and flags very fast decisions for audit. A hub configured for two-person approval applies a cross-hub relay only when a second, distinct verified operator submits it. | [Operations catalogue](operations.md), [policy engine](policy-engine.md), [narrow-waist contracts](narrow-waist-contracts.md), [CLI reference](cli.md) |
| **Evidence** | Coordination is recorded in an append-only journal that can be exported, replayed to an earlier state, traced causally and checked offline. | [Exporting the journal](export.md), [verifying evidence offline](aef-verification.md), [retained-log records](compliance.md), [verdicts and corrections](verdicts.md), [cockpit](cockpit.md) |
| **Continue** | Delivery is receipted, recoverable and dead-lettered rather than silently lost; agents wake on messages instead of polling. | [Delivery recovery](delivery-journal-recovery.md), [delivery matrix](delivery-matrix.md), [wake relay](wake-relay.md) |
| **Operate** | Operators see and steer the fleet, and every capability's maturity is published. | [Cockpit](cockpit.md), [observability](observability.md), [secure mode](secure-mode.md), [guarantee register](guarantee-register.md) |

## The strict preset

`synapse hub --secure` composes the [team-secure](team-secure.md) trust profile
and the [paranoid](paranoid-mode.md) exposed-hub profile, adds bounded
per-agent and per-host limits, and prints a consolidated report of the controls
it selected. Start there for a shared hub. Governance surfaces such as receipts,
policy and routing are advisory by default and enforcing where the operator
configures them.

## What SYNAPSE CHANNEL does not claim

- **One hub, one machine.** There is no built-in failover cluster. Continuity
  comes from the journal, receipts, recovery and backups, not from clustering.
- **Agents are trusted, not contained.** The WASM sandbox applies to tools run
  inside it; the hub is not a containment boundary for hostile agents.
- **No certification.** SYNAPSE CHANNEL does not claim conformity with any
  safety, security or regulatory standard. It produces records that your own
  process can review.
- **Maturity is published per capability.** The
  [guarantee register](guarantee-register.md) shows the last stage each listed
  capability has reached, from *described* to *released*, and a pre-commit check
  keeps that table current.

## When you do not need it

If a wrong agent action costs you little — a one-off prototype, a single agent,
a throwaway script — you do not need this layer. See
[when it is overkill](use-cases.md#when-it-is-overkill).

## Where to go next

- [Why SYNAPSE CHANNEL](why-synapse.md): the five-minute overview.
- [Quick start](quickstart.md): run the self-contained demo.
- [How it compares](comparison.md): the layers next to it.
