# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — qualification receipt verification
"""Receipts qualify only the artefact, report and platform they recompute."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from tools.guarantee_register import RegisterError, require_verifying_receipt

from synapse_channel.cli_qualify import add_parsers, verify_command
from synapse_channel.core.aef_canonical import canonical_json
from synapse_channel.core.qualification_receipt import (
    DOMAIN,
    SUITE_CONTRACT,
    QualificationVerdict,
    admit_qualified,
    signature_text,
    verify_receipt,
)
from synapse_channel.core.signature_suite import SUITE_ED25519, b64, preimage
from synapse_channel.git.git_runtime import GitError

_NODE = "tests/test_sample.py::test_one"
_REPORT = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<testsuite tests="1" failures="0" errors="0" skipped="0">'
    f'<testcase name="{_NODE}"/></testsuite>\n'
).encode()


def _git(directory: Path, *args: str) -> None:
    """Run git in ``directory`` with a fixed author."""
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Receipt Test",
            "-c",
            "user.email=receipt@example.com",
            "-C",
            str(directory),
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def _tree(directory: Path) -> str:
    """Return ``HEAD^{tree}`` for a clean repository."""
    completed = subprocess.run(
        ["git", "-C", str(directory), "rev-parse", "HEAD^{tree}"],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _repository(tmp_path: Path) -> Path:
    """Create a clean one-commit git directory."""
    directory = tmp_path / "repo"
    directory.mkdir()
    (directory / "readme.txt").write_text("receipt\n", encoding="utf-8")
    _git(directory, "init")
    _git(directory, "add", "readme.txt")
    _git(directory, "commit", "-m", "init")
    return directory


def _document(
    *,
    kind: str = "wheel",
    digest: str,
    report: bytes = _REPORT,
    system: str = "linux",
    result: str = "pass",
    node_ids: list[str] | None = None,
    allow: list[str] | None = None,
    produced_at_ms: object = 1_700_000_000_000,
    produced_by: object | None = None,
) -> dict[str, object]:
    """Return an unsigned qualification receipt."""
    tests: dict[str, object] = {
        "node_ids": [_NODE] if node_ids is None else node_ids,
        "junit_digest": hashlib.sha256(report).hexdigest(),
    }
    if allow is not None:
        tests["skip_allowlist"] = allow
    artefact: dict[str, object]
    if kind == "wheel":
        artefact = {"kind": "wheel", "wheel_sha256": digest}
    else:
        artefact = {"kind": "commit", "git_tree_oid": digest}
    return {
        "contract": "synapse.evidence-bundle.v1",
        "profile": "synapse.qualification-receipt.v1",
        "critical": [
            "capability",
            "platform",
            "artefact",
            "tests",
            "result",
            "signature",
        ],
        "capability": "sample",
        "platform": {"os": system, "architecture": "x86_64", "interpreter": "3.12"},
        "artefact": artefact,
        "tests": tests,
        "gate_log_digest": "ab" * 32,
        "result": result,
        "produced_at_ms": produced_at_ms,
        "produced_by": {"seat": "seat-example"} if produced_by is None else produced_by,
    }


def _signed(document: dict[str, object], private: Ed25519PrivateKey) -> bytes:
    """Attach an Ed25519 signature and return the raw public key."""
    unsigned = {key: value for key, value in document.items() if key != "signature"}
    raw = private.sign(preimage(SUITE_ED25519, DOMAIN, canonical_json(unsigned)))
    document["signature"] = {
        "contract": SUITE_CONTRACT,
        "suite": SUITE_ED25519,
        "value": signature_text(raw),
    }
    return private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


@dataclass
class _Out:
    """Text captured from one git command in a test."""

    returncode: int
    stdout: str


def _captured(
    argv: Sequence[str],
    *,
    check: bool,
    capture_output: bool,
    text: bool,
) -> _Out:
    """Run a command and keep its text output."""
    completed = subprocess.run(
        argv,
        check=check,
        capture_output=capture_output,
        text=text,
    )
    return _Out(completed.returncode, completed.stdout or "")


def _verify(
    document: dict[str, object],
    public: bytes,
    artefact: Path,
    report: bytes = _REPORT,
    platform: str = "linux",
) -> QualificationVerdict:
    """Verify one signed receipt."""
    return verify_receipt(
        document,
        artefact=artefact,
        report=report,
        public_key=public,
        target_platform=platform,
        git_runner=_captured,
    )


def test_a_wheel_receipt_verifies_and_a_wrong_digest_is_refused(tmp_path: Path) -> None:
    """The verifier recomputes the wheel digest."""
    wheel = tmp_path / "sample.whl"
    wheel.write_bytes(b"wheel-bytes")
    private = Ed25519PrivateKey.generate()
    document = _document(digest=hashlib.sha256(b"wheel-bytes").hexdigest())
    public = _signed(document, private)
    assert _verify(document, public, wheel).verified
    document["artefact"] = {"kind": "wheel", "wheel_sha256": "cd" * 32}
    public = _signed(document, private)
    refused = _verify(document, public, wheel)
    assert not refused.verified
    assert "digest does not match" in refused.reason


def test_a_linux_receipt_does_not_qualify_macos(tmp_path: Path) -> None:
    """A receipt from one platform never qualifies another."""
    wheel = tmp_path / "sample.whl"
    wheel.write_bytes(b"wheel-bytes")
    private = Ed25519PrivateKey.generate()
    document = _document(digest=hashlib.sha256(b"wheel-bytes").hexdigest())
    public = _signed(document, private)
    refused = _verify(document, public, wheel, platform="macos")
    assert not refused.verified
    assert "never qualifies" in refused.reason


def test_the_register_refuses_qualified_without_a_verifying_receipt(tmp_path: Path) -> None:
    """A qualified stage needs a receipt that verifies."""
    wheel = tmp_path / "sample.whl"
    wheel.write_bytes(b"wheel-bytes")
    private = Ed25519PrivateKey.generate()
    document = _document(digest="cd" * 32)
    public = _signed(document, private)
    verdict = _verify(document, public, wheel)
    admitted = admit_qualified(verdict)
    assert not admitted.verified
    assert admitted.reason == "qualified needs a receipt that verifies"
    with pytest.raises(RegisterError, match="qualified needs a receipt that verifies"):
        require_verifying_receipt(False)
    require_verifying_receipt(True)
    clean = _document(digest=hashlib.sha256(b"wheel-bytes").hexdigest())
    public = _signed(clean, private)
    assert admit_qualified(_verify(clean, public, wheel)).verified


def test_a_changed_test_report_fails_after_signing(tmp_path: Path) -> None:
    """A JUnit file changed after signing does not match the signed digest."""
    wheel = tmp_path / "sample.whl"
    wheel.write_bytes(b"wheel-bytes")
    private = Ed25519PrivateKey.generate()
    document = _document(digest=hashlib.sha256(b"wheel-bytes").hexdigest())
    public = _signed(document, private)
    changed = _REPORT.replace(b'failures="0"', b'failures="1"')
    refused = _verify(document, public, wheel, report=changed)
    assert not refused.verified
    assert "digest does not match" in refused.reason


def test_a_clean_git_tree_verifies_and_a_dirty_tree_is_refused(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A commit receipt refuses dirty directories and an unavailable or stalled Git."""
    directory = _repository(tmp_path)
    private = Ed25519PrivateKey.generate()
    document = _document(kind="commit", digest=_tree(directory))
    public = _signed(document, private)
    assert _verify(document, public, directory).verified
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(document), encoding="utf-8")
    report = tmp_path / "junit.xml"
    report.write_bytes(_REPORT)
    key = tmp_path / "key.pub"
    key.write_bytes(public)
    command = argparse.Namespace(
        receipt=str(receipt),
        artefact=str(directory),
        junit=str(report),
        public_key=str(key),
        platform="linux",
    )
    assert verify_command(command) == 0
    assert "verified" in capsys.readouterr().out
    (directory / "extra.txt").write_text("dirty\n", encoding="utf-8")
    refused = _verify(document, public, directory)
    assert not refused.verified
    assert "dirty" in refused.reason

    def stalled_git(_git: str, _repository: Path, _args: list[str]) -> _Out:
        """Report the bounded Git runner's deadline as a receipt failure."""
        raise GitError("git status did not finish within 30 seconds")

    monkeypatch.setattr("synapse_channel.cli_qualify.run_git", stalled_git)
    assert verify_command(command) == 1
    assert "git status did not finish within 30 seconds" in capsys.readouterr().out
    monkeypatch.setattr("synapse_channel.cli_qualify.shutil.which", lambda _name: None)
    assert verify_command(command) == 1
    assert "git directory" in capsys.readouterr().out


