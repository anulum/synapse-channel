-- SPDX-License-Identifier: AGPL-3.0-or-later
-- Commercial license available
-- © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
-- © Code 2020–2026 Miroslav Šotek. All rights reserved.
-- ORCID: 0009-0009-3560-0851
-- Contact: www.anulum.li | protoscience@anulum.li
-- SYNAPSE CHANNEL — the model of core/scoping.py and its theorems
import SynapseFormal.Join

namespace Synapse.Scoping

open Synapse.Join

/-- Python's `str.strip()` whitespace, restricted to ASCII (see docs/formal-verification.md). -/
def isSpace (c : Char) : Bool :=
  c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\x0b' || c == '\x0c'

def strip (p : List Char) : List Char :=
  ((p.dropWhile isSpace).reverse.dropWhile isSpace).reverse

def slashes (p : List Char) : List Char :=
  p.map fun c => if c == '\\' then '/' else c

/-- Split on `/`, keeping empty pieces, as Python's `str.split("/")` does; `cur` is the
current piece, reversed. -/
def splitAux : List Char → List Char → List (List Char)
  | [], cur => [cur.reverse]
  | c :: rest, cur => if c == '/' then cur.reverse :: splitAux rest [] else splitAux rest (c :: cur)

def splitSlash (q : List Char) : List (List Char) := splitAux q []

/-- `core.scoping.normalize_path`, as segments; the root is `[]`. -/
def normalize (p : List Char) : List (List Char) :=
  let q := slashes (strip p)
  if q.head? == some '/' then []
  else
    let pieces := splitSlash q
    if pieces.any (· == ['.', '.']) then []
    else pieces.filter fun s => s != [] && s != ['.']

theorem splitAux_slash_free :
    ∀ (q cur : List Char), '/' ∉ cur → ∀ s ∈ splitAux q cur, '/' ∉ s
  | [], cur, hcur => by
      intro s hs
      simp only [splitAux, List.mem_singleton] at hs
      subst hs
      simpa using hcur
  | c :: rest, cur, hcur => by
      intro s hs
      by_cases hc : c = '/'
      · simp only [splitAux, hc, beq_self_eq_true, ite_true, List.mem_cons] at hs
        rcases hs with rfl | hs
        · simpa using hcur
        · exact splitAux_slash_free rest [] (by simp) s hs
      · have hcb : (c == '/') = false := by simpa using hc
        simp only [splitAux, hcb] at hs
        refine splitAux_slash_free rest (c :: cur) ?_ s hs
        simp only [List.mem_cons, not_or]
        exact ⟨fun e => hc e.symm, hcur⟩

theorem splitSlash_slash_free (q : List Char) : ∀ s ∈ splitSlash q, '/' ∉ s :=
  splitAux_slash_free q [] (by simp)

/-- Normalised segments are non-empty and free of `/`. -/
theorem normalize_valid (p : List Char) : Valid (normalize p) := by
  unfold normalize
  simp only
  split
  · intro s hs; simp at hs
  · split
    · intro s hs; simp at hs
    · intro s hs
      rw [List.mem_filter] at hs
      obtain ⟨hmem, hkeep⟩ := hs
      simp only [Bool.and_eq_true, bne_iff_ne, ne_eq] at hkeep
      exact ⟨hkeep.1, splitSlash_slash_free _ s hmem⟩

/-- `core.scoping.paths_overlap`: normalise both paths to strings, then compare. -/
def pathsOverlap (a b : String) : Bool :=
  pyOverlap (join (normalize a.toList)) (join (normalize b.toList))

/-- A declared scope covers a file when its segments prefix the file's segments. -/
def Covers (scope file : List (List Char)) : Prop := scope <+: file

/-- I1: the Python test is exactly "the two scopes cover a common file". -/
theorem pathsOverlap_iff_shared_file (a b : String) :
    pathsOverlap a b = true ↔ ∃ f, Covers (normalize a.toList) f ∧ Covers (normalize b.toList) f := by
  unfold pathsOverlap
  rw [py_overlap_iff _ _ (normalize_valid _) (normalize_valid _)]
  constructor
  · rintro (h | h)
    · exact ⟨_, h, List.prefix_refl _⟩
    · exact ⟨_, List.prefix_refl _, h⟩
  · rintro ⟨f, hx, hy⟩
    exact List.prefix_or_prefix_of_prefix hx hy

