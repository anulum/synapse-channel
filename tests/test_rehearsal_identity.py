# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — rehearsal command and refusal tests
"""Exercise the public reader, local key generation and destruction receipt."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from synapse_channel import cli
from synapse_channel.core.frame_canonical import frame_canonical_json
from synapse_channel.core.rehearsal_bundle import identity

linux_scratch = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux scratch")


def _run(*argv: str) -> int:
    args = cli.build_parser().parse_args(["identity", *argv])
    return int(args.func(args))


def _args(folder: Path, role: str = "root") -> list[str]:
    return ["keygen", "--hybrid", "--role", role, "--epoch", "1", "--out", str(folder), "--dry-run"]


def test_vector_and_public_refusals() -> None:
    """Separate the published digest vector from usable public keys."""
    public = {
        "ed25519": base64.b64encode(bytes(32)).decode(),
        "ml-dsa-65": "TEST_MLDSA65_PUBKEY_PLACEHOLDER_VECTOR_ONLY",
    }
    doc = dict(
        schema="gotm-key-bundle.v1", role="rigor_gate", epoch=1, algs=list(public), pubkeys=public
    )
    raw = frame_canonical_json(doc)
    assert hashlib.sha256(raw).hexdigest() == (
        "1b73e560905b926d1056e683c56a153169b7eb231b3c399c3f270b6d9246ad71"
    )
    with pytest.raises(ValueError):
        identity(raw)
    public["ml-dsa-65"] = base64.b64encode(bytes(1952)).decode()
    assert identity(frame_canonical_json(doc))["dry_run"]
    changes: Mapping[str, object]
    for changes in (
        {"role": "root"},
        {"role": "unknown"},
        {"schema": "wrong"},
        {"epoch": True},
        {"epoch": 0},
        {"algs": list(reversed(public))},
        {"extra": 1},
        {"pubkeys": []},
        {"pubkeys": {**public, "other": "abc"}},
        {"pubkeys": {**public, "ed25519": 0}},
        {"pubkeys": {**public, "ed25519": "AA=="}},
        {"pubkeys": {**public, "ed25519": public["ed25519"][:-2] + "B="}},
    ):
        with pytest.raises(ValueError):
            identity(frame_canonical_json({**doc, **changes}))
    with pytest.raises(ValueError):
        identity(frame_canonical_json(doc) + b" ")


# identity() of _role_bundle(role) for the nine roles that predate uwg_witness; adding a
# role must leave every existing identifier byte for byte unchanged.
EXISTING_ROLE_DIGESTS = {
    "root": "0e2e49bb737af3f6582e739d110aea7128b87ff762a472f7b1234ca4d8e01df4",
    "group_intermediate": "76ce60f9729bda4035ddcf01b4be66e7c569bb12772e84095629ad72f4b26b1e",
    "committer_seat": "ea2232619e532a4c02425b7742e484d7e8d7893df23182a6045e6ce7450a458e",
    "reviewer": "01f3c23eaeaa5f2519ef8d9218d35d9ef5310e13f34590f2aa359b246d098604",
    "release": "15d54d9204e7a3e39232820d64f7147c29ea8c4b3aa3b480212578e80613e299",
    "rigor_gate": "e48a69366620b844aab4baf061f60d7242f229225f90549bbcee2cb93b201c87",
    "hub_sequencer": "5a3c81e77210a9a94429ed072deac7ec54488f0358f5fc032e19eebeeda1e16c",
    "uwg_service": "43094f8166ab42a0881adfea90a90a396e402ef612916db7cd6507a5dba0b5a8",
    "revocation_delegate": "f9969cbf427afca24579ed804971051446d52ed052e41f995c73790856c59368",
}


def _role_bundle(role: str, pq: str | None = None) -> bytes:
    """Return a deterministic canonical public bundle for ``role``.

    Parameters
    ----------
    role : str
        The bundle's role.
    pq : str | None, default=None
        The post-quantum algorithm; by default the one the role requires.

    Returns
    -------
    bytes
        The canonical bundle, with keys derived from the role name.
    """
    chosen = pq or ("ml-dsa-87" if role == "root" else "ml-dsa-65")
    size = 2592 if chosen == "ml-dsa-87" else 1952
    seed = hashlib.sha256(role.encode()).digest()
    key = (hashlib.sha256(seed).digest() * (size // 32 + 1))[:size]
    public = {"ed25519": base64.b64encode(seed).decode(), chosen: base64.b64encode(key).decode()}
    return frame_canonical_json(
        {
            "schema": "gotm-key-bundle.v1",
            "role": role,
            "epoch": 1,
            "algs": ["ed25519", chosen],
            "pubkeys": public,
        }
    )


@pytest.mark.parametrize("role", sorted(EXISTING_ROLE_DIGESTS))
def test_existing_role_identifiers_are_unchanged(role: str) -> None:
    """Pin every existing role's public identifiers, byte for byte."""
    digest = EXISTING_ROLE_DIGESTS[role]
    pq = "ml-dsa-87" if role == "root" else "ml-dsa-65"
    stem = f"gotm:key:{role}:e1:{digest}"
    assert identity(_role_bundle(role)) == {
        "dry_run": True,
        "digest64": digest,
        "stem": stem,
        "keyids": [f"{stem}:ed25519", f"{stem}:{pq}"],
    }


