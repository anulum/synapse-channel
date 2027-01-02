# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — verdicts of the gate for changed Lean definitions, given by Lean
"""Change small Lean models and read what Lean and Lake say about each change.

Only the workflow ``formal.yml`` installs Lean, so it runs this file by its path. The suite leaves
it out, because its name does not begin with ``test_``. The module needs Python's own library
alone, as the gate does. What the gate does with its commands themselves stands in
``test_lean_mutation_gate.py``.
"""

from __future__ import annotations

import shlex
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from itertools import product
from pathlib import Path
from typing import NamedTuple

from tools.lean_mutation_gate import main

ROOM = "def room (count limit : Nat) : Bool :=\n  count < limit\n\n"
HOLDS = "theorem nothing : True := trivial\n"
NOTICES = "theorem full : room 1 1 = false := by decide\n"
NAMED_ERROR = NOTICES.replace("decide", "first | decide | exact nothing_here")
COMPUTES = "#eval room 1 1\n"
LAKEFILE = 'name = "model"\ndefaultTargets = ["Model"]\n\n[[lean_lib]]\nname = "Model"\n'
PINNED = Path(__file__).resolve().parents[1] / "formal/lean/lean-toolchain"
ELSEWHERE = f"import Model\n{NOTICES}"


class Result(NamedTuple):
    """How the gate ended and what it wrote."""

    status: int
    verdicts: list[str]
    counts: str
    errors: str


