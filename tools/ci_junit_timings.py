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


class _JUnitDurations:
    """Accumulate executed timings and reconcile the separate collection reports."""

    def __init__(self, selected: Sequence[str], collection_skipped: Sequence[str]) -> None:
        """Bind both groups of cases to their independently recorded module counts."""
        self.expected_tests = _module_counts(selected)
        self.expected_collection_skips = _module_counts(collection_skipped)
        self._dotted_modules = sorted(
            (
                (module.removesuffix(".py").replace("/", "."), module)
                for module in self.expected_tests
            ),
            key=lambda pair: len(pair[0]),
            reverse=True,
        )
        self.recorded_tests: Counter[str] = Counter()
        self.recorded_collection_skips: Counter[str] = Counter()
        self.durations: dict[str, float] = {}
        self._elements: list[str] = []
        self._case: dict[str, str] | None = None
        self._case_children = 0
        self._collection_skip = False

    def open_tag(self, tag: str, attributes: dict[str, str]) -> None:
        """Capture a testcase and recognise pytest's direct collection skip marker."""
        if not self._elements and tag != "testsuites":
            raise ValueError("invalid JUnit document")
        if tag in {"failure", "error"}:
            raise ValueError("JUnit report contains a failed testcase")
        if tag == "testcase":
            if self._elements != ["testsuites", "testsuite"]:
                raise ValueError("invalid JUnit testcase position")
            self._case = attributes
            self._case_children = 0
            self._collection_skip = False
        elif self._elements[-1:] == ["testcase"]:
            self._case_children += 1
            if tag == "skipped" and attributes == {"message": "collection skipped"}:
                self._collection_skip = True
        self._elements.append(tag)

    def close_tag(self, tag: str) -> None:
        """Count a complete testcase after its outcome is known."""
        self._elements.pop()
        if tag == "testcase":
            assert self._case is not None
            self._record_case(self._case)
            self._case = None

    def _case_module(self, attributes: dict[str, str]) -> str:
        """Name the selected module that collected a testcase.

        The xunit1 ``file`` attribute is where the test function is defined. A
        test class built elsewhere, such as the ``TestCase`` of a Hypothesis
        stateful machine, reports that library's file, while ``classname`` still
        follows the collecting module's node ID. Such a case is attributed to the
        longest selected module whose dotted name prefixes its ``classname``.
        """
        module = attributes.get("file", "").replace("\\", "/")
        if module in self.expected_tests or module in self.expected_collection_skips:
            return module
        classname = attributes.get("classname", "")
        for dotted, selected in self._dotted_modules:
            if classname == dotted or classname.startswith(f"{dotted}."):
                return selected
        return module

    def _record_case(self, attributes: dict[str, str]) -> None:
        """Reconcile a discovery skip or include a real test's duration."""
        module = self._case_module(attributes)
        raw_seconds = attributes.get("time")
        if not module or raw_seconds is None:
            raise ValueError("unexpected JUnit testcase")
        if self._collection_skip:
            self._record_collection_skip(module, raw_seconds)
            return
        if module not in self.expected_tests:
            raise ValueError("unexpected JUnit testcase")
        seconds = validate_module_durations({module: float(raw_seconds)})[module]
        self.recorded_tests[module] += 1
        self.durations[module] = self.durations.get(module, 0.0) + seconds

    def _record_collection_skip(self, module: str, raw_seconds: str) -> None:
        """Require each zero-duration collection record to match a skipped collector."""
        if (
            self._case_children != 1
            or float(raw_seconds) != 0
            or self.recorded_collection_skips[module] >= self.expected_collection_skips[module]
        ):
            raise ValueError("unexpected JUnit collection skip")
        self.recorded_collection_skips[module] += 1

    def verified_durations(self) -> dict[str, float]:
        """Publish timing only when all independently recorded cases agree."""
        if self.recorded_collection_skips != self.expected_collection_skips:
            raise ValueError("JUnit collection skips disagree with the worker receipt")
        if self.recorded_tests != self.expected_tests:
            raise ValueError("JUnit module counts disagree with completed tests")
        return validate_module_durations(self.durations)


def _module_counts(nodes: Sequence[str]) -> Counter[str]:
    """Count pytest node IDs by their POSIX module name."""
    return Counter(node.split("::", 1)[0] for node in nodes)


def read_junit_durations(
    path: Path, selected: Sequence[str], collection_skipped: Sequence[str] = ()
) -> dict[str, float]:
    """Match a pytest xunit1 report's case counts to the actual worker receipt.

    Parameters
    ----------
    path : pathlib.Path
        Bounded xunit1 report emitted with total testcase duration.
    selected : sequence of str
        All successfully completed node IDs from an independently checked receipt.
    collection_skipped : sequence of str, optional
        Actual skipped collector IDs in the same worker receipt. Pytest emits
        these as separate zero-duration cases.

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
    if len(set(collection_skipped)) != len(collection_skipped):
        raise ValueError("invalid JUnit collection skips")
    report = _JUnitDurations(selected, collection_skipped)

    def reject_doctype(*_args: object) -> None:
        """Reject document declarations and their entity definitions."""
        raise ValueError("JUnit documents cannot declare a document type")

    parser = ParserCreate(encoding="UTF-8")
    parser.StartElementHandler = report.open_tag
    parser.EndElementHandler = report.close_tag
    parser.StartDoctypeDeclHandler = reject_doctype
    try:
        parser.Parse(payload, True)
    except ExpatError as error:
        raise ValueError("invalid JUnit XML") from error
    return report.verified_durations()


def verified_junit_durations(value: object, selected: Sequence[str]) -> dict[str, float]:
    """Bind stored JUnit weights to the exact receipt's completed module set."""
    durations = validate_module_durations(value)
    if set(durations) != {node.split("::", 1)[0] for node in selected}:
        raise ValueError("JUnit history does not describe the completed modules")
    return durations
