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
import sys
from collections.abc import Mapping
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


@pytest.mark.parametrize("role,pq", [("root", "ml-dsa-87"), ("uwg_service", "ml-dsa-65")])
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
def test_refuse_unsafe_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject protected stores, indirect paths, mixed flags and backend absence."""
    target = tmp_path / "dry-run-example"
    assert _run("keygen") == 2
    assert _run(*_args(target)[:-1]) == 2
    assert _run(*_args(target), "--trust", "store") == 2
    assert _run(*_args(tmp_path / "wrong")) == 2
    link = tmp_path / "link"
    link.symlink_to(tmp_path)
    assert _run(*_args(link / target.name)) == 2
    monkeypatch.setenv("SYN_HOME", str(target))
    assert _run(*_args(target)) == 2
    monkeypatch.setenv("SYN_HOME", str(tmp_path))
    assert _run(*_args(target)) == 2
    monkeypatch.delenv("SYN_HOME")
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
    monkeypatch.setitem(sys.modules, "cryptography.exceptions", None)
    assert _run(*_args(target)) == 2
    assert not target.exists()


@linux_scratch
def test_backend_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Propagate the backend's unsupported algorithm error without a fallback."""
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives.asymmetric import mldsa

    def unavailable() -> None:
        raise UnsupportedAlgorithm("ML-DSA disabled")

    target = tmp_path / "dry-run-backend"
    monkeypatch.setattr(mldsa.MLDSA87PrivateKey, "generate", unavailable)
    assert _run(*_args(target)) == 2
    assert not target.exists()


@linux_scratch
def test_failed_write_rolls_back(tmp_path: Path) -> None:
    """Apply a process-local file size limit to fail actual scratch writes."""
    import subprocess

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


@linux_scratch
@pytest.mark.parametrize("failure", ["limit", "linked", "checkpoint", "second", "publish"])
def test_cleanup_recovery(tmp_path: Path, failure: str, capsys: pytest.CaptureFixture[str]) -> None:
    """Interrupt real filesystem operations and resume in a fresh invocation."""
    import subprocess

    folder = tmp_path / "dry-run-recover"
    receipt = tmp_path / "dry-run-recover.unlinked.json"
    pending = tmp_path / "dry-run-recover.unlinked.json.pending"
    assert _run(*_args(folder)) == 0
    details = json.loads(capsys.readouterr().out)
    names = {item.name for item in folder.iterdir()}
    script = """
import errno,os,resource,signal,sys
from pathlib import Path
from synapse_channel.core.rehearsal_store import destroy
mode = sys.argv[2]
before = resource.getrlimit(resource.RLIMIT_FSIZE)
def interrupt(event, args):
    if mode == "linked" and event=="os.remove" and args[0].startswith(".rehearsal-"):
        os._exit(77)
    if ((mode == "checkpoint" and event == "os.rename")
        or (mode == "second" and event == "os.remove" and args[0]=="ml-dsa-87.dry-run.key.pem")
        or (mode == "publish" and event=="os.link" and str(args[1]).endswith(".unlinked.json"))):
        raise OSError(errno.ENOSPC,"interrupted")
sys.addaudithook(interrupt)
if mode == "limit":
    signal.signal(signal.SIGXFSZ,signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE,(0,resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
try:
    destroy(Path(sys.argv[1]))
except OSError as exc:
    if exc.errno == (errno.EFBIG if mode=="limit" else errno.ENOSPC):
        sys.exit(0)
    raise
finally:
    resource.setrlimit(resource.RLIMIT_FSIZE,before)
sys.exit(1)
"""
    child = subprocess.run([sys.executable, "-c", script, str(folder), failure], check=False)
    assert child.returncode == (77 if failure == "linked" else 0)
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
    assert not list(tmp_path.glob(".rehearsal-*"))
    assert result == json.loads(capsys.readouterr().out)
    assert _run("destroy-dry-run", str(folder)) == 2
    assert json.loads(receipt.read_bytes()) == result


@linux_scratch
def test_cleanup_rejects_changed_plan_and_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refuse inconsistent checkpoints and changed files before further removal."""
    folder = tmp_path / "dry-run-changed"
    pending = tmp_path / "dry-run-changed.unlinked.json.pending"
    assert _run(*_args(folder)) == 0
    with monkeypatch.context() as patch:
        original = os.unlink

        def interrupt(name: str, *, dir_fd: int) -> None:
            if name.endswith(".pem"):
                raise OSError("stop")
            original(name, dir_fd=dir_fd)

        patch.setattr(os, "unlink", interrupt)
        assert _run("destroy-dry-run", str(folder)) == 2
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