class LeanVerdicts(unittest.TestCase):
    """What becomes of a change, as Lean decides it."""

    def setUp(self) -> None:
        """Make room for a package and for a file beside it."""
        scratch = tempfile.TemporaryDirectory(prefix="lean verdicts ")
        self.addCleanup(scratch.cleanup)
        self.beside = Path(scratch.name) / "Elsewhere.lean"
        self.beside.write_text(ELSEWHERE, encoding="utf-8")
        self.package = Path(scratch.name) / "package"
        self.package.mkdir()
        # Where elan starts Lean, the release of the proofs answers and not a default one.
        shutil.copy(PINNED, self.package)

    def measure(
        self,
        model: str,
        *,
        proofs: str = "lean Model.lean",
        table: str = "",
        answer: str = "false\n",
        module: str = "Model.lean",
    ) -> Result:
        """Write a package with one module and measure it.

        Parameters
        ----------
        model : str
            Text of the module.
        proofs : str
            Command that checks the proofs.
        table : str
            Command that prints what the definitions compute, or nothing.
        answer : str
            What it has to print for the module as it is.
        module : str
            File of the module.

        Returns
        -------
        Result
            The exit status, a line for each change that no proof caught, the counts and the
            errors.
        """
        for name, text in {
            module: model,
            "lakefile.toml": LAKEFILE,
            "answer.txt": answer,
        }.items():
            (self.package / name).write_text(text, encoding="utf-8")
        arguments = ["--package", str(self.package), "--proofs", proofs, module]
        if table:
            arguments += ["--table", table, "--expected", "answer.txt"]
        with redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as errors:
            status = main(arguments)
        *verdicts, counts = output.getvalue().splitlines() or [""]
        return Result(status, verdicts, counts, errors.getvalue())

    def with_the_file_beside(self, *, joined: str = "&&") -> str:
        """Return a command that builds the model and then checks the file beside the package."""
        check = f"LEAN_PATH=. lean {shlex.quote(str(self.beside))}"
        script = f"rm -f Model.olean; lean -o Model.olean Model.lean {joined} {check}"
        return f"sh -c {shlex.quote(script)}"

    def test_a_proof_notices_the_change(self) -> None:
        """Lean and Lake write an error in two forms, Lean also with the name of its kind."""
        for proofs, theorem in product(("lean Model.lean", "lake build"), (NOTICES, NAMED_ERROR)):
            with self.subTest(proofs=proofs, theorem=theorem):
                result = self.measure(ROOM + theorem, proofs=proofs)
                self.assertEqual(result.errors, "")
                self.assertEqual(
                    (result.status, result.verdicts, result.counts),
                    (
                        0,
                        [],
                        "1 caught by a proof, 0 caught by the table, 0 invalid, 0 survived, "
                        "0 unknown, 0 without an answer",
                    ),
                )
                model = (self.package / "Model.lean").read_text(encoding="utf-8")
                self.assertEqual(model, ROOM + theorem)

    def test_a_file_with_a_blank_in_its_name_is_found(self) -> None:
        """The place of an error is read up to its line number."""
        result = self.measure(ROOM + NOTICES, proofs="lean 'My Model.lean'", module="My Model.lean")
        self.assertEqual((result.status, result.verdicts, result.errors), (0, [], ""))

    def test_the_table_notices_what_the_proofs_let_pass(self) -> None:
        """A definition that computes something else is caught when the answer is compared."""
        model = ROOM + HOLDS + COMPUTES
        result = self.measure(model, table="lean Model.lean")
        self.assertEqual(
            (result.status, result.verdicts, result.errors),
            (0, ["caught by the table: Model.lean:2 < -> ≤"], ""),
        )
        result = self.measure(model)
        self.assertEqual(result.status, 1)
        self.assertEqual(result.verdicts, ["survived: Model.lean:2 < -> ≤"])

    def test_one_change_that_nothing_notices_fails_the_run(self) -> None:
        """It is enough, whatever else is caught."""
        model = ROOM.replace("count < limit", "count < limit && true") + NOTICES
        result = self.measure(model + "theorem free : room 0 1 = true := by decide\n")
        self.assertEqual((result.status, result.verdicts), (0, []))
        result = self.measure(model)
        self.assertEqual(result.status, 1)
        self.assertEqual(result.verdicts, ["survived: Model.lean:2 true -> false"])
        self.assertIn("2 caught by a proof", result.counts)

    def test_an_error_in_a_definition_asks_no_proof(self) -> None:
        """A change that is no Lean does not count, also in a last line without an end."""
        model = "def one : Fin 1 := ⟨0, by decide⟩"
        for proofs in ("lean Model.lean", "lake build"):
            for end in ("", "\n"):
                with self.subTest(proofs=proofs, end=end):
                    result = self.measure(model + end, proofs=proofs)
                    self.assertEqual(result.status, 1)
                    self.assertEqual(
                        result.verdicts,
                        ["survived: Model.lean:1 1 -> 2", "invalid: Model.lean:1 0 -> 1"],
                    )

    def test_a_table_that_lean_refuses_is_judged_by_the_place(self) -> None:
        """An error in a definition is no answer about it; one elsewhere says that it changed."""
        result = self.measure(ROOM + NOTICES, proofs="true", table="lean Model.lean", answer="")
        self.assertEqual(
            (result.status, result.verdicts),
            (0, ["caught by the table: Model.lean:2 < -> ≤"]),
        )
        model = "def none : Fin 1 := ⟨0, by decide⟩\n"
        result = self.measure(model, proofs="true", table="lean Model.lean", answer="")
        self.assertEqual(result.status, 1)
        self.assertEqual(
            result.verdicts, ["survived: Model.lean:1 1 -> 2", "invalid: Model.lean:1 0 -> 1"]
        )

    def test_an_error_outside_the_package_is_not_judged(self) -> None:
        """A file that is there says no more than a missing one about the changed definition."""
        proofs = self.with_the_file_beside()
        for name, result in {
            "proofs": self.measure(ROOM + HOLDS, proofs=proofs),
            "table": self.measure(ROOM + HOLDS, proofs="true", table=proofs, answer=""),
        }.items():
            with self.subTest(name):
                self.assertEqual((result.status, result.counts), (2, ""))
                self.assertIn("Lean names a file that is not in the package", result.errors)
                self.assertIn(f"{self.beside}:2:", result.errors)

    def test_every_place_is_looked_up_before_a_verdict(self) -> None:
        """An error in a definition of the package does not hide one that stands elsewhere."""
        model = "def one : Fin 1 := ⟨0, by decide⟩\n"
        self.beside.write_text("import Model\n#eval one\n", encoding="utf-8")
        result = self.measure(model, proofs=self.with_the_file_beside(joined=";"))
        self.assertEqual((result.status, result.counts), (2, "survived: Model.lean:1 1 -> 2"))
        self.assertRegex(result.errors, r"(?m)^Model\.lean:1:\d+: error")
        self.assertIn(f"{self.beside}:1:0: error", result.errors)

    def test_a_link_to_a_file_outside_the_package_is_outside(self) -> None:
        """The place counts and not the name under which Lean was given it."""
        (self.package / "Linked.lean").symlink_to(self.beside)
        build = "lean -o Model.olean Model.lean && LEAN_PATH=. lean Linked.lean"
        result = self.measure(ROOM + HOLDS, proofs=f"sh -c {shlex.quote(build)}")
        self.assertEqual((result.status, result.counts), (2, ""))
        self.assertIn("Linked.lean:2:", result.errors)

    def test_a_package_that_fails_by_itself_is_not_measured(self) -> None:
        """A proof that always fails would catch every change."""
        result = self.measure(ROOM + "theorem wrong : room 1 1 = true := by decide\n")
        self.assertEqual((result.status, result.counts), (2, ""))
        self.assertIn(
            "the package does not pass without a change: caught by a proof", result.errors
        )

    def test_a_definition_without_a_change_is_named_and_fails_nothing(self) -> None:
        """The result says which definitions it is silent about."""
        result = self.measure(ROOM + NOTICES + "\ndef same (a : Nat) : Nat := a\n")
        self.assertEqual(result.status, 0)
        self.assertEqual(
            result.verdicts, ["nothing to change: Model.lean:6 def same (a : Nat) : Nat := a"]
        )


if __name__ == "__main__":
    unittest.main()
