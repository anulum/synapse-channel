# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — execution-witnessed qualification receipts
"""Verify a qualification receipt against the artefact and the test report.

A receipt is a profile of the evidence-bundle contract. Verification is
offline: it recomputes the wheel digest or the git tree, the test-report
digest, and the signature-suite signature. A receipt from one platform never
qualifies another. No network call is made and no dependency is added.
"""

from __future__ import annotations

import hashlib
import xml.parsers.expat as expat
from abc import abstractmethod
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

from synapse_channel.core.aef_canonical import AefCanonicalizationError, canonical_json
from synapse_channel.core.signature_suite import (
    SUITES,
    SignatureSuiteError,
    b64,
    unb64,
    verify,
)

CONTRACT = "synapse.evidence-bundle.v1"
"""Evidence-bundle contract every qualification receipt carries."""

PROFILE = "synapse.qualification-receipt.v1"
"""Profile name of an execution-witnessed qualification receipt."""

SUITE_CONTRACT = "synapse.signature-suite.v1"
"""Signature object contract."""

DOMAIN = "synapse.qualification-receipt.v1"
"""Domain mixed into the signature-suite preimage."""

CRITICAL = (
    "capability",
    "platform",
    "artefact",
    "tests",
    "result",
    "signature",
)
"""Members a receipt must list as critical."""

_HEX = frozenset("0123456789abcdef")


@dataclass(frozen=True)
class QualificationVerdict:
    """Whether a receipt verifies, and the reason when it does not."""

    verified: bool
    reason: str


def _refused(reason: str) -> QualificationVerdict:
    """Return a refusal."""
    return QualificationVerdict(False, reason)


def _plain(value: object) -> str | None:
    """Return ``value`` when it is a non-empty string without control characters."""
    if not isinstance(value, str) or not value.strip():
        return None
    if any(ord(character) < 32 for character in value):
        return None
    return value


def _hex_text(value: object, size: int) -> str | None:
    """Return ``value`` when it is ``size`` lowercase hex characters."""
    if not isinstance(value, str) or len(value) != size:
        return None
    if any(character not in _HEX for character in value):
        return None
    return value


def _epoch_ms(value: object) -> bool:
    """Return whether ``value`` is a non-negative integer millisecond timestamp."""
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return value >= 0


def _platform_os(value: object) -> str | None:
    """Return the operating-system name when the platform table is well formed."""
    if not isinstance(value, dict):
        return None
    system = _plain(value.get("os"))
    architecture = _plain(value.get("architecture"))
    interpreter = _plain(value.get("interpreter"))
    if system is None or architecture is None or interpreter is None:
        return None
    return system


def _node_ids(value: object) -> tuple[str, ...] | None:
    """Return the receipt's test node ids when every one is plain text."""
    if not isinstance(value, list) or not value:
        return None
    names: list[str] = []
    for item in value:
        name = _plain(item)
        if name is None:
            return None
        names.append(name)
    return tuple(names)


def _allowlist(value: object) -> frozenset[str] | None:
    """Return a pinned skip allowlist, or an empty set when it is absent."""
    if value is None:
        return frozenset()
    if not isinstance(value, list):
        return None
    names: list[str] = []
    for item in value:
        name = _plain(item)
        if name is None:
            return None
        names.append(name)
    return frozenset(names)


def _produced_by(value: object) -> bool:
    """Return whether the producer is a seat or an https run with a subject."""
    if not isinstance(value, dict):
        return False
    seat = value.get("seat")
    if seat is not None:
        return _plain(seat) is not None and set(value) == {"seat"}
    url = _plain(value.get("url"))
    subject = _plain(value.get("oidc"))
    if url is None or subject is None or set(value) != {"url", "oidc"}:
        return False
    return url.startswith("https://") and len(url) > len("https://")


def _artefact_fields(value: object) -> tuple[str, str] | str:
    """Return ``(kind, digest)`` or a refusal reason."""
    if not isinstance(value, dict):
        return "the artefact must be a table"
    kind = value.get("kind")
    if kind == "wheel" and set(value) == {"kind", "wheel_sha256"}:
        digest = _hex_text(value.get("wheel_sha256"), 64)
        if digest is None:
            return "wheel_sha256 must be 64 lowercase hex characters"
        return ("wheel", digest)
    if kind == "commit" and set(value) == {"kind", "git_tree_oid"}:
        digest = _hex_text(value.get("git_tree_oid"), 40)
        if digest is None:
            return "git_tree_oid must be 40 lowercase hex characters"
        return ("commit", digest)
    if kind == "wheel":
        return "a wheel receipt must carry wheel_sha256"
    return "the artefact kind must be wheel or commit"