theorem pathsOverlap_symm (a b : String) : pathsOverlap a b = pathsOverlap b a := by
  apply Bool.eq_iff_iff.mpr
  rw [pathsOverlap_iff_shared_file, pathsOverlap_iff_shared_file]
  exact ⟨fun ⟨f, h1, h2⟩ => ⟨f, h2, h1⟩, fun ⟨f, h1, h2⟩ => ⟨f, h2, h1⟩⟩

theorem pathsOverlap_refl (a : String) : pathsOverlap a a = true :=
  (pathsOverlap_iff_shared_file a a).mpr ⟨_, List.prefix_refl _, List.prefix_refl _⟩

theorem normalize_root : normalize [] = [] := by decide

theorem root_overlaps_everything (b : String) : pathsOverlap "" b = true :=
  (pathsOverlap_iff_shared_file "" b).mpr ⟨_, by simp [normalize_root, Covers], List.prefix_refl _⟩

/-- `core.scoping.scopes_conflict`; an empty path list owns the whole worktree. -/
def scopesConflict (wa : String) (pa : List String) (wb : String) (pb : List String) : Bool :=
  wa == wb && (pa.isEmpty || pb.isEmpty || pa.any fun a => pb.any fun b => pathsOverlap a b)

theorem scopesConflict_symm (wa wb : String) (pa pb : List String) :
    scopesConflict wa pa wb pb = scopesConflict wb pb wa pa := by
  unfold scopesConflict
  apply Bool.eq_iff_iff.mpr
  simp only [Bool.and_eq_true, Bool.or_eq_true, beq_iff_eq, List.any_eq_true]
  constructor
  · rintro ⟨rfl, ((h | h) | ⟨a, ha, b, hb, hab⟩)⟩
    · exact ⟨rfl, Or.inl (Or.inr h)⟩
    · exact ⟨rfl, Or.inl (Or.inl h)⟩
    · exact ⟨rfl, Or.inr ⟨b, hb, a, ha, by rw [pathsOverlap_symm]; exact hab⟩⟩
  · rintro ⟨rfl, ((h | h) | ⟨a, ha, b, hb, hab⟩)⟩
    · exact ⟨rfl, Or.inl (Or.inr h)⟩
    · exact ⟨rfl, Or.inl (Or.inl h)⟩
    · exact ⟨rfl, Or.inr ⟨b, hb, a, ha, by rw [pathsOverlap_symm]; exact hab⟩⟩

theorem different_worktrees_never_conflict (wa wb : String) (pa pb : List String) (h : wa ≠ wb) :
    scopesConflict wa pa wb pb = false := by
  simp [scopesConflict, h]

theorem whole_worktree_conflicts (w : String) (pb : List String) :
    scopesConflict w [] w pb = true := by
  simp [scopesConflict]

/-- Two non-empty scopes in one worktree that do not conflict share no covered file. -/
theorem no_conflict_no_shared_file (w : String) (pa pb : List String)
    (h : scopesConflict w pa w pb = false) :
    ∀ a ∈ pa, ∀ b ∈ pb, ¬ ∃ f, Covers (normalize a.toList) f ∧ Covers (normalize b.toList) f := by
  intro a ha b hb hf
  have hab := (pathsOverlap_iff_shared_file a b).mpr hf
  have : scopesConflict w pa w pb = true := by
    simp only [scopesConflict, beq_self_eq_true, Bool.true_and, Bool.or_eq_true, List.any_eq_true]
    exact Or.inr ⟨a, ha, b, hb, hab⟩
  rw [this] at h
  exact Bool.noConfusion h

/-- C3: widening a scope to the whole tree (`[""]`, as `normalize_paths` does) never loses a conflict. -/
theorem widening_keeps_conflict (wa wb : String) (pa pb : List String)
    (h : scopesConflict wa pa wb pb = true) : scopesConflict wa [""] wb pb = true := by
  simp only [scopesConflict, Bool.and_eq_true, Bool.or_eq_true, beq_iff_eq, List.any_eq_true] at h ⊢
  obtain ⟨hw, hrest⟩ := h
  refine ⟨hw, ?_⟩
  by_cases hb : pb.isEmpty = true
  · exact Or.inl (Or.inr hb)
  · obtain ⟨b, hbm⟩ : ∃ b, b ∈ pb := by
      cases pb with
      | nil => exact absurd rfl hb
      | cons b _ => exact ⟨b, List.mem_cons_self⟩
    exact Or.inr ⟨"", List.mem_singleton_self _, b, hbm, root_overlaps_everything b⟩

end Synapse.Scoping
