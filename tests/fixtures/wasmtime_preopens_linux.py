# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — Wasmtime preopen compatibility

"""Exercise both Wasmtime directory APIs through the installed sandbox CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.sandbox_receipt import EXIT_OK, digest_bytes
from test_wasm_sandbox_exec import _COPY_RECORD

# Each binding loads its own native library. Keep it in a fresh interpreter.
_RUN = """
import sys
from importlib.metadata import version
from pathlib import Path

profile, expected = sys.argv[1:3]
if profile:
    sys.path.insert(0, profile)
import wasmtime
assert version("wasmtime") == expected
assert not profile or Path(wasmtime.__file__).resolve().is_relative_to(profile)
assert hasattr(wasmtime, "DirPerms") == bool(profile)
assert hasattr(wasmtime, "FilePerms") == bool(profile)
from synapse_channel.cli import main
raise SystemExit(main(sys.argv[3:]))
"""


@pytest.mark.parametrize("legacy", [False, True], ids=["current", "47.0.1"])
def test_preopen_copy(tmp_path: Path, legacy: bool) -> None:
    """Copy binary data across distinct grants and verify the CLI receipt."""
    runtime = Path(__file__).resolve().parents[2] / ".pytest_cache/wasmtime-preopens"
    source = tmp_path / "ro"
    destination = tmp_path / "rw"
    source.mkdir()
    destination.mkdir()
    payload = b"input\x00\xff"
    (source / "payload").write_bytes(payload)
    tool = tmp_path / "calc.wasm"
    tool.write_bytes(_COPY_RECORD)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "tool_id": "calc",
                "content_digest": digest_bytes(_COPY_RECORD),
                "resources": {"memory_bytes": 1 << 20, "fuel": 1_000_000, "wall_clock_ms": 2_000},
                "filesystem": [
                    {"host_path": str(source), "guest_path": "/ro", "write": False},
                    {"host_path": str(destination), "guest_path": "/rw", "write": True},
                ],
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _RUN,
            str(runtime) if legacy else "",
            "47.0.1" if legacy else version("wasmtime"),
            "sandbox",
            "run",
            str(tool),
            "--manifest",
            str(manifest),
            "--workspace-root",
            str(tmp_path),
            "--approve",
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    receipt = json.loads(result.stdout)
    assert receipt["exit"] == EXIT_OK
    assert (source / "payload").read_bytes() == payload
    assert (destination / "copy").read_bytes() == payload
    assert receipt["output_digest"] == digest_bytes(str(len(payload)).encode())
    assert receipt["preopened_paths"] == sorted((str(source.resolve()), str(destination.resolve())))
    assert "fs:/ro:read" in receipt["granted_capabilities"]
    assert "fs:/rw:read_write" in receipt["granted_capabilities"]
