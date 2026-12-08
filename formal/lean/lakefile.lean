-- SPDX-License-Identifier: AGPL-3.0-or-later
-- Commercial license available
-- © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
-- © Code 2020–2026 Miroslav Šotek. All rights reserved.
-- ORCID: 0009-0009-3560-0851
-- Contact: www.anulum.li | protoscience@anulum.li
-- SYNAPSE CHANNEL — Lake package for the Lean proofs
import Lake
open Lake DSL

package synapse_formal

@[default_target]
lean_lib SynapseFormal

lean_exe conformance where
  root := `Main
