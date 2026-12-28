# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — documents signed with the key of a role, through the commands
"""``synapse identity role-sign`` and ``role-verify`` with real keys on real files."""

from __future__ import annotations

import copy
import hashlib
import json
import stat
from pathlib import Path
from typing import Any

import pytest

from _platform_caps import requires_posix_mode_bits
from synapse_channel import cli
from synapse_channel.core.frame_canonical import frame_canonical_json
from synapse_channel.core.hybrid_keys import HybridKey, HybridKeyError
from synapse_channel.core.role_documents import check_document, sign_document
from synapse_channel.core.role_keys import REQUEST_TYPE, create_role_key, read_request
from synapse_channel.core.root_ceremony import CERTIFICATE_TYPE, REVOCATIONS_TYPE, ROOT_TYPE

DECISION = "application/vnd.gotm.class-decision.v1+json"
DOCUMENT: dict[str, Any] = {"verdict": "approved", "approvers": ["A/lead"], "intent": "a" * 64}
DIGEST = hashlib.sha256(frame_canonical_json(DOCUMENT)).hexdigest()


def _run(*argv: str) -> int:
    args = cli.build_parser().parse_args(["identity", *argv])
    return int(args.func(args))


def _key(folder: Path, role: str = "approver", *, trial: bool = False) -> dict[str, Any]:
    """Make a role key in ``folder`` and return its public bundle."""
    create_role_key(folder, role, 1, scope="GROUP-A/*", days=None, trial=trial)
    bundle: dict[str, Any] = json.loads((folder / "bundle.json").read_bytes())
    return bundle


@pytest.mark.parametrize("trial", [False, True], ids=["live", "rehearsal"])
def test_a_document_is_signed_and_checked_through_the_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], trial: bool
) -> None:
    """The digest is the one of the canonical text, however the file was laid out."""
    folder, signed = tmp_path / "key", tmp_path / "signed.json"
    asked = ["--role", "approver", "--scope", "GROUP-A/*", "--out", str(folder)]
    word = ["--trial"] if trial else []
    assert _run("role-key", *asked, *word) == 0
    stem = capsys.readouterr().out.split()[1]
    source = tmp_path / "decision.json"
    source.write_text(json.dumps(DOCUMENT, indent=4), encoding="utf-8")

    kind = ["--payload-type", DECISION]
    order = ["--key", str(folder), "--in", str(source), "--out", str(signed), *kind]
    lines = ["role approver", f"payload sha256:{DIGEST}"]
    notice = ["rehearsal, no verifier will trust it"] if trial else []
    assert _run("role-sign", *order) == 0
    assert capsys.readouterr().out.splitlines() == [*notice, f"signed by {stem}", *lines]

    check = ["--bundle", str(folder / "bundle.json"), "--in", str(signed), *kind]
    assert _run("role-verify", *check, *word) == 0
    said = capsys.readouterr().out.splitlines()
    assert said == [
        *notice,
        f"good signature of {stem}",
        *lines,
        "not checked: whether the root key certified this key, whether the certificate",
        "is valid today, and whether the key was revoked",
    ]

    other = [] if trial else ["--trial"]
    assert _run("role-verify", *check, *other) == 2
    assert "do not mix" in capsys.readouterr().out
    before = signed.read_bytes()
    assert _run("role-sign", *order) == 2
    assert "refused: " in capsys.readouterr().out
    assert signed.read_bytes() == before


