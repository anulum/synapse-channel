<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — verdicts that turn stale when an input is corrected
-->

# Verdicts and corrections

A review is bound to the object it accepted, usually by hash. That protects the
reviewed file, but not the inputs the reviewer read. If a raw run record is
corrected after an abstract built on it was approved, the abstract is unchanged
and its approval still looks valid.

SYNAPSE records what a verdict read, so a later correction of any of those
inputs turns the verdict **stale** and stops a new approval of its subject until
a reviewer looks again.

## Three records

All three are append-only progress notes with a canonical JSON body. Nothing is
ever edited in place; a correction is a new record that names what it corrects.
An object is identified by its namespace **and** its SHA-256: the same hash
declared in two namespaces is two objects, and a record in one namespace never
reaches a verdict in another.

| Record | Command | What it says |
|---|---|---|
| Evidence | `synapse verdict evidence --sha256 H --namespace NS [--members-file F]` | Object `H` belongs to namespace `NS`. With a members file it is a manifest of up to 100 000 member hashes. |
| Verdict | `synapse verdict record --namespace NS --subject A --outcome accepted --input H ... --author SEAT --sequence N` | The reviewer's outcome on `A` in `NS`, every input of `NS` it read, the corrections already considered (`--acknowledge ID`), and the reviewer's own verdict number on `A`. |
| Correction | `synapse verdict correct --namespace NS --corrects H --replacement H2 --reason TEXT` | Object `H` of `NS` is superseded by `H2`. |

Each command waits for the hub's answer and exits `1` with the hub's reason when
the record is refused.

## Who may declare, review and correct

- A seat may declare evidence and record verdicts in its own project namespace
  (the part of its name before `/`), and in any namespace whose allow-list names
  it (`synapse hub --verdict-authority NAMESPACE=SEAT`, repeatable). A reviewer
  from another project needs that allow-list entry; otherwise its verdict is
  refused and cannot block the namespace's approvals.
- Only a seat that declared an object in its namespace, or an allow-listed seat
  of that namespace, may correct it. An object nobody declared there cannot be
  corrected. Declaring the same hash in your own namespace gives no authority
  over another namespace's object.
- Verdict inputs are objects of the verdict's own namespace; dependencies across
  namespaces are not followed.

A refused record never enters the progress log. The hub journals a
`verdict_record_refused` row (author, kind, task and reason, never the body)
and answers the sender privately.

## When a verdict is stale

A verdict is stale when any input it depends on has a correction the verdict
does not acknowledge. Its dependencies are its direct inputs, the members of any
declared manifest among them, and, transitively, the inputs of verdicts on those
inputs. A correction stays in force permanently, so reverting `R → R' → R`
leaves both objects corrected until a verdict acknowledges them.

The state is a pure function of the recorded set, not of arrival order, so a
restarted hub, a replayed log and a federated peer agree. Two further states
fail closed:

- `inputs-unrecorded`: an accepted verdict that cites no input
  (`--allow-unrecorded-verdict-inputs` lets it pass the gate);
- `unbounded`: a dependency chain deeper than 32 levels.

When a correction turns verdicts stale, the hub journals one `verdict_stale`
row per verdict and sends a directed notice to the verdict's author and
reviewer. The journal row is the source of truth; a notice to an offline seat
may dead-letter.

## The approval gate

An `approved` decision on a subject that names a SHA-256 object
(`synapse approval decide --subject sha256:HEX --approve` or the bare hash) is
refused unless every reviewer's latest verdict on that object of the approver's
project namespace — the one with the highest `--sequence` — is accepted and
fresh, at least one of these reviewers is not an author of the object, and the
approver is none of its authors. Requests and rejections are never gated, and other
subjects are unaffected.

The authors of an object are all seats that a counted verdict on it names with
`--author`. The verdict of an author can refuse the object and never passes it
alone: the hub answers "reviewed by nobody but its author". An author cannot approve
the object either, whoever reviewed it: the hub answers "the approver is an author of
the subject". The reviewer may approve it, so two seats are enough. A later verdict that
names somebody else takes no name back. The hub compares the names it bound to
the connections; it does not know who really wrote the object. A reviewer who
names a wrong author says so in the journal under its own name. How strong a name
is depends on the [identity binding](identity-and-acl.md).

Whoever works alone has no second seat for this. `--verdict-gate off` is the
honest setting there: every such approval is journalled as a bypass. An
operation attempt still cannot rest on it: the hub answers `unknown` while the
gate is off or when the approval came through a bypass.

An approval granted before its subject turned stale is not revoked, nor is one that an
author gave to an older hub or while the gate was off. `synapse verdict status`
reports both under `granted_then_stale`. A request to open an attempt for an authorisation intent evaluates the gate again at that moment and
is answered `approval_stale` when the gate would refuse now (see
[operation attempts](protocol.md)).

The gate is on by default. `synapse hub --verdict-gate off` switches it off;
each approval of a SHA-256 subject is then journalled as a `verdict_gate_bypass`
row with what the gate would have decided.

With the gate on or off, an `approved` decision on the intent of an operation
in a stopped scope (`synapse operation stop`) is refused as "approval gate:
scope S is stopped (journal seq N)" and journalled as `verdict_record_refused`.
A rejection is still admitted. An approval of a digest no operation declares
yet is admitted; a request to open an attempt with it after the resume is
answered `approval_stale`, because the approval is older than the resume.

With `synapse hub --ladder on`, an `approved` decision of an automated approver
on the intent of an operation at autonomy level `A1` is refused as "approval
gate: an automated approval needs level A2 or above (scope S is at A1)" and
journalled as `verdict_record_refused`; it is checked again when the note is
journalled. At `operation_attempt` time, an automated approval is also refused
(`approver_unauthorised`, naming the narrowest scope at `A1`) whenever any
scope containing the operation stands at `A1`, including approvals recorded
before the operation was declared or before `--ladder on` was enabled. A
person's approval (the role grant `<project>/person`) is not refused for its
level. The option is off by default.

## Status

```bash
synapse verdict status ./synapse.db
synapse verdict status ./synapse.db --subject HEX --json
```

The report lists every verdict with its state and unacknowledged corrections,
marks the verdict of an author as `self-review`, and shows the gate decision per
subject, the stale notices, refused records and gate bypasses, and granted
approvals that the gate would refuse today. Subjects are
listed as `NAMESPACE:SHA256`. Pass the same `--verdict-authority` options the
hub uses so the report applies the same rules.

All three audit rows are also universal receipts (`verdict-stale`,
`verdict-record-refused`, `verdict-gate-bypass`), so they show up in
`synapse event-query ./synapse.db "universal-receipts SEAT"` and in the dashboard
receipt feed.