def test_unsafe_and_unsuccessful_reports_are_refused(tmp_path: Path) -> None:
    """DTD declarations, skips and a failing result are refused."""
    wheel = tmp_path / "sample.whl"
    wheel.write_bytes(b"wheel-bytes")
    digest = hashlib.sha256(b"wheel-bytes").hexdigest()
    private = Ed25519PrivateKey.generate()
    unsafe = b"<!DOCTYPE suite [<!ENTITY x 'y'>]><testsuite></testsuite>"
    document = _document(digest=digest, report=unsafe)
    public = _signed(document, private)
    assert "not a safe document" in _verify(document, public, wheel, report=unsafe).reason
    declared = b"<!DOCTYPE suite><testsuite></testsuite>"
    document = _document(digest=digest, report=declared)
    public = _signed(document, private)
    assert "not a safe document" in _verify(document, public, wheel, report=declared).reason
    comment = (
        "<!-- <!doctype -->"
        '<testsuite tests="1" failures="0" errors="0" skipped="0">'
        f'<testcase name="{_NODE}"/></testsuite>'
    ).encode()
    document = _document(digest=digest, report=comment)
    public = _signed(document, private)
    assert "not a safe document" in _verify(document, public, wheel, report=comment).reason
    entity_comment = (
        "<!-- <!entity x 'y'> -->"
        '<testsuite tests="1" failures="0" errors="0" skipped="0">'
        f'<testcase name="{_NODE}"/></testsuite>'
    ).encode()
    document = _document(digest=digest, report=entity_comment)
    public = _signed(document, private)
    assert "not a safe document" in _verify(document, public, wheel, report=entity_comment).reason
    skipped = (
        '<testsuite tests="1" failures="0" errors="0" skipped="1">'
        f'<testcase name="{_NODE}"><skipped/></testcase></testsuite>'
    ).encode()
    document = _document(digest=digest, report=skipped, node_ids=[])
    public = _signed(document, private)
    assert _verify(document, public, wheel, report=skipped).reason
    failed = _document(digest=digest, result="fail")
    public = _signed(failed, private)
    assert "did not pass" in _verify(failed, public, wheel).reason


