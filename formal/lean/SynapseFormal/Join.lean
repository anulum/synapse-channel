-- SPDX-License-Identifier: AGPL-3.0-or-later
-- Commercial license available
-- © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
-- © Code 2020–2026 Miroslav Šotek. All rights reserved.
-- ORCID: 0009-0009-3560-0851
-- Contact: www.anulum.li | protoscience@anulum.li
-- SYNAPSE CHANNEL — segment lists joined by '/', and the Python prefix test on them

namespace Synapse.Join

theorem head_eq_of_prefix :
    ∀ (s s' r r' : List Char), '/' ∉ s → '/' ∉ s' →
      (s ++ '/' :: r) <+: (s' ++ '/' :: r') → s = s' ∧ r <+: r'
  | [], [], r, r', _, _, h => ⟨rfl, (List.cons_prefix_cons.mp h).2⟩
  | [], c :: s', r, r', _, hs', h => by
      have := (List.cons_prefix_cons.mp h).1
      subst this
      exact absurd (List.mem_cons_self) hs'
  | c :: s, [], r, r', hs, _, h => by
      have := (List.cons_prefix_cons.mp h).1
      subst this
      exact absurd (List.mem_cons_self) hs
  | c :: s, c' :: s', r, r', hs, hs', h => by
      obtain ⟨hc, ht⟩ := List.cons_prefix_cons.mp h
      have ih := head_eq_of_prefix s s' r r' (fun m => hs (List.mem_cons_of_mem c m))
        (fun m => hs' (List.mem_cons_of_mem c' m)) ht
      exact ⟨by rw [hc, ih.1], ih.2⟩

/-- `"/".join(segments)`. -/
def join : List (List Char) → List Char
  | [] => []
  | [s] => s
  | s :: t :: rest => s ++ '/' :: join (t :: rest)

/-- A normalised segment: non-empty and free of `/`. -/
def ValidSeg (s : List Char) : Prop := s ≠ [] ∧ '/' ∉ s

def Valid (x : List (List Char)) : Prop := ∀ s ∈ x, ValidSeg s

theorem Valid.head {s : List Char} {x : List (List Char)} (h : Valid (s :: x)) : ValidSeg s :=
  h s List.mem_cons_self

theorem Valid.tail {s : List Char} {x : List (List Char)} (h : Valid (s :: x)) : Valid x :=
  fun t ht => h t (List.mem_cons_of_mem s ht)

theorem slash_mem_join (s t : List Char) (rest : List (List Char)) :
    '/' ∈ join (s :: t :: rest) := by
  simp [join]

theorem join_ne_nil {x : List (List Char)} (hx : Valid x) (hne : x ≠ []) : join x ≠ [] := by
  match x, hne with
  | [s], _ => simpa [join] using hx.head.1
  | s :: t :: rest, _ => simp [join]

