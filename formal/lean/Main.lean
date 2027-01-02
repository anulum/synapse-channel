-- SPDX-License-Identifier: AGPL-3.0-or-later
-- Commercial license available
-- © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
-- © Code 2020–2027 Miroslav Šotek. All rights reserved.
-- ORCID: 0009-0009-3560-0851
-- Contact: www.anulum.li | protoscience@anulum.li
-- SYNAPSE CHANNEL — lake exe conformance: the model's answers over an exhaustive small domain
import SynapseFormal

open Synapse.Scoping Synapse.Lifecycle

/-- JSON string literal, escaping what Python's `json` module requires. -/
def jsonString (s : String) : String :=
  let body := s.toList.foldl (init := "") fun acc c =>
    if c == '"' then acc ++ "\\\""
    else if c == '\\' then acc ++ "\\\\"
    else if c == '\n' then acc ++ "\\n"
    else if c == '\r' then acc ++ "\\r"
    else if c == '\t' then acc ++ "\\t"
    else if c.toNat < 0x20 then
      let hex := Nat.toDigits 16 c.toNat
      acc ++ "\\u" ++ String.ofList (List.replicate (4 - hex.length) '0' ++ hex)
    else acc.push c
  "\"" ++ body ++ "\""

def jsonList (items : List String) : String :=
  "[" ++ ", ".intercalate (items.map jsonString) ++ "]"

def bits (values : List Bool) : String :=
  String.ofList (values.map fun b => if b then '1' else '0')

def dedup (items : List String) : List String :=
  items.foldl (init := []) fun acc x => if acc.contains x then acc else acc ++ [x]

def segments : List String := ["a", "ab", "b", ".", "..", ""]

/-- Every path of up to two segments, with and without a leading `/`, then edge cases. -/
def paths : List String :=
  let relative := [""] ++ segments ++ (segments.flatMap fun s => segments.map fun t => s ++ "/" ++ t)
  dedup (relative ++ relative.map ("/" ++ ·) ++
    ["a\\b", "\\a", " a/b ", " /a ", " \\a ", "\t a", "a\n", "\ra", "a\x0b", "\x0ca", "a/b/c", "ab/c", "a/./b", "a/../b",
     "./a", "a//b", "src/", "src2/x"])

def worktrees : List String := ["main", "wt"]

def scopeLists : List (List String) :=
  [[], [""], ["a"], ["ab"], ["a/b"], ["b", "a/b"], ["/x"], ["a", "ab"], ["..", "b"]]

def statuses : List String :=
  ["claimed", "working", "input_required", "done", "failed", "unknown", "", "DONE"]

def main : IO Unit := do
  let overlap := paths.flatMap fun a => paths.map fun b => pathsOverlap a b
  let conflict := worktrees.flatMap fun wa => scopeLists.flatMap fun pa =>
    worktrees.flatMap fun wb => scopeLists.map fun pb => scopesConflict wa pa wb pb
  let transitions := statuses.flatMap fun c => statuses.map fun t => canTransition c t
  IO.println "{"
  IO.println "  \"schema\": \"synapse-lean-conformance.v1\","
  IO.println s!"  \"paths\": {jsonList paths},"
  IO.println s!"  \"paths_overlap\": \"{bits overlap}\","
  IO.println s!"  \"worktrees\": {jsonList worktrees},"
  IO.println s!"  \"scope_lists\": [{", ".intercalate (scopeLists.map jsonList)}],"
  IO.println s!"  \"scopes_conflict\": \"{bits conflict}\","
  IO.println s!"  \"statuses\": {jsonList statuses},"
  IO.println s!"  \"can_transition\": \"{bits transitions}\""
  IO.println "}"