def test_a_pinned_skip_allowlist_matches_the_skipped_names(tmp_path: Path) -> None:
    """A skip is accepted only when the receipt pins that exact name."""
    wheel = tmp_path / "sample.whl"
    wheel.write_bytes(b"wheel-bytes")
    digest = hashlib.sha256(b"wheel-bytes").hexdigest()
    report = (
        '<testsuites><testsuite tests="2" failures="0" errors="0" skipped="1">'
        f'<testcase name="{_NODE}"/>'
        '<testcase name="tests/test_sample.py::test_skip"><skipped/></testcase>'
        "</testsuite></testsuites>"
    ).encode()
    private = Ed25519PrivateKey.generate()
    document = _document(
        digest=digest,
        report=report,
        allow=["tests/test_sample.py::test_skip"],
    )
    public = _signed(document, private)
    assert _verify(document, public, wheel, report=report).verified


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda doc: doc.update(contract="other"), "not a qualification profile"),
        (lambda doc: doc.update(produced_at_ms=True), "milliseconds"),
        (lambda doc: doc.update(produced_by={"url": "http://example.com", "oidc": "sub"}), "https"),
        (lambda doc: doc.__setitem__("artefact", {"kind": "wheel"}), "wheel_sha256"),
        (lambda doc: doc.__setitem__("signature", {"contract": "nope"}), "signature-suite"),
    ],
)
def test_malformed_receipts_are_refused_before_a_write(
    tmp_path: Path,
    mutate: Callable[[dict[str, object]], None],
    expected: str,
) -> None:
    """Shape errors are refused before the artefact is treated as qualified."""
    wheel = tmp_path / "sample.whl"
    wheel.write_bytes(b"wheel-bytes")
    document = _document(digest=hashlib.sha256(b"wheel-bytes").hexdigest())
    mutate(document)
    private = Ed25519PrivateKey.generate()
    signature = document.get("signature")
    if not isinstance(signature, dict) or signature.get("contract") == SUITE_CONTRACT:
        _signed(document, private)
    public = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    refused = _verify(document, public, wheel)
    assert not refused.verified
    assert expected in refused.reason