def _tests_fields(value: object) -> tuple[tuple[str, ...], str, frozenset[str]] | str:
    """Return node ids, the report digest and the skip allowlist, or a reason."""
    if not isinstance(value, dict):
        return "the tests record must be a table"
    names = _node_ids(value.get("node_ids"))
    digest = _hex_text(value.get("junit_digest"), 64)
    allowed = _allowlist(value.get("skip_allowlist"))
    if names is None or digest is None or allowed is None:
        return "the tests record must name node ids and a 64-hex report digest"
    return (names, digest, allowed)


def _signature_fields(value: object) -> tuple[str, bytes] | str:
    """Return the suite name and signature bytes, or a reason."""
    if not isinstance(value, dict):
        return "the signature must be a table"
    if value.get("contract") != SUITE_CONTRACT:
        return "the signature is not a signature-suite object"
    suite = value.get("suite")
    if not isinstance(suite, str) or suite not in SUITES:
        return "the signature suite is unknown"
    try:
        raw = unb64(value.get("value"), "signature")
    except SignatureSuiteError:
        return "the signature does not verify"
    return (suite, raw)


def _shape(document: object) -> dict[str, object] | str:
    """Return the receipt table when its contract shape is acceptable."""
    if not isinstance(document, dict):
        return "a receipt must be a JSON object"
    if document.get("contract") != CONTRACT or document.get("profile") != PROFILE:
        return "the receipt is not a qualification profile of the evidence bundle"
    if document.get("critical") != list(CRITICAL):
        return "the receipt critical list is not the qualification profile"
    if _plain(document.get("capability")) is None:
        return "the capability must be a non-empty string"
    if _platform_os(document.get("platform")) is None:
        return "the platform must name an operating system, architecture and interpreter"
    if not _epoch_ms(document.get("produced_at_ms")):
        return "produced_at_ms must be an integer number of milliseconds"
    if not _produced_by(document.get("produced_by")):
        return "produced_by must be a seat or an https run with a subject"
    if document.get("result") not in {"pass", "fail"}:
        return "the result must be pass or fail"
    if _hex_text(document.get("gate_log_digest"), 64) is None:
        return "gate_log_digest must be 64 lowercase hex characters"
    return document


def _signed_message(document: dict[str, object]) -> bytes | str:
    """Return the canonical bytes covered by the signature."""
    unsigned = {key: value for key, value in document.items() if key != "signature"}
    try:
        return canonical_json(unsigned)
    except AefCanonicalizationError:
        return "the receipt is not canonical JSON"


class _CommandResult(Protocol):
    """Return code and text captured from one git command."""

    returncode: int
    stdout: str


class _GitRunner(Protocol):
    """A command runner with the same keywords as a captured text process."""

    @abstractmethod
    def __call__(
        self,
        argv: Sequence[str],
        *,
        check: bool,
        capture_output: bool,
        text: bool,
    ) -> _CommandResult:
        """Run one command and return its code and text."""


class _UnsafeMarkup(Exception):
    """The report declared a document type or an entity."""


@dataclass
class _XmlNode:
    """One element read from a test report."""

    tag: str
    attrs: dict[str, str]
    children: list[_XmlNode]

    def get(self, name: str) -> str | None:
        """Return one attribute value."""
        return self.attrs.get(name)

    def __iter__(self) -> Iterator[_XmlNode]:
        """Iterate the direct children."""
        return iter(self.children)

    def iter(self, tag: str) -> Iterator[_XmlNode]:
        """Yield this element and its descendants when the tag matches."""
        if self.tag == tag:
            yield self
        for child in self.children:
            yield from child.iter(tag)


