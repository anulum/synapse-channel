<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Formal verification

Some of Core's coordination invariants are proved in Lean 4. The package lives
in `formal/lean`. It uses core Lean only, with no Mathlib, on the toolchain
pinned in `formal/lean/lean-toolchain`.

## What is proved, and what is not

The theorems are about a **model** written in Lean, not about the Python code
itself. The model follows `core/scoping.py` and `core/lifecycle.py` statement by
statement, and the two are tied together by a test rather than by a proof.

- **The tie.** `lake exe conformance` evaluates the model over an exhaustive
  small domain and writes `formal/lean/conformance.json`:
  - every path of up to two segments over `a`, `ab`, `b`, `.`, `..` and the
    empty segment, with and without a leading `/`, plus edge cases for `\`,
    surrounding whitespace, `//`, `./` and `..` (9,025 path pairs);
  - nine scope lists in two worktrees (324 cases);
  - every pair of the five statuses and three unknown values (64 cases).
- **The two checks.** `tests/test_lean_conformance.py` requires the Python
  functions to give the same answer for every entry. The `formal` workflow
  rebuilds the table from the model and fails when it differs from the
  committed one. A change on either side therefore fails CI.
- **One difference.** Python's `str.strip()` removes all Unicode whitespace. The
  model strips the ASCII whitespace characters (space, tab, newline, carriage
  return, vertical tab and form feed). The domain uses each of them
  and no other.

## Theorems

Every theorem below depends only on Lean's standard axioms (`propext`,
`Classical.choice`, `Quot.sound`). The `formal` workflow checks this with
`#print axioms` (`formal/lean/Axioms.lean` and `tools/check_lean_axioms.py`), and
replays every module of the `SynapseFormal` library through Lean's kernel checker
(`leanchecker SynapseFormal`). A `sorry`, `admit`,
`native_decide` or a declared `axiom` fails it.

| Invariant | Theorems | Python |
|---|---|---|
| INV-ME-2 | `Synapse.Scoping.pathsOverlap_iff_shared_file`, `Synapse.Scoping.pathsOverlap_symm`, `Synapse.Scoping.pathsOverlap_refl`, `Synapse.Scoping.root_overlaps_everything` | `core/scoping.py:paths_overlap` |
| INV-ME-3 | `Synapse.Scoping.different_worktrees_never_conflict`, `Synapse.Scoping.scopesConflict_symm` | `core/scoping.py:scopes_conflict` |
| INV-ME-4 | `Synapse.Scoping.whole_worktree_conflicts`, `Synapse.Scoping.no_conflict_no_shared_file`, `Synapse.Scoping.widening_keeps_conflict` | `core/scoping.py:scopes_conflict`, `normalise_paths` |
| INV-TS-1 | `Synapse.Lifecycle.unknown_target_refused`, `Synapse.Lifecycle.unknown_current_refused`, `Synapse.Lifecycle.reaffirming_a_known_status_is_allowed`, `Synapse.Lifecycle.terminal_absorbs`, `Synapse.Lifecycle.reaches_terminal`, `Synapse.Lifecycle.parse_name` | `core/lifecycle.py:can_transition` |
| (supporting) | `Synapse.Join.head_eq_of_prefix`, `Synapse.Join.slash_prefix_iff`, `Synapse.Join.join_inj`, `Synapse.Join.py_overlap_iff`, `Synapse.Scoping.splitSlash_slash_free`, `Synapse.Scoping.normalize_valid`, `Synapse.Scoping.normalize_root` | the string tests inside `paths_overlap` |

- **INV-ME-2.** `pathsOverlap_iff_shared_file` states the claim "a claim never
  misses a conflict, it only over-claims" exactly. Python's string test answers
  true precisely when the two normalised scopes cover a common file. Its proof
  goes through `slash_prefix_iff`, which shows that `nb.startswith(na + "/")`
  holds exactly when one segment list is a proper prefix of the other.
- **INV-ME-4.** `widening_keeps_conflict` shows that widening a scope to the
  whole tree (`[""]`, as `normalise_paths` does for an over-long, non-printable,
  traversal-like or over-cap declaration) never turns a conflict into none.

## Do the theorems notice a change?

A theorem can hold and say less about a definition than a reader thinks.
`tools/lean_mutation_gate.py` changes the definitions of the model in one place at
a time: a relation, an operator, a constructor, a number, a condition. It takes
away a premise, one side of a joined list or all that a list holds, and lets two
alternatives exchange their answers. It builds the proofs again and, when they
still hold, compares what the changed model computes with the table. A change that
neither notices fails the `formal` workflow, and so does a table command that gives
no answer. A definition without such a place, for example a type of data, is named
in the output: six of the 21 today.
An error in a file outside the package is no result and ends the run with status 2.
`tests/lean_verdicts.py` changes small models and compares each verdict with what Lean
says.

## The `[lean]` tag

A `[lean]` tag on an invariant's *Pinned by* line in `docs/coordination-spec.md`
means that the table above names its theorems.
`tests/test_lean_conformance.py` checks that every tagged invariant appears here,
that every theorem named here is in `formal/lean/Axioms.lean`, and the reverse.

## Running it locally

With [elan](https://github.com/leanprover/elan) installed:

```bash
cd formal/lean
lake build --wfail
lake env lean Axioms.lean > /tmp/axioms.txt
python ../../tools/check_lean_axioms.py --report /tmp/axioms.txt --root .
lake exe conformance | diff -u conformance.json -
cd ../..
python -m tools.lean_mutation_gate --package formal/lean \
  --proofs "lake build SynapseFormal" \
  --table "lake exe conformance" --expected conformance.json \
  SynapseFormal/Join.lean SynapseFormal/Lifecycle.lean SynapseFormal/Scoping.lean
```

Lean only warns about an unproved theorem (`sorry`). `--wfail` ends the build
on every warning, here and in the hosted job.

`lean-action`'s own `axiom-audit` is not used. It clones and builds an unpinned
external tool. The `#print axioms` check above uses only the pinned toolchain.