def test_the_witness_role_is_a_dry_run_ml_dsa_65_role() -> None:
    """Admit uwg_witness for the dry run only, with ML-DSA-65, as other operational roles."""
    raw = _role_bundle("uwg_witness")
    digest = hashlib.sha256(raw).hexdigest()
    stem = f"gotm:key:uwg_witness:e1:{digest}"
    assert identity(raw) == {
        "dry_run": True,
        "digest64": digest,
        "stem": stem,
        "keyids": [f"{stem}:ed25519", f"{stem}:ml-dsa-65"],
    }
    with pytest.raises(ValueError, match="invalid algorithms"):
        identity(_role_bundle("uwg_witness", "ml-dsa-87"))
    with pytest.raises(ValueError, match="invalid schema or role"):
        identity(_role_bundle("uwg_witnesses"))


@pytest.mark.parametrize(
    "role,pq", [("root", "ml-dsa-87"), ("uwg_service", "ml-dsa-65"), ("uwg_witness", "ml-dsa-65")]
)
@linux_scratch
def test_rehearsal(tmp_path: Path, capsys: pytest.CaptureFixture[str], role: str, pq: str) -> None:
    """Generate both profiles, reproduce their IDs, and check actual unlink receipts."""
    folder = tmp_path / "dry-run-test"
    mask = os.umask(0)
    try:
        assert _run(*_args(folder, role)) == 0
    finally:
        os.umask(mask)
    generated = capsys.readouterr().out
    assert "PRIVATE KEY" not in generated
    details = json.loads(generated)
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert _run("bundle-digest", str(folder / "bundle.json")) == 0
    assert capsys.readouterr().out == generated
    assert json.loads((folder / "identity.json").read_bytes()) == details
    for alg in ("ed25519", pq):
        assert stat.S_IMODE((folder / f"{alg}.dry-run.key.pem").stat().st_mode) == 0o600
    marker = folder / "DRY-RUN.json"
    saved = marker.read_bytes()
    assert stat.S_IMODE(marker.stat().st_mode) == 0o644
    assert json.loads(saved)["never_trusted"]
    marker.write_bytes(saved.replace(b"true", b"false"))
    assert _run("destroy-dry-run", str(folder)) == 2
    marker.write_bytes(saved)
    extra = folder / "unexpected"
    extra.touch()
    assert _run("destroy-dry-run", str(folder)) == 2
    extra.unlink()
    private = folder / "ed25519.dry-run.key.pem"
    private.chmod(0o644)
    assert _run("destroy-dry-run", str(folder)) == 2
    private.chmod(0o600)
    ident = folder / "identity.json"
    original = ident.read_bytes()
    ident.write_bytes(b"{}")
    assert _run("destroy-dry-run", str(folder)) == 2
    ident.write_bytes(original)
    folder.chmod(0o755)
    assert _run("destroy-dry-run", str(folder)) == 2
    folder.chmod(0o700)
    receipt = tmp_path / "dry-run-test.unlinked.json"
    receipt.touch()
    assert _run("destroy-dry-run", str(folder)) == 2
    receipt.unlink()
    assert private.is_file()
    sizes = {item.name: item.stat().st_size for item in folder.iterdir()}
    assert _run("destroy-dry-run", str(folder)) == 0
    assert not folder.exists()
    record = json.loads(receipt.read_bytes())
    assert record["sizes"] == sizes and record["digest64"] == details["digest64"]
    assert record["filesystem"] and set(record["unlinked"]) == set(sizes)
    assert "PRIVATE KEY" not in capsys.readouterr().out


