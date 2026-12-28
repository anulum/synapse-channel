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

An attempt that ran and was observed is not yet settled. Somebody who took no part
in it has to judge its evidence, and somebody has to keep its result. The hub
records both, under the authenticated name of each, and says from its journal
whether the attempt is **eligible**: judged, kept, and contradicted by nothing.

The rules are in `synapse_channel.core.coordination_settlement`. They read the
journal and decide; the hub alone writes.

## Four messages

| Request | Grant on the task | Row in the journal | Command |
| --- | --- | --- | --- |
| `operation_admission` | `operation-admit` | `operation_admission` | `synapse operation admit` |
| `operation_custody` | `operation-custody` | `operation_custody`, `retained` | `synapse operation retain` |
| `operation_custody_withdrawal` | `operation-custody` | `operation_custody`, `withdrawn` | `synapse operation withdraw` |
| `operation_settlement` | `operation-read`, `operation-evidence` or `operation-seal` | none | `synapse operation settlement` |

The hub answers all four with `operation_settlement_result`. The
[protocol page](protocol.md) lists the fields of the requests and of the answer.

The three writing requests follow the same rules:

- A credential of the caller proves its name: the connect token names the seat, or
  the registration is signed by a key that the operator enrolled for the name.
  Otherwise the answer is `unauthenticated`. A shared token admits any name, so an
  executor that holds it could settle its own attempt as somebody else. A token or a
  key that names several seats still lets its holder act as each of them. Give every
  seat its own, for example with
  `synapse token-set new tokens.json --id judge --agents ADM/reviewer --secret-out judge.token`.
- The caller is no actor of the operation: neither its declarer nor the executor of
  one of its attempts (`actor_forbidden`).
- The hub checks the grant itself, also without `--require-acl`. Without an access
  file nobody holds it (`not_authorised`).
- The fields of a request are a closed set. Another field is `invalid_request`, so
  nobody can state that the caller is authenticated or which intent was judged.
- The hub commits the row and the stored answer together. The same request with the
  same `idem_key` returns that answer. **A refusal writes no row, spends no capacity
  and is not stored:** the same request is decided again when it comes again.

## What the hub does not check

An admission names two documents by their SHA-256: the evidence bundle that was
judged and the signed statement of the judge. **The hub opens neither.** It cannot
say that they exist, that a signature in them is valid or that the judgement is
sound. It says who gave the two digests, when, and about which state of the attempt.
Whoever relies on an admission gets both documents and checks them, for the bundle
with `synapse bundle verify`.