/-- The heart of the Python test `nb.startswith(na + "/")`: on valid segments it holds
exactly when `x` is a proper prefix of `y`. -/
theorem slash_prefix_iff :
    ∀ (x y : List (List Char)), Valid x → Valid y → x ≠ [] →
      ((join x ++ ['/']) <+: join y ↔ x <+: y ∧ x ≠ y)
  | [s], [], hx, _, _ => by simp [join]
  | [s], [s'], hx, hy, _ => by
      constructor
      · intro h
        exact absurd (h.mem (by simp)) hy.head.2
      · rintro ⟨h, hne⟩
        obtain ⟨heq, -⟩ := List.cons_prefix_cons.mp h
        exact absurd (by rw [heq]) hne
  | [s], s' :: t' :: rest', hx, hy, _ => by
      constructor
      · intro h
        have h' : (s ++ '/' :: []) <+: (s' ++ '/' :: join (t' :: rest')) := by
          simpa [join] using h
        obtain ⟨heq, -⟩ := head_eq_of_prefix s s' [] _ hx.head.2 hy.head.2 h'
        subst heq
        exact ⟨List.cons_prefix_cons.mpr ⟨rfl, List.nil_prefix⟩, by simp⟩
      · rintro ⟨h, -⟩
        obtain ⟨heq, -⟩ := List.cons_prefix_cons.mp h
        subst heq
        show (s ++ ['/']) <+: (s ++ '/' :: join (t' :: rest'))
        exact (List.prefix_append_right_inj s).mpr (List.cons_prefix_cons.mpr ⟨rfl, List.nil_prefix⟩)
  | s :: t :: rest, [], hx, _, _ => by
      constructor
      · intro h
        exact absurd (List.prefix_nil.mp (List.IsPrefix.trans (List.prefix_append _ _) h))
          (join_ne_nil hx (by simp))
      · rintro ⟨h, -⟩
        exact absurd (List.prefix_nil.mp h) (by simp)
  | s :: t :: rest, [s'], hx, hy, _ => by
      constructor
      · intro h
        have hmem : '/' ∈ join (s :: t :: rest) ++ ['/'] := by simp
        exact absurd (h.mem hmem) (by simpa [join] using hy.head.2)
      · rintro ⟨h, -⟩
        obtain ⟨-, h2⟩ := List.cons_prefix_cons.mp h
        exact absurd (List.prefix_nil.mp h2) (by simp)
  | s :: t :: rest, s' :: t' :: rest', hx, hy, _ => by
      have ih := slash_prefix_iff (t :: rest) (t' :: rest') hx.tail hy.tail (by simp)
      have hl : join (s :: t :: rest) ++ ['/'] = s ++ '/' :: (join (t :: rest) ++ ['/']) := by
        simp [join]
      have hr : join (s' :: t' :: rest') = s' ++ '/' :: join (t' :: rest') := by simp [join]
      rw [hl, hr]
      constructor
      · intro h
        obtain ⟨heq, hrest⟩ := head_eq_of_prefix s s' _ _ hx.head.2 hy.head.2 h
        subst heq
        obtain ⟨hp, hne⟩ := ih.mp hrest
        exact ⟨List.cons_prefix_cons.mpr ⟨rfl, hp⟩, fun e => hne (List.cons.inj e).2⟩
      · rintro ⟨h, hne⟩
        obtain ⟨heq, hp⟩ := List.cons_prefix_cons.mp h
        subst heq
        have := ih.mpr ⟨hp, fun e => hne (by rw [e])⟩
        exact (List.prefix_append_right_inj s).mpr (List.cons_prefix_cons.mpr ⟨rfl, this⟩)



theorem head_eq_of_eq (s s' r r' : List Char) (hs : '/' ∉ s) (hs' : '/' ∉ s')
    (h : s ++ '/' :: r = s' ++ '/' :: r') : s = s' ∧ r = r' := by
  obtain ⟨heq, -⟩ := head_eq_of_prefix s s' r r' hs hs' (h ▸ List.prefix_refl _)
  subst heq
  exact ⟨rfl, (List.cons.inj (List.append_cancel_left h)).2⟩

theorem join_eq_nil {x : List (List Char)} (hx : Valid x) : join x = [] ↔ x = [] := by
  constructor
  · intro h
    cases x with
    | nil => rfl
    | cons s t => exact absurd h (join_ne_nil hx (by simp))
  · rintro rfl
    rfl

theorem join_inj :
    ∀ (x y : List (List Char)), Valid x → Valid y → (join x = join y ↔ x = y)
  | [], [], _, _ => by simp
  | [], s :: y, _, hy => by
      constructor
      · intro h
        exact absurd h.symm (join_ne_nil hy (by simp))
      · intro h
        exact absurd h (by simp)
  | s :: x, [], hx, _ => by
      constructor
      · intro h
        exact absurd h (join_ne_nil hx (by simp))
      · intro h
        exact absurd h (by simp)
  | [s], [s'], _, _ => by simp [join]
  | [s], s' :: t' :: r', hx, hy => by
      constructor
      · intro h
        have : '/' ∈ join [s] := by rw [h]; exact slash_mem_join s' t' r'
        exact absurd this (by simpa [join] using hx.head.2)
      · intro h
        exact absurd h (by simp)
  | s :: t :: r, [s'], hx, hy => by
      constructor
      · intro h
        have : '/' ∈ join [s'] := by rw [← h]; exact slash_mem_join s t r
        exact absurd this (by simpa [join] using hy.head.2)
      · intro h
        exact absurd h (by simp)
  | s :: t :: r, s' :: t' :: r', hx, hy => by
      have ih := join_inj (t :: r) (t' :: r') hx.tail hy.tail
      constructor
      · intro h
        have h' : s ++ '/' :: join (t :: r) = s' ++ '/' :: join (t' :: r') := by
          simpa [join] using h
        obtain ⟨hs, hj⟩ := head_eq_of_eq s s' _ _ hx.head.2 hy.head.2 h'
        rw [hs, ih.mp hj]
      · intro h
        rw [h]

/-- Python's `paths_overlap` on two already-normalised path strings. -/
def pyOverlap (na nb : List Char) : Bool :=
  na == nb || na.isEmpty || nb.isEmpty || (na ++ ['/']).isPrefixOf nb || (nb ++ ['/']).isPrefixOf na

/-- The prefix model of overlap. -/
def Overlap (x y : List (List Char)) : Prop := x <+: y ∨ y <+: x

theorem py_overlap_iff (x y : List (List Char)) (hx : Valid x) (hy : Valid y) :
    pyOverlap (join x) (join y) = true ↔ Overlap x y := by
  unfold pyOverlap Overlap
  simp only [Bool.or_eq_true, beq_iff_eq, List.isEmpty_iff, List.isPrefixOf_iff_prefix]
  rw [join_inj x y hx hy, join_eq_nil hx, join_eq_nil hy]
  by_cases hx0 : x = []
  · subst hx0
    simp [List.nil_prefix]
  by_cases hy0 : y = []
  · subst hy0
    simp [List.nil_prefix]
  rw [slash_prefix_iff x y hx hy hx0, slash_prefix_iff y x hy hx hy0]
  constructor
  · rintro ((((rfl | h) | h) | ⟨h, -⟩) | ⟨h, -⟩)
    · exact Or.inl (List.prefix_refl _)
    · exact absurd h hx0
    · exact absurd h hy0
    · exact Or.inl h
    · exact Or.inr h
  · rintro (h | h)
    · by_cases e : x = y
      · exact Or.inl (Or.inl (Or.inl (Or.inl e)))
      · exact Or.inl (Or.inr ⟨h, e⟩)
    · by_cases e : y = x
      · exact Or.inl (Or.inl (Or.inl (Or.inl e.symm)))
      · exact Or.inr ⟨h, e⟩

end Synapse.Join
