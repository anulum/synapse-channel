# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — every claimed Lean theorem rests only on Lean's standard axioms
"""Check the Lean proofs in ``formal/lean`` for anything the kernel did not prove.

``formal/lean/Axioms.lean`` names every claimed theorem with ``#print axioms``; CI
runs it with ``lake env lean Axioms.lean`` and passes the output here. A claimed
theorem fails when it is missing from the output or depends on any axiom outside
``propext``, ``Classical.choice`` and ``Quot.sound``: that refuses ``sorryAx``,
``Lean.ofReduceBool`` (which ``native_decide`` brings in) and any home-made axiom.
The Lean sources fail when they use ``sorry``, ``admit`` or ``native_decide``, or
declare an ``axiom``.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Mapping
from pathlib import Path

ALLOWED_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})
_CLAIM = re.compile(r"^#print axioms (\S+)\s*$", re.MULTILINE)
_REPORT = re.compile(
    r"'(?P<name>[^']+)' (?:depends on axioms: \[(?P<axioms>[^\]]*)\]|does not depend on any axioms)"
)
_FORBIDDEN = re.compile(
    r"\b(?:sorry|admit|native_decide)\b|^\s*(?:private\s+|protected\s+)?axiom\s", re.MULTILINE
)


def claimed_theorems(axioms_source: str) -> list[str]:
    """Return the theorem names ``Axioms.lean`` prints, in order."""
    return _CLAIM.findall(axioms_source)


def parse_report(report: str) -> dict[str, frozenset[str]]:
    """Map each theorem in a ``#print axioms`` report to the axioms it depends on."""
    found: dict[str, frozenset[str]] = {}
    for match in _REPORT.finditer(report):
        axioms = match.group("axioms") or ""
        found[match.group("name")] = frozenset(
            name for name in (part.strip() for part in axioms.split(",")) if name
        )
    return found


def problems(report: str, axioms_source: str, sources: Mapping[str, str]) -> list[str]:
    """Return every reason the proofs are not kernel-only; empty when they all are.

    Parameters
    ----------
    report : str
        The output of ``lake env lean Axioms.lean``.
    axioms_source : str
        The text of ``Axioms.lean``.
    sources : Mapping[str, str]
        Every Lean source to scan, by path, except ``Axioms.lean`` itself.

    Returns
    -------
    list[str]
        One line per problem.
    """
    claimed = claimed_theorems(axioms_source)
    found = parse_report(report)
    issues: list[str] = []
    if not claimed:
        issues.append("Axioms.lean claims no theorem")
    for name in claimed:
        if name not in found:
            issues.append(f"{name}: missing from the axiom report")
        elif extra := sorted(found[name] - ALLOWED_AXIOMS):
            issues.append(f"{name}: depends on {', '.join(extra)}")
    for path, text in sorted(sources.items()):
        for match in _FORBIDDEN.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            issues.append(f"{path}:{line}: {match.group(0).strip()}")
    return issues


def main(argv: list[str] | None = None) -> int:
    """Check one axiom report against ``Axioms.lean`` and the sources under ``--root``."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path("formal/lean"))
    args = parser.parse_args(argv)
    axioms_path = args.root / "Axioms.lean"
    sources = {
        str(path.relative_to(args.root)): path.read_text(encoding="utf-8")
        for path in sorted(args.root.rglob("*.lean"))
        if path != axioms_path and ".lake" not in path.parts
    }
    issues = problems(
        args.report.read_text(encoding="utf-8"), axioms_path.read_text(encoding="utf-8"), sources
    )
    for issue in issues:
        print(issue, file=sys.stderr)
    if issues:
        return 1
    count = len(claimed_theorems(axioms_path.read_text(encoding="utf-8")))
    print(f"{count} theorems, kernel axioms only")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
