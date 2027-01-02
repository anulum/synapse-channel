# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — mutation tests of the definitions that the Lean proofs speak about
"""Change the definitions of a Lean package, one place at a time, and see what notices it.

The package is copied to a temporary directory with what Lake has built, and each mutant of
``tools/lean_mutants.py`` is written there, one at a time. ``--proofs`` builds the proofs.
When they still hold, ``--table`` prints what the definitions compute, and the answer has to
differ from the committed file ``--expected``. A package without a table leaves both away.

A change is caught by a proof or by the table. It is invalid when Lean reports an error in a
definition, so that no proof was asked. It survives when nothing notices it. It is unknown when
a command exceeds the time limit, and without an answer when the table command fails and Lean
names no error. The run fails when a change survives, is unknown or has no answer. A definition
in which ``tools/lean_mutants.py`` knows nothing to change is named and does not fail the run.
This module needs Python's own library alone and a POSIX system.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final, NamedTuple

from tools.lean_mutants import definition_lines, definitions_without_a_change, lean_mutants

PROOF: Final = "caught by a proof"
TABLE: Final = "caught by the table"
INVALID: Final = "invalid"
SURVIVED: Final = "survived"
UNKNOWN: Final = "unknown"
UNANSWERED: Final = "without an answer"

_ERROR: Final = re.compile(
    r"^(?:error: (?P<lake>[^:\n]+\.lean):(?P<lake_line>\d+):\d+:"
    r"|(?P<lean>[^:\n]+\.lean):(?P<lean_line>\d+):\d+: error\b)",
    re.MULTILINE,
)
"""An error with its place, as Lake passes it on and as Lean itself writes it."""


class GateError(Exception):
    """The package cannot be measured."""


class Checks(NamedTuple):
    """The commands that look at a changed package, and what the second one has to print.

    ``table`` is empty in a package that has no such answer.
    """

    proofs: tuple[str, ...]
    table: tuple[str, ...]
    expected: str
    timeout: float


class Verdict(NamedTuple):
    """What became of one change."""

    module: str
    line: int
    change: str
    status: str


def _output(package: Path, command: Sequence[str], timeout: float) -> tuple[int | None, str, str]:
    """Return the exit status and the two outputs of a command, without a status after the limit."""
    # The command gets a session of its own, so that the limit ends Lean as well as Lake.
    with subprocess.Popen(
        command,
        cwd=package,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
    ) as running:
        try:
            output, errors = running.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None, "", ""
        finally:
            if running.returncode is None:
                os.killpg(running.pid, signal.SIGKILL)
    return running.returncode, output, errors


def _in_a_definition(package: Path, report: str) -> bool:
    """Return whether Lean reports an error in a definition of the package.

    Every place has to be a file of the package. An error elsewhere, in a file that is there or
    not, could come from a changed definition, so nobody may take it for an error of a proof.
    """
    root = package.resolve()
    places = [
        (
            (root / (found["lake"] or found["lean"])).resolve(),
            found["lake_line"] or found["lean_line"],
        )
        for found in _ERROR.finditer(report)
    ]
    if not all(path.is_relative_to(root) and path.is_file() for path, _ in places):
        raise GateError(f"Lean names a file that is not in the package:\n{report}")
    return any(
        int(line) in definition_lines(path.read_text(encoding="utf-8")) for path, line in places
    )


def _status(package: Path, checks: Checks) -> str:
    """Return what the two commands say about the package as it is."""
    code, output, errors = _output(package, checks.proofs, checks.timeout)
    if code is None:
        return UNKNOWN
    if code != 0:
        report = f"{output}\n{errors}"
        if _ERROR.search(report) is None:
            raise GateError(f"{shlex.join(checks.proofs)} names no error of Lean:\n{report}")
        return INVALID if _in_a_definition(package, report) else PROOF
    if not checks.table:
        return SURVIVED
    code, output, errors = _output(package, checks.table, checks.timeout)
    if code is None:
        return UNKNOWN
    if code != 0:
        report = f"{output}\n{errors}"
        if _ERROR.search(report) is None:
            return UNANSWERED
        return INVALID if _in_a_definition(package, report) else TABLE
    return SURVIVED if output == checks.expected else TABLE


def _targets(work: Path, modules: Sequence[Path]) -> list[tuple[Path, Path]]:
    """Return each module with the file of the copy that a run writes.

    An absolute path, one that leaves the copy and a link could name a file of the package
    itself or of anybody else, so they are refused before the first change.
    """
    targets = [(module, work / module) for module in modules]
    for module, target in targets:
        if module.is_absolute() or target.resolve() != target or not target.is_file():
            raise GateError(f"{module} is no ordinary file of the package")
    return targets


def verdicts(package: Path, modules: Sequence[Path], checks: Checks) -> Iterator[Verdict]:
    """Change the definitions of some modules in one place at a time and yield each outcome.

    Parameters
    ----------
    package : Path
        Directory of the package, which is only read.
    modules : Sequence[Path]
        The modules to change, relative to the package.
    checks : Checks
        The commands that look at each changed package.

    Yields
    ------
    Verdict
        One for each change, in the order of the modules and of their text.

    Raises
    ------
    GateError
        A module is no ordinary file of the package, the package does not pass its own checks
        without a change, or a command fails without an error of Lean.
    """
    with tempfile.TemporaryDirectory(prefix="synapse-lean-mutants-") as scratch:
        work = Path(scratch).resolve() / package.resolve().name
        shutil.copytree(package, work, symlinks=True)
        targets = _targets(work, modules)
        if (before := _status(work, checks)) != SURVIVED:
            raise GateError(f"the package does not pass without a change: {before}")
        for module, target in targets:
            source = target.read_text(encoding="utf-8")
            for mutant in lean_mutants(source):
                target.write_text(mutant.source, encoding="utf-8")
                yield Verdict(module.as_posix(), mutant.line, mutant.change, _status(work, checks))
            target.write_text(source, encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    """Measure one package.

    Parameters
    ----------
    argv : Sequence[str] | None, default=None
        Arguments of the command, or those of the process.

    Returns
    -------
    int
        0 when every change is caught, 1 when one is not, 2 when the package cannot be measured.
    """
    parser = argparse.ArgumentParser(description="Mutation tests of Lean definitions.")
    parser.add_argument("modules", nargs="+", type=Path, help="modules, relative to the package")
    parser.add_argument("--package", type=Path, required=True, help="directory of the package")
    parser.add_argument("--proofs", required=True, help="command that builds the proofs")
    parser.add_argument("--table", default="", help="command that prints what they compute")
    parser.add_argument("--expected", type=Path, help="its committed answer, in the package")
    parser.add_argument("--timeout", type=float, default=600.0, help="seconds for one command")
    arguments = parser.parse_args(argv)
    if bool(arguments.table) != (arguments.expected is not None):
        parser.error("--table and --expected belong together")
    counts: Counter[str] = Counter()
    expected = arguments.expected and arguments.package / arguments.expected
    try:
        checks = Checks(
            tuple(shlex.split(arguments.proofs)),
            tuple(shlex.split(arguments.table)),
            expected.read_text(encoding="utf-8") if expected else "",
            arguments.timeout,
        )
        for module in arguments.modules:
            source = (arguments.package / module).read_text(encoding="utf-8")
            for line, text in definitions_without_a_change(source):
                print(f"nothing to change: {module.as_posix()}:{line} {text}")
        for verdict in verdicts(arguments.package, arguments.modules, checks):
            counts[verdict.status] += 1
            if verdict.status != PROOF:
                print(f"{verdict.status}: {verdict.module}:{verdict.line} {verdict.change}")
    except (GateError, OSError, UnicodeDecodeError) as error:
        print(f"lean mutation gate: {error}", file=sys.stderr)
        return 2
    print(
        ", ".join(
            f"{counts[name]} {name}"
            for name in (PROOF, TABLE, INVALID, SURVIVED, UNKNOWN, UNANSWERED)
        )
    )
    if counts[PROOF] + counts[TABLE] == 0:
        print("lean mutation gate: no change could be measured", file=sys.stderr)
        return 1
    return 1 if counts[SURVIVED] or counts[UNKNOWN] or counts[UNANSWERED] else 0


if __name__ == "__main__":
    sys.exit(main())