`evidence_bundle_sha256` is the `bundle_digest` of the
[evidence bundle](evidence-bundle.md#the-digest-of-a-bundle): SHA-256 of the RFC 8785 bytes of the document
without its members `signature` and `anchor_refs`. It is not the digest of the file.
`statement_sha256` is the SHA-256 of the RFC 8785 bytes of the whole signed envelope.

The bundle of an attempt is exported at the level `full` with the scope
`attempt:<operation_id>:<attempt_id>`, so a reader can refuse a bundle that was made
for another attempt. The scope is a label: the reader still finds both identifiers in
the rows themselves.

The hub does not compare what the executor says with what the observer saw. An attempt
that ended as `not_started` or `confirmed_failed`, or that was sealed, can be admitted
after a positive observation. The judge has to refuse it.

The hub keeps the actors of the operation out of its settlement. It does not compare the
observer, the judge and the keeper with each other, so one seat that holds the three
grants may act as all of them. Give the grants to different projects when they have to
be different people; the rows name each sender.

A result is never more than cooperative here: a program that does not ask the hub is
not stopped by it.

## Admission

An admission names what the judge has read: the place of the latest verification of
the attempt (`observation_seq`), the number of admissions so far (`admission_index`)
and the generation of the rules (`parent_generation`). When one of them is no longer
true, the answer is `stale_state` and nothing is written. Two judges at the same time
therefore leave one row.

- The attempt has to have ended (`attempt_not_ended`), in a row that names it:
  the outcome of its executor, a stop seal, or a stop read-back whose marker
  recomputes. An outcome row that an earlier release wrote names no attempt. It ends
  the attempt, but the attempt is refused with `attempt_end_unnamed`, also when a
  later row names it.
- `admitted` needs a positive latest observation that stands in the journal after the
  row that ended the attempt (`observation_not_decisive`): what was seen earlier does
  not show the result.
  `refused` is possible after any observation, also after a positive one, and has a
  reason of one word, for example `evidence_incomplete`. The hub checks the form of
  the word and keeps no list of them.
- One correction is possible. It has to change the verdict (`redundant_verdict`), and
  a third row is `correction_limit_reached`.
- `parent_generation` is 0, the default of `--parent-generation`. This hub reads no compiled generation of rules, and 0
  says so. It fits an intent whose `rule_generation` begins with `prose-rules:`. An
  intent that names a rule set by its digest cannot be admitted by this hub
  (`stale_state`).

The row has the schema `synapse.operation-admission.v2`. The hub adds what it knows
itself: the intent that the attempt was opened for (`intent_sha256`), the `sender`,
and `admission_sha256`, the digest that names the row. That digest is the SHA-256 of
the RFC 8785 bytes of an object with exactly these members: `domain` with the value
`synapse.operation-admission.v2`, `operation_id`, `attempt_id`, `intent_sha256`,
`admission_index`, `verdict`, `reason`, `observation_seq`, `parent_generation`,
`evidence_bundle_sha256`, `statement_sha256` and `sender`.

## Custody

Custody binds the kept result to the digest of the current `admitted` row
(`no_admitted_row`, `admission_digest_mismatch`). The keeper states what it keeps
(`candidate_id`: `commit:` and 40 digits), its own name for it (`custody_id`:
`result-` and 32 digits), and the digests of its manifest and of the request it
received. The hub adds `submission_id`, which is `<operation_id>:<attempt_id>`.

An attempt has one custody. The same values again are `already_recorded` with the
first row; other values are `custody_already_recorded`. A withdrawal names the
admission of the retained row and says why. It is final: the same attempt cannot be
retained again.

When a correction refuses an attempt whose result is already kept, the custody row
stays and the attempt stops being eligible. Only the withdrawal can follow, and it
names the admission of the retained row, not the later one.

## Observations

Effect decides first, then result. The seven valid pairs of a verification are one
positive observation, three contradictions and three suspensions:

| Effect | Result | Meaning |
| --- | --- | --- |
| `observed` | `verified` | `positive` |
| `observed` | `not_verified` | `contradiction` |
| `observed` | `not_checked` | `suspension` |
| `absent` | `not_verified` | `contradiction` |
| `absent` | `not_checked` | `contradiction` |
| `unknown` | `not_verified` | `suspension` |
| `unknown` | `not_checked` | `suspension` |

`verified` together with `absent` or `unknown` is refused. An observation can be
admitted only when it names the attempt, and it counts only when its sender is no actor
of the operation. A contradiction also counts without a name, see below.

The row of an observation keeps of its `evidence` only the values that are digests of 40
or 64 hexadecimal digits, and `attempt_id`. Paths, branch names and other words are not
journalled. Who compares the observed effect with the declared one therefore compares
digests, for a file `observed_sha256` with `sha256` of the declaration. The hub does not
make this comparison, and it also keeps an observation without any digest.

## When an attempt is eligible

`operation_settlement` derives the answer from the journal at each request. It
answers `eligible: false` with the first of these reasons that applies:

| Reason | Meaning |
| --- | --- |
| `not_admitted` | no admission yet, or the latest one is `refused` |
| `capacity_refusal`, `policy_invalidated` | the attempt was closed for good, see below |
| `contradiction_disqualified` | the admitted observation is contradicted, see below; a later positive observation does not repair it |
| `observation_suspended` | the latest observation is unclear; a later positive one repairs it |
| `no_matching_custody` | no custody of the current admission |
| `custody_withdrawn` | the custody was taken back |

Otherwise the answer is `eligible: true` with the reason `eligible`.

### What contradicts an admitted observation

Not only a later observation of the same attempt. The hub keeps contradictions in one
place, the attempt ledger, and each of these ends the eligibility:

- a later observation of the attempt that the table above calls a contradiction;
- a later verification of an older form that names no attempt and says that the effect is
  absent or that the result is not the declared one: it speaks against every attempt of
  the operation;
- a marker of the attempt, read back after a stop or named by a verification, that says
  the opposite of the observation, for example the marker of a seal;
- the admitted observation itself, when it says that the effect is there and the hub
  already knows the attempt as sealed.

A contradiction that names another attempt of the operation changes nothing, and neither
does one that came before the admitted observation. A stop alone is no contradiction: it
forbids new attempts and leaves what was settled as it is.

## An attempt that is closed for good

The general records of an operation are bounded (`record_limit`). When a
contradiction finds no place any more, the journal would go on calling the attempt
eligible. So the hub writes one `operation_fail_closed` row for that attempt, with the
reason `capacity_refusal`, and the attempt is never eligible again.

Only a contradiction that names the attempt does this. When an unclear observation or a
verification without a name finds no place, the hub refuses it with `record_limit` and
the attempt stays as it was, also eligible. The observer has the refusal and tells the
judge, who can still correct the verdict.

The same row can say `policy_invalidated`: a strictly later generation of the rules no
longer admits what was admitted. No message leads there yet, because the hub reads no
generation. An attempt has at most one such row; the first one stays.

An attempt therefore has at most five settlement rows: two admissions, one custody,
its withdrawal and one row that closes it. They do not count towards the records of
the operation.

## One account of the attempts

Which operations and attempts exist, who their actors are and whether an attempt has
ended follow from one set of rules, the attempt ledger of the hub
(`core/operation_attempt_ledger.py`). The settlement ledger feeds that ledger with the
same journal rows and asks it; it derives no second state.

The hub reads a settlement row by the rules by which it writes one. It makes the row
again from the values that the row names and from the state before it, and counts the
row only when both are the same. An admission of an actor, on an old observation or
with a digest that does not recompute counts for nothing.

## From the end of an attempt to its settlement

```console
$ synapse operation settlement --name C/checker \
    --operation-id op-1 --attempt-id "$ATTEMPT"
operation settlement status for attempt 0f3c… of op-1: the attempt is not eligible for settlement: not_admitted
attempt state: closed
latest observation: positive at journal seq 412
admission rows: 0, latest none
custody: none

$ synapse operation admit --task T --name ADM/reviewer --token-file judge.token \
    --operation-id op-1 --attempt-id "$ATTEMPT" --observation-seq 412 \
    --verdict admitted --evidence-bundle-sha256 "$BUNDLE" --statement-sha256 "$STATEMENT"

$ synapse operation retain --task T --name CUST/keeper --token-file keeper.token \
    --operation-id op-1 --attempt-id "$ATTEMPT" --admission-sha256 "$ADMISSION" \
    --candidate-id "commit:$COMMIT" --custody-id "$CUSTODY" \
    --manifest-sha256 "$MANIFEST" --request-sha256 "$REQUEST"
```

`synapse operation settlement` exits 0 only when the attempt is eligible, so a script
can go on from it and stops otherwise.