class _Markup:
    """Collect elements and refuse a document type or an entity declaration."""

    def __init__(self) -> None:
        self.stack: list[_XmlNode] = []
        self.root: _XmlNode | None = None
        self.unsafe = False

    def start(self, tag: str, attrs: dict[str, str]) -> None:
        """Push one element."""
        node = _XmlNode(tag, dict(attrs), [])
        if self.stack:
            self.stack[-1].children.append(node)
        else:
            self.root = node
        self.stack.append(node)

    def end(self, _tag: str) -> None:
        """Pop the element that just closed."""
        self.stack.pop()

    def doctype(self, *_args: object) -> None:
        """Remember that the report declared a document type."""
        self.unsafe = True

    def entity(self, *_args: object) -> None:
        """Stop before an entity declaration can expand."""
        raise _UnsafeMarkup


def _junit_root(text: str) -> _XmlNode | str:
    """Parse a report, refusing a document type or an entity declaration."""
    builder = _Markup()
    parser = expat.ParserCreate()
    parser.StartElementHandler = builder.start
    parser.EndElementHandler = builder.end
    parser.StartDoctypeDeclHandler = builder.doctype
    parser.EntityDeclHandler = builder.entity
    try:
        parser.Parse(text, True)
    except _UnsafeMarkup:
        return "the test report is not a safe document"
    except expat.ExpatError:
        return "the test report is not a JUnit document"
    if builder.unsafe:
        return "the test report is not a safe document"
    return cast(_XmlNode, builder.root)


def _marked(text: str) -> bool:
    """Return whether the text names a document type or an entity."""
    lowered = text.lower()
    return "<!doctype" in lowered or "<!entity" in lowered


def _count(value: str | None) -> int | None:
    """Return a non-negative integer attribute, or None when it is not one."""
    if value is None:
        return 0
    if not value.isdigit():
        return None
    return int(value)


def _suites(root: _XmlNode) -> list[_XmlNode] | str:
    """Return the test-suite elements, refusing an unexpected root."""
    if root.tag == "testsuite":
        return [root]
    if root.tag == "testsuites":
        return [child for child in root if child.tag == "testsuite"]
    return "the test report is not a JUnit document"


def _case_names(suites: list[_XmlNode], *, skipped: bool) -> tuple[str, ...] | str:
    """Return testcase names, optionally only the skipped ones."""
    names: list[str] = []
    for suite in suites:
        for case in suite.iter("testcase"):
            is_skipped = any(child.tag == "skipped" for child in case)
            if is_skipped != skipped:
                continue
            name = case.get("name")
            if not isinstance(name, str) or _plain(name) is None:
                return "a test case has no name"
            names.append(name)
    return tuple(names)


def _attribute_problem(attribute: str, count: int, allowed: frozenset[str]) -> str | None:
    """Return why one JUnit count is not acceptable."""
    if attribute == "skipped":
        if count != 0 and not allowed:
            return "the test report skipped a test"
        return None
    if count != 0:
        return "the test report did not pass"
    return None


def _suite_problem(suite: _XmlNode, allowed: frozenset[str]) -> str | None:
    """Return why one test suite's counts are not acceptable."""
    for attribute in ("failures", "errors", "skipped"):
        count = _count(suite.get(attribute))
        if count is None:
            return "the test report counts are not integers"
        problem = _attribute_problem(attribute, count, allowed)
        if problem is not None:
            return problem
    return None


def _parsed_report(report: bytes, digest: str) -> _XmlNode | str:
    """Return the report element, or why these bytes cannot be accepted."""
    try:
        text = report.decode("utf-8")
    except UnicodeDecodeError:
        return "the test report is not UTF-8"
    parsed = _junit_root(text)
    if parsed == "the test report is not a safe document":
        return parsed
    if hashlib.sha256(report).hexdigest() != digest:
        return "the test report digest does not match the receipt"
    if _marked(text):
        return "the test report is not a safe document"
    return parsed


def _report_problem(
    report: bytes,
    node_ids: tuple[str, ...],
    digest: str,
    allowed: frozenset[str],
) -> str | None:
    """Return why the JUnit report does not match the receipt."""
    parsed = _parsed_report(report, digest)
    if isinstance(parsed, str):
        return parsed
    suites = _suites(parsed)
    if isinstance(suites, str):
        return suites
    for suite in suites:
        problem = _suite_problem(suite, allowed)
        if problem is not None:
            return problem
    executed = _case_names(suites, skipped=False)
    skipped_names = _case_names(suites, skipped=True)
    if isinstance(executed, str):
        return executed
    if isinstance(skipped_names, str):
        return skipped_names
    if not executed:
        return "the test report executed no test"
    if executed != node_ids:
        return "the test report does not name the receipt's tests"
    if allowed and frozenset(skipped_names) != allowed:
        return "the test report skipped a test outside the allowlist"
    return None


