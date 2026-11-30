<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — coordination settlement contract
-->

# Coordination Settlement Contract

`synapse_channel.core.coordination_settlement` implements durable,
attempt-scoped admission, custody, fail-closed disqualification, and capacity
accounting directly over `EventStore`.

## Observation Disposition Table

Effect decides first, then result. The seven valid `(effect, result)` pairs
split cleanly into one positive disposition, three contradictions, and three
suspensions:

| Effect | Result | Disposition | Capacity Bucket |
| --- | --- | --- | --- |
| `observed` | `verified` | `positive` | reserved closing observation, then shared pool |
| `observed` | `not_verified` | `contradiction` | reserved first contradiction, then shared pool |
| `observed` | `not_checked` | `suspension` | shared pool |
| `absent` | `not_verified` | `contradiction` | reserved first contradiction, then shared pool |
| `absent` | `not_checked` | `contradiction` | reserved first contradiction, then shared pool |
| `unknown` | `not_verified` | `suspension` | shared pool |
| `unknown` | `not_checked` | `suspension` | shared pool |

`verified` paired with `absent` or `unknown` is rejected.

## Bounded Capacity (`32 + 10·A = 72`)

Each operation keeps a shared pool of `32` general rows plus `10` writer-bound
reserved rows per opened attempt up to `4` attempts (`72` rows total):

1. Stop seal (`operation-seal`)
2. Stop closing read-back (`operation-seal`)
3. Executor terminal outcome (attempt executor)
4. Closing observation (non-actor `operation-evidence`)
5. First contradiction (non-actor `operation-evidence`)
6. First admission verdict (non-actor `operation-admit`)
7. One correction verdict (non-actor `operation-admit`)
8. Retained custody row (non-actor `operation-custody`)
9. Custody withdrawal row (non-actor `operation-custody`)
10. Shared fail-closed slot (hub `capacity_refusal` or non-actor `operation-admit` `policy_invalidated`)

Attempting to open a fifth attempt is refused with `capacity_exhausted` before
journalling.

## Compare-and-Append Admission, Custody, and Fail-Closed Rules

- **Compare-and-append admission (`operation_admission`):** requires an
  authenticated non-actor holding `operation-admit`. The write atomically checks
  the latest observation sequence, current governing parent generation, and
  current admission head. At most one correction row per attempt is allowed.
- **Exact-digest custody (`operation_custody`):** requires an authenticated
  non-actor holding `operation-custody`. Retention binds the exact SHA-256
  digest of the attempt's current `admitted` row under unique scope
  `<operation_id>:<attempt_id>`. Exact retries return the kept row without
  duplication.
- **Shared fail-closed slot (`operation_fail_closed`):** one durable slot per
  attempt shared between hub `capacity_refusal` and retroactive
  `policy_invalidated`. Policy invalidation requires an authenticated non-actor
  holding `operation-admit`, the exact admitted row digest, and a governing
  generation strictly later than the admission's parent generation; it works
  even after the attempt's one correction slot is spent. First writer wins; a
  subsequent valid caller receives the kept record without appending a second
  row.
- **Replay-derived eligibility:** an attempt is settlement-eligible if and only
  if its current admission is `admitted`, no fail-closed record exists, no
  contradiction occurred after the admission's observation sequence (durable
  through later restores), its latest observation is `positive` (suspensions
  suspend until a later `positive` observation), and its latest custody is
  `retained` and bound to that exact admission digest. An ordinary parent
  generation advance alone preserves eligibility.
