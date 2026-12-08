-- SPDX-License-Identifier: AGPL-3.0-or-later
-- Commercial license available
-- © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
-- © Code 2020–2026 Miroslav Šotek. All rights reserved.
-- ORCID: 0009-0009-3560-0851
-- Contact: www.anulum.li | protoscience@anulum.li
-- SYNAPSE CHANNEL — every claimed theorem, for the #print axioms check (tools/check_lean_axioms.py)
import SynapseFormal

#print axioms Synapse.Scoping.pathsOverlap_iff_shared_file
#print axioms Synapse.Scoping.pathsOverlap_symm
#print axioms Synapse.Scoping.pathsOverlap_refl
#print axioms Synapse.Scoping.root_overlaps_everything
#print axioms Synapse.Scoping.different_worktrees_never_conflict
#print axioms Synapse.Scoping.scopesConflict_symm
#print axioms Synapse.Scoping.whole_worktree_conflicts
#print axioms Synapse.Scoping.no_conflict_no_shared_file
#print axioms Synapse.Scoping.widening_keeps_conflict
#print axioms Synapse.Lifecycle.unknown_target_refused
#print axioms Synapse.Lifecycle.unknown_current_refused
#print axioms Synapse.Lifecycle.reaffirming_a_known_status_is_allowed
#print axioms Synapse.Lifecycle.terminal_absorbs
#print axioms Synapse.Lifecycle.reaches_terminal
#print axioms Synapse.Lifecycle.parse_name
#print axioms Synapse.Join.head_eq_of_prefix
#print axioms Synapse.Join.slash_prefix_iff
#print axioms Synapse.Join.join_inj
#print axioms Synapse.Join.py_overlap_iff
#print axioms Synapse.Scoping.splitSlash_slash_free
#print axioms Synapse.Scoping.normalize_valid
#print axioms Synapse.Scoping.normalize_root