@linux_scratch
def test_refuse_unsafe_paths(tmp_path: Path) -> None:
    """Reject protected stores, indirect paths, and mixed flags."""
    target = tmp_path / "dry-run-example"
    assert _run("keygen") == 2
    assert _run(*_args(target)[:-1]) == 2
    assert _run(*_args(target), "--trust", "store") == 2
    assert _run(*_args(tmp_path / "wrong")) == 2
    link = tmp_path / "link"
    link.symlink_to(tmp_path)
    assert _run(*_args(link / target.name)) == 2
    for store in (target, tmp_path):
        child = subprocess.run(
            [sys.executable, "-m", "synapse_channel.cli", "identity", *_args(target)],
            env={**os.environ, "SYN_HOME": str(store)},
            capture_output=True,
            check=False,
        )
        assert child.returncode == 2
        assert b"protected" in child.stdout
        assert not target.exists()
    (tmp_path / ".git").mkdir()
    assert _run(*_args(target)) == 2
    (tmp_path / ".git").rmdir()
    (tmp_path / "HEAD").touch()
    (tmp_path / "objects").mkdir()
    assert _run(*_args(target)) == 2
    (tmp_path / "objects").rmdir()
    assert not target.exists()
    target.write_text("keep")
    assert _run(*_args(target)) == 2
    assert target.read_text() == "keep"
    target.unlink()
    assert _run("destroy-dry-run", str(target)) == 2


@linux_scratch
def test_backend_refusal(tmp_path: Path) -> None:
    """The child removes the installed packages from its own path before it starts."""
    target = tmp_path / "dry-run-backend"
    script = """
import argparse, sys
sys.path = [entry for entry in sys.path if not entry.endswith(("site-packages", "dist-packages"))]
sys.path.insert(0, sys.argv[1])
from synapse_channel.cli_rehearsal import run_rehearsal
args = argparse.Namespace(identity_command="keygen", hybrid=True, dry_run=True,
    role="root", epoch=1, out=sys.argv[2], sender=None, key_id=None,
    private_out=None, trust=None, expires_at=None)
sys.exit(run_rehearsal(args))
"""
    source = Path(cli.__file__).resolve().parents[1]
    child = subprocess.run(
        [sys.executable, "-c", script, str(source), str(target)],
        capture_output=True,
        check=False,
    )
    assert child.returncode == 2
    assert b"requires cryptography" in child.stdout
    assert not target.exists()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda args: [*args, "--key-id", "k1"], "mixed enrolment and rehearsal options"),
        (lambda args: args[:-1], "incomplete dry run"),
    ],
    ids=["with-an-enrolment-option", "without-dry-run"],
)
def test_a_rehearsal_takes_exactly_its_own_options(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    change: Callable[[list[str]], list[str]],
    reason: str,
) -> None:
    target = tmp_path / "dry-run-mixed"

    assert _run(*change(_args(target))) == 2

    assert reason in capsys.readouterr().out
    assert not target.exists()