def test_qualify_verify_accepts_a_key_file_and_refuses_a_missing_one(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The command verifies from files and exits 2 when one cannot be read."""
    wheel = tmp_path / "sample.whl"
    wheel.write_bytes(b"wheel-bytes")
    private = Ed25519PrivateKey.generate()
    document = _document(digest=hashlib.sha256(b"wheel-bytes").hexdigest())
    public = _signed(document, private)
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(document), encoding="utf-8")
    report = tmp_path / "junit.xml"
    report.write_bytes(_REPORT)
    key = tmp_path / "key.pub"
    key.write_text(b64(public) + "\n", encoding="utf-8")
    status = verify_command(
        argparse.Namespace(
            receipt=str(receipt),
            artefact=str(wheel),
            junit=str(report),
            public_key=str(key),
            platform="linux",
        )
    )
    assert status == 0
    assert "verified" in capsys.readouterr().out
    missing = verify_command(
        argparse.Namespace(
            receipt=str(tmp_path / "absent.json"),
            artefact=str(wheel),
            junit=str(report),
            public_key=str(key),
            platform="linux",
        )
    )
    assert missing == 2
    raw_key = tmp_path / "raw.pub"
    raw_key.write_bytes(public)
    assert (
        verify_command(
            argparse.Namespace(
                receipt=str(receipt),
                artefact=str(wheel),
                junit=str(report),
                public_key=str(raw_key),
                platform="linux",
            )
        )
        == 0
    )
    bad_key = tmp_path / "bad.pub"
    bad_key.write_text("not-a-key\n", encoding="utf-8")
    assert (
        verify_command(
            argparse.Namespace(
                receipt=str(receipt),
                artefact=str(wheel),
                junit=str(report),
                public_key=str(bad_key),
                platform="linux",
            )
        )
        == 2
    )
    receipt.write_text("{", encoding="utf-8")
    assert (
        verify_command(
            argparse.Namespace(
                receipt=str(receipt),
                artefact=str(wheel),
                junit=str(report),
                public_key=str(raw_key),
                platform="linux",
            )
        )
        == 2
    )
    parser = argparse.ArgumentParser()
    add_parsers(parser.add_subparsers(dest="command"))


def test_shape_report_and_artefact_edges_are_refused(tmp_path: Path) -> None:
    """The remaining refusal branches name the field that failed."""
    wheel = tmp_path / "sample.whl"
    wheel.write_bytes(b"wheel-bytes")
    digest = hashlib.sha256(b"wheel-bytes").hexdigest()
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    reasons: list[str] = []

    def check(document: dict[str, object], report: bytes = _REPORT, artefact: Path = wheel) -> None:
        if "signature" not in document:
            _signed(document, private)
        reasons.append(_verify(document, public, artefact, report=report).reason)

    broken = _document(digest=digest)
    broken["capability"] = "bad\nname"
    check(broken)
    broken = _document(digest=digest)
    broken["platform"] = {"os": "linux"}
    check(broken)
    broken = _document(digest=digest, produced_at_ms=-1)
    check(broken)
    broken = _document(
        digest=digest, produced_by={"seat": "seat-example", "url": "https://example.com"}
    )
    check(broken)
    hosted = _document(
        digest=digest,
        produced_by={"url": "https://example.com/run", "oidc": "subject"},
    )
    _signed(hosted, private)
    assert _verify(hosted, public, wheel).verified
    broken = _document(digest=digest)
    broken["artefact"] = {"kind": "other"}
    check(broken)
    broken = _document(kind="commit", digest="zz")
    check(broken)
    broken = _document(digest=digest)
    broken["tests"] = {"node_ids": [], "junit_digest": "ab" * 32}
    check(broken)
    broken = _document(digest=digest)
    broken["tests"] = {"node_ids": [_NODE], "junit_digest": "ab" * 32, "skip_allowlist": [1]}
    check(broken)
    broken = _document(digest=digest)
    broken["signature"] = {"contract": SUITE_CONTRACT, "suite": "nope", "value": "aa"}
    reasons.append(_verify(broken, public, wheel).reason)
    broken = _document(digest=digest)
    broken["signature"] = {"contract": SUITE_CONTRACT, "suite": SUITE_ED25519, "value": "@@@"}
    reasons.append(_verify(broken, public, wheel).reason)
    broken = _document(digest=digest)
    broken["critical"] = ["capability"]
    check(broken)
    broken = _document(digest=digest)
    broken["result"] = "maybe"
    check(broken)
    broken = _document(digest=digest)
    broken["gate_log_digest"] = "abc"
    check(broken)
    broken = _document(digest=digest)
    broken["extra"] = 1.5
    broken["signature"] = {
        "contract": SUITE_CONTRACT,
        "suite": SUITE_ED25519,
        "value": signature_text(b"\x11" * 64),
    }
    reasons.append(_verify(broken, public, wheel).reason)
    wrong_key = (
        Ed25519PrivateKey.generate()
        .public_key()
        .public_bytes(
            Encoding.Raw,
            PublicFormat.Raw,
        )
    )
    clean = _document(digest=digest)
    _signed(clean, private)
    reasons.append(_verify(clean, wrong_key, wheel).reason)
    reasons.append(_verify(clean, public, tmp_path).reason)
    reasons.append(_verify(_document(kind="commit", digest="ab" * 20), public, wheel).reason)
    empty = tmp_path / "empty"
    empty.mkdir()
    commit = _document(kind="commit", digest="ab" * 20)
    _signed(commit, private)
    reasons.append(_verify(commit, public, empty).reason)
    reasons.append(
        verify_receipt(
            commit,
            artefact=empty,
            report=_REPORT,
            public_key=public,
            target_platform="linux",
            git_runner=None,
        ).reason
    )
    bare = tmp_path / "bare"
    bare.mkdir()
    _git(bare, "init")
    reasons.append(_verify(commit, public, bare).reason)
    odd = (
        b'<testsuite tests="1" failures="0" errors="0" skipped="0">'
        b'<testcase name="tests/test_sample.py::other"/></testsuite>'
    )
    named = _document(digest=digest, report=odd, node_ids=["tests/test_sample.py::other"])
    _signed(named, private)
    reasons.append(_verify(clean, public, wheel, report=odd).reason)
    unnamed = b'<testsuite tests="1" failures="0" errors="0" skipped="0"><testcase/></testsuite>'
    reasons.append(_verify(named, public, wheel, report=unnamed).reason)
    counted = b'<testsuite tests="1" failures="no" errors="0" skipped="0"></testsuite>'
    reasons.append(_verify(named, public, wheel, report=counted).reason)
    erred = (
        '<testsuite tests="1" failures="0" errors="1" skipped="0">'
        f'<testcase name="{_NODE}"/></testsuite>'
    ).encode()
    reasons.append(_verify(named, public, wheel, report=erred).reason)
    foreign = (
        '<testsuite tests="2" failures="0" errors="0" skipped="1">'
        f'<testcase name="{_NODE}"/>'
        '<testcase name="tests/test_sample.py::other"><skipped/></testcase></testsuite>'
    ).encode()
    allowed = _document(digest=digest, report=foreign, allow=["tests/test_sample.py::test_skip"])
    _signed(allowed, private)
    reasons.append(_verify(allowed, public, wheel, report=foreign).reason)
    reasons.append(
        verify_receipt(
            ["nope"],
            artefact=wheel,
            report=_REPORT,
            public_key=public,
            target_platform="linux",
        ).reason
    )
    assert all(reasons)
    assert (
        admit_qualified(
            QualificationVerdict(False, "qualified needs a receipt that verifies")
        ).reason
        == "qualified needs a receipt that verifies"
    )


def _reason(document: dict[str, object], public: bytes, wheel: Path, report: bytes) -> str:
    """Sign ``document`` when needed and return the refusal."""
    return _verify(document, public, wheel, report=report).reason


def test_the_remaining_refusal_lines_are_reached(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each leftover validator branch refuses with a reason."""
    wheel = tmp_path / "sample.whl"
    wheel.write_bytes(b"wheel-bytes")
    digest = hashlib.sha256(b"wheel-bytes").hexdigest()
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    found: list[str] = []

    def take(document: dict[str, object], report: bytes = _REPORT) -> None:
        _signed(document, private)
        found.append(_verify(document, public, wheel, report=report).reason)

    upper = _document(digest="AB" * 32)
    take(upper)
    text_platform = _document(digest=digest)
    text_platform["platform"] = "linux"
    take(text_platform)
    bad_node = _document(digest=digest)
    bad_node["tests"] = {"node_ids": [1], "junit_digest": "ab" * 32}
    take(bad_node)
    bad_allow = _document(digest=digest)
    bad_allow["tests"] = {
        "node_ids": [_NODE],
        "junit_digest": "ab" * 32,
        "skip_allowlist": "no",
    }
    take(bad_allow)
    bad_producer = _document(digest=digest, produced_by="seat")
    take(bad_producer)
    partial = _document(digest=digest, produced_by={"url": "https://example.com/run"})
    take(partial)
    bad_artefact = _document(digest=digest)
    bad_artefact["artefact"] = "wheel"
    take(bad_artefact)
    bad_tests = _document(digest=digest)
    bad_tests["tests"] = "tests"
    take(bad_tests)
    binary = b"\xff"
    binary_doc = _document(digest=digest, report=binary)
    take(binary_doc, binary)
    broken_xml = b"<not"
    broken_doc = _document(digest=digest, report=broken_xml)
    take(broken_doc, broken_xml)
    root = b"<root/>"
    root_doc = _document(digest=digest, report=root)
    take(root_doc, root)
    unnamed = b'<testsuite tests="1" failures="0" errors="0" skipped="0"><testcase/></testsuite>'
    unnamed_doc = _document(digest=digest, report=unnamed)
    take(unnamed_doc, unnamed)
    skipped = (
        b'<testsuite tests="1" failures="0" errors="0" skipped="1">'
        b'<testcase name="tests/test_sample.py::test_one"><skipped/></testcase></testsuite>'
    )
    skipped_doc = _document(digest=digest, report=skipped)
    take(skipped_doc, skipped)
    erred = (
        b'<testsuite tests="1" failures="0" errors="1" skipped="0">'
        b'<testcase name="tests/test_sample.py::test_one"/></testsuite>'
    )
    erred_doc = _document(digest=digest, report=erred)
    take(erred_doc, erred)
    counted = b'<testsuite tests="1" failures="no" errors="0" skipped="0"></testsuite>'
    counted_doc = _document(digest=digest, report=counted)
    take(counted_doc, counted)
    missing_attr = (
        b'<testsuite tests="1"><testcase name="tests/test_sample.py::test_one"/></testsuite>'
    )
    missing_doc = _document(digest=digest, report=missing_attr)
    _signed(missing_doc, private)
    assert _verify(missing_doc, public, wheel, report=missing_attr).verified
    only_skip = (
        b'<testsuite tests="1" failures="0" errors="0" skipped="1">'
        b'<testcase name="tests/test_sample.py::test_skip"><skipped/></testcase></testsuite>'
    )
    only_doc = _document(
        digest=digest,
        report=only_skip,
        node_ids=["tests/test_sample.py::test_skip"],
        allow=["tests/test_sample.py::test_skip"],
    )
    take(only_doc, only_skip)
    other = (
        b'<testsuite tests="1" failures="0" errors="0" skipped="0">'
        b'<testcase name="tests/test_sample.py::other"/></testsuite>'
    )
    other_doc = _document(digest=digest, report=other, node_ids=[_NODE])
    take(other_doc, other)
    nameless_skip = (
        b'<testsuite tests="1" failures="0" errors="0" skipped="1">'
        b'<testcase name="tests/test_sample.py::test_one"/>'
        b"<testcase><skipped/></testcase></testsuite>"
    )
    nameless_doc = _document(digest=digest, report=nameless_skip, allow=["x"])
    take(nameless_doc, nameless_skip)
    commit = _document(kind="commit", digest="ab" * 20)
    _signed(commit, private)
    found.append(_verify(commit, public, wheel).reason)
    assert all(found)
    receipt = tmp_path / "receipt.json"
    document = _document(digest=digest)
    _signed(document, private)
    receipt.write_text(json.dumps(document), encoding="utf-8")
    report = tmp_path / "junit.xml"
    report.write_bytes(_REPORT)
    key = tmp_path / "key.pub"
    key.write_bytes(public)
    assert (
        verify_command(
            argparse.Namespace(
                receipt=str(receipt),
                artefact=str(wheel),
                junit=str(report),
                public_key=str(key),
                platform="macos",
            )
        )
        == 1
    )
    assert "never qualifies" in capsys.readouterr().out
