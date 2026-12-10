# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — Ruff cyclomatic complexity budget
"""Enforce exact, non-increasing Ruff C901 ceilings for Python functions."""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import TypedDict

from tools.check_structure_budget import LedgerError, read_git
from tools.structure_budget_walk import DEFAULT_MAX_COMMITS, walk_range
from tools.structure_measures import definition_units
from tools.structure_revision import read_revision_sources

ROOT = Path(__file__).resolve().parents[1]
LEDGER = "tools/complexity_budget.toml"
SOURCE = "src"
LIMIT = 10
RULE = "C901"
_COMPLEXITY = re.compile(
    r"`(?P<name>[^`]+)` is too complex \((?P<score>[0-9]+) > (?P<limit>[0-9]+)\)$"
)


class Location(TypedDict):
    """The source line reported by Ruff."""

    row: int


class Diagnostic(TypedDict):
    """Ruff diagnostic fields required for the measurement."""

    code: str
    message: str
    filename: str
    location: Location


def _function_names(path: Path, root: Path) -> dict[int, tuple[str, str]]:
    """Index qualified function keys by the definition's source line."""
    tree = ast.parse(path.read_bytes(), filename=str(path))
    return {
        node.lineno: (key, node.name)
        for key, node in definition_units(tree, path.relative_to(root).as_posix())
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _measure(root: Path) -> dict[str, int]:
    """Use Ruff to measure every Python file, independently of noqa comments."""
    if not (root / SOURCE).is_dir():
        raise LedgerError(f"source directory is missing: {SOURCE}")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--isolated",
            "--ignore-noqa",
            "--no-respect-gitignore",
            "--no-cache",
            "--select",
            RULE,
            "--config",
            'include=["*.py"]',
            "--config",
            "exclude=[]",
            "--config",
            f"lint.mccabe.max-complexity={LIMIT}",
            "--output-format",
            "json",
            SOURCE,
        ],
        cwd=root,
        capture_output=True,
        check=False,
        timeout=60,
    )
    if result.returncode not in (0, 1) or result.stderr:
        raise LedgerError(
            f"Ruff measurement failed: {result.stderr.decode(errors='replace').strip()}"
        )

    diagnostics: list[Diagnostic] = json.loads(result.stdout)
    if not isinstance(diagnostics, list) or bool(diagnostics) != (result.returncode == 1):
        raise LedgerError("Ruff returned an inconsistent measurement")
    names: dict[Path, dict[int, tuple[str, str]]] = {}
    observed: dict[str, int] = {}
    for diagnostic in diagnostics:
        path = Path(diagnostic["filename"])
        message = diagnostic["message"]
        match = _COMPLEXITY.fullmatch(message)
        if diagnostic["code"] != RULE or match is None or int(match["limit"]) != LIMIT:
            raise LedgerError(f"{path}: unexpected Ruff diagnostic: {message}")
        if path not in names:
            names[path] = _function_names(path, root)
        row = diagnostic["location"]["row"]
        # Ruff locates the identifier, which can follow a continued def line.
        definition_line = max(line for line in names[path] if line <= row)
        key, name = names[path][definition_line]
        if match["name"] != name or key in observed:
            raise LedgerError(f"{key}: Ruff diagnostic could not be bound to a unique definition")
        observed[key] = int(match["score"])
    return observed


def _measure_revision(root: Path, revision: str) -> dict[str, int]:
    """Measure committed Python blobs without switching the current checkout."""
    sources = read_revision_sources(root, revision, (SOURCE,))
    if not sources:
        raise LedgerError(f"{revision}: no committed Python sources under {SOURCE}")
    with tempfile.TemporaryDirectory(prefix="synapse-complexity-") as temporary:
        checkout = Path(temporary).resolve()
        for name, content in sources.items():
            path = checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return _measure(checkout)


def _parse_ledger(text: str) -> dict[str, int]:
    """Read exact scores above the fixed threshold from the ledger."""
    data = tomllib.loads(text)
    limit = data.get("max_complexity")
    if set(data) != {"max_complexity", "ceilings"} or not isinstance(limit, int) or limit != LIMIT:
        raise LedgerError(f"{LEDGER}: max_complexity must be {LIMIT} and ceilings must be present")
    ceilings = data["ceilings"]
    if not isinstance(ceilings, dict):
        raise LedgerError(f"{LEDGER}: ceilings must be a table")
    scores: dict[str, int] = {}
    for key, score in ceilings.items():
        if not isinstance(score, int) or score <= LIMIT:
            raise LedgerError(f"{LEDGER}: {key} must have an integer score above {LIMIT}")
        scores[key] = score
    return scores