@linux_scratch
def test_an_openssl_configuration_without_the_algorithms_is_reported(tmp_path: Path) -> None:
    """OpenSSL is told to offer approved algorithms only, from a provider that is not loaded."""
    target = tmp_path / "dry-run-refused"
    configuration = tmp_path / "openssl.cnf"
    configuration.write_text(
        "openssl_conf = start\n"
        "[start]\nproviders = loaded\nalg_section = rules\n"
        "[loaded]\ndefault = active\n"
        "[active]\nactivate = 1\n"
        "[rules]\ndefault_properties = fips=yes\n",
        encoding="utf-8",
    )
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from synapse_channel.cli import main; sys.exit(main(sys.argv[1:]))",
            "identity",
            *_args(target),
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "OPENSSL_CONF": str(configuration)},
        check=False,
    )

    assert child.returncode == 2, child.stderr
    assert "requires cryptography with ML-DSA" in child.stdout
    assert "Traceback" not in child.stderr
    assert not target.exists()


@linux_scratch
def test_refusal_reason(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Disambiguate invalid epochs from missing scratch parents."""
    target = tmp_path / "dry-run-invalid"
    args = _args(target)
    args[args.index("--epoch") + 1] = str(2**53)
    assert _run(*args) == 2
    assert "I-JSON" in capsys.readouterr().out
    assert _run(*_args(tmp_path / "missing" / target.name)) == 2
    assert "missing" in capsys.readouterr().out
    assert not target.exists()


@linux_scratch
def test_failed_write_rolls_back(tmp_path: Path) -> None:
    """Apply a process-local file size limit to fail actual scratch writes."""
    script = """
import resource,signal,sys
from pathlib import Path
from synapse_channel.core.rehearsal_store import create
signal.signal(signal.SIGXFSZ,signal.SIG_IGN)
before = resource.getrlimit(resource.RLIMIT_FSIZE)
resource.setrlimit(resource.RLIMIT_FSIZE,(100,before[1]))
try:
    create(Path(sys.argv[1]),"root",1)
except OSError as exc:
    import errno
    if exc.errno == errno.EFBIG:
        sys.exit(0)
    raise
finally:
    resource.setrlimit(resource.RLIMIT_FSIZE,before)
sys.exit(1)
"""
    target = tmp_path / "dry-run-incomplete"
    subprocess.run([sys.executable, "-c", script, str(target)], check=True)
    assert not target.exists()


def _interrupt_cleanup(folder: Path, failure: str) -> None:
    script = """
import errno,os,resource,signal,sys
from pathlib import Path
from synapse_channel.core.rehearsal_store import destroy
mode = sys.argv[2]
before = resource.getrlimit(resource.RLIMIT_FSIZE)
def interrupt(event, args):
    if mode == "linked" and event=="os.remove" and args[0].startswith(".rehearsal-"):
        os._exit(77)
    if mode == "first" and event == "os.remove" and args[0]=="ed25519.dry-run.key.pem":
        os._exit(77)
    if ((mode == "checkpoint" and event == "os.rename")
        or (mode == "second" and event == "os.remove" and args[0]=="ml-dsa-87.dry-run.key.pem")
        or (mode == "publish" and event=="os.link" and str(args[1]).endswith(".unlinked.json"))):
        os._exit(77)
sys.addaudithook(interrupt)
if mode == "limit":
    signal.signal(signal.SIGXFSZ,signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE,(0,resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
try:
    destroy(Path(sys.argv[1]))
except OSError as exc:
    if mode == "limit" and exc.errno == errno.EFBIG:
        sys.exit(0)
    raise
finally:
    resource.setrlimit(resource.RLIMIT_FSIZE,before)
sys.exit(1)
"""
    child = subprocess.run([sys.executable, "-c", script, str(folder), failure], check=False)
    assert child.returncode == (0 if failure == "limit" else 77)


@linux_scratch
@pytest.mark.parametrize("failure", ["limit", "linked", "checkpoint", "second", "publish"])
def test_cleanup_recovery(tmp_path: Path, failure: str, capsys: pytest.CaptureFixture[str]) -> None:
    """Interrupt real filesystem operations and resume in a fresh invocation."""
    folder = tmp_path / "dry-run-recover"
    receipt = tmp_path / "dry-run-recover.unlinked.json"
    pending = tmp_path / "dry-run-recover.unlinked.json.pending"
    assert _run(*_args(folder)) == 0
    details = json.loads(capsys.readouterr().out)
    names = {item.name for item in folder.iterdir()}
    _interrupt_cleanup(folder, failure)
    assert not receipt.exists()
    if failure == "publish":
        assert _run(*_args(folder)) == 2
        capsys.readouterr()
    first = "ed25519.dry-run.key.pem"
    if failure == "limit":
        assert not pending.exists()
        assert {item.name for item in folder.iterdir()} == names
    else:
        plan = json.loads(pending.read_bytes())
        assert plan["digest64"] == details["digest64"] and set(plan["sizes"]) == names
        assert "PRIVATE KEY" not in pending.read_text()
        if failure == "linked":
            stage = next(tmp_path.glob(".rehearsal-*"))
            assert pending.stat().st_nlink == 2 and pending.samefile(stage)
            other = stage.rename(tmp_path / "unrelated")
            decoy = tmp_path / (".rehearsal-" + "0" * 32)
            decoy.symlink_to(pending)
            assert _run("destroy-dry-run", str(folder)) == 2
            capsys.readouterr()
            assert other.exists() and decoy.is_symlink()
            assert {item.name for item in folder.iterdir()} == names
            other.rename(stage)
            decoy.unlink()
        elif failure == "publish":
            assert not folder.exists() and set(plan["unlinked"]) == names
        else:
            assert not (folder / first).exists()
            assert set(plan["unlinked"]) == ({first} if failure == "second" else set())
    assert _run("destroy-dry-run", str(folder)) == 0
    result = json.loads(receipt.read_bytes())
    absent = {first} if failure == "checkpoint" else set()
    assert set(result["observed_absent"]) == absent
    assert set(result["unlinked"]) == names - absent
    assert not pending.exists() and not folder.exists()
    # An abrupt exit before replace/link leaves a private uncommitted stage.
    # Recovery may only remove a stage proved to alias the pending plan.
    stages = list(tmp_path.glob(".rehearsal-*"))
    assert len(stages) == int(failure in {"checkpoint", "publish"})
    for stage in stages:
        assert stat.S_IMODE(stage.stat().st_mode) == 0o600
        assert json.loads(stage.read_bytes())["digest64"] == details["digest64"]
    assert result == json.loads(capsys.readouterr().out)
    assert _run("destroy-dry-run", str(folder)) == 2
    assert json.loads(receipt.read_bytes()) == result


@linux_scratch
def test_cleanup_rejects_changed_plan_and_files(
    tmp_path: Path,
) -> None:
    """Refuse inconsistent checkpoints and changed files before further removal."""
    folder = tmp_path / "dry-run-changed"
    pending = tmp_path / "dry-run-changed.unlinked.json.pending"
    assert _run(*_args(folder)) == 0
    _interrupt_cleanup(folder, "first")
    plan = json.loads(pending.read_bytes())
    change: Mapping[str, object]
    for change in (
        {"unlinked": []},
        {"sizes": {}},
        {"inode": 0},
        {"extra": 1},
        {"unlinked": {"ed25519.dry-run.key.pem": "bad"}},
    ):
        pending.write_bytes(frame_canonical_json({**plan, **change}))
        assert _run("destroy-dry-run", str(folder)) == 2
    pending.write_bytes(frame_canonical_json(plan))
    moved = folder.rename(tmp_path / "dry-run-other")
    assert _run("destroy-dry-run", str(folder)) == 2
    moved.rename(folder)
    extra = folder / "other"
    extra.touch()
    assert _run("destroy-dry-run", str(folder)) == 2
    extra.unlink()
    (folder / "identity.json").write_text("{}")
    assert _run("destroy-dry-run", str(folder)) == 2
    assert (folder / "ed25519.dry-run.key.pem").exists()
    for key in folder.glob("*.dry-run.key.pem"):
        key.unlink()
