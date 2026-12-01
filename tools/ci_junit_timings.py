# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — qualified pytest JUnit duration evidence
"""Recover measured module durations from a completed worker's JUnit artifact."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from xml.parsers.expat import ExpatError, ParserCreate

from tools.pytest_shard_schedule import validate_module_durations

_MAX_BYTES = 64 * 1024 * 1024


def read_junit_durations(path: Path, selected: Sequence[str]) -> dict[str, float]:
    """Match a pytest xunit1 report's case counts to the actual worker receipt.

    Parameters
    ----------
    path : pathlib.Path
        Bounded xunit1 report emitted with total testcase duration.
    selected : sequence of str
        All successfully completed node IDs from an independently checked receipt.

    Returns
    -------
    dict[str, float]
        Finite total reported seconds for each completed module.

    Raises
    ------
    OSError
        If the report file cannot be read.
    ValueError
        If the report does not account for the receipt's exact module counts
        or carries invalid XML, an unsuccessful case or a malformed duration.
    """
    if path.is_symlink() or not path.is_file():
        raise ValueError("JUnit report must be an ordinary file")
    with path.open("rb") as stream:
        payload = stream.read(_MAX_BYTES + 1)
    if len(payload) > _MAX_BYTES:
        raise ValueError("JUnit report exceeds its byte budget")
    if not selected or len(set(selected)) != len(selected):
        raise ValueError("invalid JUnit selection")
    expected = Counter(node.split("::", 1)[0] for node in selected)
    counted: Counter[str] = Counter()
    durations: dict[str, float] = {}
    seen_root = False

    def collect(tag: str, attributes: dict[str, str]) -> None:
        """Read pytest case attributes and refuse reported failures."""
        nonlocal seen_root
        if not seen_root:
            if tag != "testsuites":
                raise ValueError("invalid JUnit document")
            seen_root = True
        if tag in {"failure", "error"}:
            raise ValueError("JUnit report contains a failed testcase")
        if tag != "testcase":
            return
        module = attributes.get("file", "").replace("\\", "/")
        raw_seconds = attributes.get("time")
        if module not in expected or raw_seconds is None:
            raise ValueError("unexpected JUnit testcase")
        seconds = validate_module_durations({module: float(raw_seconds)})[module]
        counted[module] += 1
        durations[module] = durations.get(module, 0.0) + seconds

    def reject_doctype(*_args: object) -> None:
        """Reject document declarations and their entity definitions."""
        raise ValueError("JUnit documents cannot declare a document type")

    parser = ParserCreate(encoding="UTF-8")
    parser.StartElementHandler = collect
    parser.StartDoctypeDeclHandler = reject_doctype
    try:
        parser.Parse(payload, True)
    except ExpatError as error:
        raise ValueError("invalid JUnit XML") from error
    if counted != expected:
        raise ValueError("JUnit module counts disagree with completed tests")
    return validate_module_durations(durations)


def verified_junit_durations(value: object, selected: Sequence[str]) -> dict[str, float]:
    """Bind stored JUnit weights to the exact receipt's completed module set."""
    durations = validate_module_durations(value)
    if set(durations) != {node.split("::", 1)[0] for node in selected}:
        raise ValueError("JUnit history does not describe the completed modules")
    return durations