def _git(root: Path, *arguments: str) -> str:
    """Read Git state and treat lookup errors as gate failures."""
    result = read_git(root, *arguments)
    if result.returncode:
        raise LedgerError(f"git {arguments[0]} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def _ledger_at(root: Path, revision: str) -> dict[str, int] | None:
    """Read a revision's ledger, returning None only for a pre-adoption tree."""
    if not _git(root, "ls-tree", "--name-only", revision, "--", LEDGER):
        return None
    return _parse_ledger(_git(root, "show", f"{revision}:{LEDGER}"))


def _judge(
    label: str, declared: dict[str, int], measured: dict[str, int], previous: dict[str, int]
) -> bool:
    """Require every declared figure to be observed and no ceiling to rise."""
    problems = []
    for key in sorted(declared.keys() | measured.keys()):
        recorded = declared.get(key, LIMIT)
        observed = measured.get(key, LIMIT)
        prior = previous.get(key, LIMIT)
        if observed != recorded:
            measurement = f"at most {LIMIT}" if observed == LIMIT else str(observed)
            problems.append(f"{key}: measured {measurement}, recorded {recorded}")
        if max(observed, recorded) > prior:
            problems.append(f"{key}: ceiling rose from {prior} to {max(observed, recorded)}")
    for problem in problems:
        print(f"{label}: {problem}")
    if not problems:
        print(f"{label}: complexity budget holds ({len(declared)} ceilings, limit {LIMIT})")
    return not problems


def _check_revision(root: Path, revision: str) -> bool:
    """Check a committed budget against the source and its first parent."""
    ancestry = _git(root, "rev-list", "--parents", "-n", "1", revision).split()
    parent = ancestry[1] if len(ancestry) > 1 else None
    declared = _ledger_at(root, revision)
    previous = _ledger_at(root, parent) if parent else None
    if declared is None:
        if previous is not None:
            raise LedgerError(f"{revision}: removed {LEDGER}")
        print(f"{revision}: predates the complexity budget")
        return True
    measured = _measure_revision(root, revision)
    if previous is None:
        previous = _measure_revision(root, parent) if parent else measured
    return _judge(revision, declared, measured, previous)


def _print_report(root: Path) -> None:
    """Print the measured policy and sorted table for review."""
    measured = _measure(root)
    print(f"max_complexity = {LIMIT}\n\n[ceilings]")
    for key, score in sorted(measured.items()):
        print(f"{json.dumps(key)} = {score}")


def main(argv: list[str] | None = None) -> int:
    """Check the working tree or a committed range, or report measured ceilings."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline", metavar="REV", help="compare the working tree with REV")
    mode.add_argument("--report", action="store_true", help="print measured ceilings as TOML")
    mode.add_argument("--walk-from", metavar="REV", help="check each pushed commit")
    parser.add_argument("--to", metavar="REV", default="HEAD")
    parser.add_argument("--default-branch", metavar="REF")
    args = parser.parse_args(argv)
    try:
        if args.report:
            _print_report(ROOT)
            return 0
        if args.walk_from is not None:
            revisions = walk_range(
                ROOT,
                args.walk_from,
                args.to,
                default_branch=args.default_branch,
                max_commits=DEFAULT_MAX_COMMITS,
            )
            results = [_check_revision(ROOT, revision) for revision in revisions]
            return int(not all(results))
        baseline = _git(ROOT, "rev-parse", "--verify", f"{args.baseline or 'HEAD'}^{{commit}}")
        declared = _parse_ledger((ROOT / LEDGER).read_text(encoding="utf-8"))
        previous = _ledger_at(ROOT, baseline)
        if previous is None:
            previous = _measure_revision(ROOT, baseline)
        return int(not _judge("worktree", declared, _measure(ROOT), previous))
    except (
        LedgerError,
        ValueError,
        TypeError,
        KeyError,
        OSError,
        SyntaxError,
        subprocess.SubprocessError,
    ) as error:
        print(f"complexity budget cannot be judged: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