def test_the_public_file_of_a_role_key_is_a_canonical_bundle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The older command for public bundles reads it, and it names the same key."""
    _key(tmp_path / "key")
    named = read_request(tmp_path / "key" / "request.json", trial=False).stem
    assert _run("bundle-digest", str(tmp_path / "key" / "bundle.json")) == 0
    assert json.loads(capsys.readouterr().out)["stem"] == named


def test_a_changed_document_another_type_and_another_signer_are_refused(tmp_path: Path) -> None:
    """Whoever checks names the signer and the type; the envelope does not choose them."""
    mine, other = _key(tmp_path / "mine"), _key(tmp_path / "other")
    envelope, signed = sign_document(tmp_path / "mine", DECISION, DOCUMENT)
    assert (signed.role, signed.payload_sha256) == ("approver", DIGEST)
    assert check_document(envelope, mine, DECISION, trial=False) == signed

    second, _ = sign_document(tmp_path / "mine", DECISION, DOCUMENT | {"verdict": "denied"})
    changed = copy.deepcopy(envelope) | {"payload": second["payload"]}
    for document, bundle, kind, reason in (
        (changed, mine, DECISION, "a signature is wrong"),
        (envelope, other, DECISION, "another key signed this"),
        (envelope, mine, "application/vnd.gotm.other.v1+json", "another kind of document"),
    ):
        with pytest.raises(HybridKeyError, match=reason):
            check_document(document, bundle, kind, trial=False)


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        (CERTIFICATE_TYPE, "root ceremony alone"),
        (REQUEST_TYPE, "root ceremony alone"),
        (REVOCATIONS_TYPE, "root ceremony alone"),
        (ROOT_TYPE, "root ceremony alone"),
        ("application/json", "the type of a document"),
        (DECISION + "\n", "the type of a document"),
    ],
)
def test_a_role_key_does_not_sign_what_the_ceremony_signs(
    tmp_path: Path, kind: str, reason: str
) -> None:
    """The refusal comes before the key is read."""
    with pytest.raises(HybridKeyError, match=reason):
        sign_document(tmp_path / "no-key-here", kind, DOCUMENT)


def test_a_folder_that_does_not_hold_the_key_of_its_request_signs_nothing(tmp_path: Path) -> None:
    """A swapped half, a half of the wrong kind and a file that is no key are all refused."""
    from cryptography.hazmat.primitives import serialization

    folder = tmp_path / "key"
    _key(folder)
    _key(tmp_path / "other")
    classical, post_quantum = folder / "ed25519.key.pem", folder / "ml-dsa-65.key.pem"
    good = {file: file.read_bytes() for file in (classical, post_quantum)}
    locked = HybridKey.generate("approver", 1).ed25519.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(b"a passphrase"),
    )
    foreign = (tmp_path / "other" / classical.name).read_bytes()
    for file, content, reason in (
        (classical, foreign, "another key than the one its request names"),
        (classical, good[post_quantum], "another key than the one its request names"),
        (post_quantum, good[classical], "another key than the one its request names"),
        (classical, b"no key", "holds no private key that can be read"),
        (classical, locked, "holds no private key that can be read"),
    ):
        file.write_bytes(content)  # keeps the protection of the file
        with pytest.raises(HybridKeyError, match=reason):
            sign_document(folder, DECISION, DOCUMENT)
        file.write_bytes(good[file])
    assert sign_document(folder, DECISION, DOCUMENT)[1].payload_sha256 == DIGEST


def test_a_folder_with_a_missing_file_is_refused_in_words(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command names the file and writes no envelope."""
    source, out = tmp_path / "decision.json", tmp_path / "signed.json"
    source.write_text(json.dumps(DOCUMENT), encoding="utf-8")
    order = ["--in", str(source), "--out", str(out), "--payload-type", DECISION]
    for missing in ("ml-dsa-65.key.pem", "request.json"):
        folder = tmp_path / f"without-{missing}"
        _key(folder)
        (folder / missing).unlink()
        assert _run("role-sign", "--key", str(folder), *order) == 2
        said = capsys.readouterr().out
        assert said.startswith("refused: ") and missing in said
    assert not out.exists()


@requires_posix_mode_bits
def test_a_key_that_others_can_read_signs_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The rule for every other secret file holds here too."""
    folder, source = tmp_path / "key", tmp_path / "decision.json"
    _key(folder)
    source.write_text(json.dumps(DOCUMENT), encoding="utf-8")
    half = folder / "ed25519.key.pem"
    assert stat.S_IMODE(half.stat().st_mode) == 0o600
    half.chmod(0o644)
    order = ["--in", str(source), "--out", str(tmp_path / "out"), "--payload-type", DECISION]
    assert _run("role-sign", "--key", str(folder), *order) == 2
    assert "role key: " in capsys.readouterr().out
