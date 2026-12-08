-- SPDX-License-Identifier: AGPL-3.0-or-later
-- Commercial license available
-- © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
-- © Code 2020–2026 Miroslav Šotek. All rights reserved.
-- ORCID: 0009-0009-3560-0851
-- Contact: www.anulum.li | protoscience@anulum.li
-- SYNAPSE CHANNEL — the model of core/lifecycle.py and its theorems

namespace Synapse.Lifecycle

/-- The task statuses of `core.lifecycle.TaskStatus`. -/
inductive Status where
  | claimed
  | working
  | inputRequired
  | done
  | failed
  deriving DecidableEq, Repr

/-- The wire value of each status. -/
def Status.name : Status → String
  | .claimed => "claimed"
  | .working => "working"
  | .inputRequired => "input_required"
  | .done => "done"
  | .failed => "failed"

def all : List Status := [.claimed, .working, .inputRequired, .done, .failed]

/-- `ALL_STATUSES` membership, as a parse of the wire value. -/
def parse (s : String) : Option Status := all.find? (·.name == s)

/-- `_TRANSITIONS`. -/
def next : Status → List Status
  | .claimed => [.working, .done, .failed]
  | .working => [.inputRequired, .done, .failed]
  | .inputRequired => [.working, .done, .failed]
  | .done => []
  | .failed => []

/-- `TERMINAL_STATUSES`. -/
def Status.terminal : Status → Bool
  | .done | .failed => true
  | _ => false

/-- `core.lifecycle.can_transition`, with its checks in the same order: an unknown target is
refused first, then re-affirming is allowed, then the table decides (an unknown current status has
no row). -/
def canTransition (current target : String) : Bool :=
  match parse target with
  | none => false
  | some t =>
    if current == target then true
    else
      match parse current with
      | none => false
      | some c => (next c).contains t

theorem parse_name (s : Status) : parse s.name = some s := by
  cases s <;> rfl

theorem unknown_target_refused (current target : String) (h : parse target = none) :
    canTransition current target = false := by
  simp [canTransition, h]

theorem unknown_current_refused (current target : String) (h : parse current = none) :
    canTransition current target = false := by
  unfold canTransition
  cases ht : parse target with
  | none => rfl
  | some t =>
    by_cases e : current = target
    · subst e
      rw [h] at ht
      cases ht
    · simp [e, h]

theorem reaffirming_a_known_status_is_allowed (s : Status) : canTransition s.name s.name = true := by
  simp [canTransition, parse_name]

/-- A terminal status accepts no move to another status. -/
theorem terminal_absorbs (s : Status) (hs : s.terminal = true) (target : String)
    (h : canTransition s.name target = true) : target = s.name := by
  unfold canTransition at h
  cases ht : parse target with
  | none => rw [ht] at h; exact Bool.noConfusion h
  | some t =>
    rw [ht] at h
    by_cases e : s.name = target
    · exact e.symm
    · cases s <;> simp_all [parse_name, next, Status.terminal]

/-- Every status is terminal or reaches `done` in one step. -/
theorem reaches_terminal (s : Status) : s.terminal = true ∨ canTransition s.name "done" = true := by
  cases s <;> decide

end Synapse.Lifecycle