def _git(runner: _GitRunner, directory: Path, *args: str) -> _CommandResult:
    """Run one git command in ``directory`` and capture its text."""
    return runner(
        ["git", "-C", str(directory), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def _tree_oid(directory: Path, runner: _GitRunner | None) -> tuple[str] | str:
    """Return the clean tree id, or a refusal reason."""
    if runner is None:
        return "the artefact is not a git directory"
    status = _git(runner, directory, "status", "--porcelain")
    if status.returncode != 0:
        return "the artefact is not a git directory"
    if status.stdout.strip():
        return "a dirty working tree cannot qualify"
    revision = _git(runner, directory, "rev-parse", "HEAD^{tree}")
    if revision.returncode != 0:
        return "the artefact is not a git directory"
    return (revision.stdout.strip(),)


def _artefact_digest(path: Path, kind: str, runner: _GitRunner | None) -> tuple[str] | str:
    """Return the recomputed wheel digest or git tree, or a reason."""
    if kind == "wheel":
        if not path.is_file():
            return "the artefact is not a wheel file"
        return (hashlib.sha256(path.read_bytes()).hexdigest(),)
    if not path.is_dir():
        return "a commit receipt needs a git directory"
    return _tree_oid(path, runner)


def verify_receipt(
    document: object,
    *,
    artefact: Path,
    report: bytes,
    public_key: bytes,
    target_platform: str,
    git_runner: _GitRunner | None = None,
) -> QualificationVerdict:
    """Recompute the artefact, the test report and the signature.

    Parameters
    ----------
    document : object
        Parsed receipt object.
    artefact : Path
        Wheel file or git directory the receipt claims.
    report : bytes
        JUnit XML bytes named by the receipt.
    public_key : bytes
        Raw signature-suite public key.
    target_platform : str
        Operating system the receipt is being asked to qualify.
    git_runner : _GitRunner | None, default=None
        Command runner used to read a git tree. A wheel receipt does not call it.

    Returns
    -------
    QualificationVerdict
        Acceptance, or the first refusal and its reason.
    """
    shaped = _shape(document)
    if isinstance(shaped, str):
        return _refused(shaped)
    artefact_fields = _artefact_fields(shaped.get("artefact"))
    if isinstance(artefact_fields, str):
        return _refused(artefact_fields)
    tests = _tests_fields(shaped.get("tests"))
    if isinstance(tests, str):
        return _refused(tests)
    signature = _signature_fields(shaped.get("signature"))
    if isinstance(signature, str):
        return _refused(signature)
    message = _signed_message(shaped)
    if isinstance(message, str):
        return _refused(message)
    suite, raw = signature
    signed = verify(suite, public_key, DOMAIN, message, raw)
    if not signed:
        return _refused("the receipt signature does not verify")
    kind, expected = artefact_fields
    recomputed = _artefact_digest(artefact, kind, git_runner)
    if isinstance(recomputed, str):
        return _refused(recomputed)
    digest = recomputed[0]
    if digest != expected:
        return _refused("the artefact digest does not match the receipt")
    names, digest, allowed = tests
    report_problem = _report_problem(report, names, digest, allowed)
    if report_problem is not None:
        return _refused(report_problem)
    if shaped.get("result") != "pass":
        return _refused("the receipt did not pass")
    platform = _platform_os(shaped.get("platform"))
    if platform != target_platform:
        return _refused("a receipt from one platform never qualifies another")
    return QualificationVerdict(True, "")


def admit_qualified(verdict: QualificationVerdict) -> QualificationVerdict:
    """Refuse a qualified stage whose receipt did not verify."""
    if verdict.verified:
        return verdict
    if verdict.reason == "qualified needs a receipt that verifies":
        return verdict
    return _refused("qualified needs a receipt that verifies")


def signature_text(signature: bytes) -> str:
    """Return the canonical base64 form stored on a receipt."""
    return b64(signature)
