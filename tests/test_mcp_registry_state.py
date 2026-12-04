# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — real registry persistence security contracts
"""Observe native access policy, links and durable publication at public entry points."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from synapse_channel.core.errors import SynapseError, error_code
from synapse_channel.core.secure_path import apply_owner_only_file
from synapse_channel.mcp_registry_state import RegistryForkError, RegistryStore

_FIXTURES = Path(__file__).parent / "fixtures" / "mcp_registry"
_OBSERVE_PUBLICATION = """
import json,os,stat,sys
from pathlib import Path
from synapse_channel.core.secure_path import (apply_owner_only_file,apply_owner_only_dir,
    assert_owner_only_file_path,assert_owner_only_dir_path)
from synapse_channel.mcp_registry_state import RegistryStore
path=Path(sys.argv[1]); fixtures=Path(sys.argv[2]);path.parent.mkdir(mode=0o700)
apply_owner_only_dir(path.parent)
seed=json.loads((fixtures/'trust.json').read_text());raw=(fixtures/'signed-registry.json').read_bytes()
store=RegistryStore(path,seed);events=[]
def audit(event,args):
    if event=='os.rename' and os.fsdecode(args[1])==str(path):
        events.append(['rename',os.fsdecode(args[0]),os.fsdecode(args[1])])
def observe(frame,event,arg):
    if event=='return' and frame.f_code is apply_owner_only_file.__code__:
        events.append(['policy',os.fsdecode(frame.f_locals['path']),''])
    if event=='c_return' and arg is os.fsync:
        events.append(['fsync','',''])
    if event=='c_return' and arg is os.replace:
        events.append(['published','',''])
sys.addaudithook(audit);sys.setprofile(observe)
try: registry,status=store.accept(raw)
finally: sys.setprofile(None)
assert_owner_only_file_path(path,purpose='observed registry')
assert_owner_only_dir_path(path.parent,purpose='observed registry directory')
print(json.dumps({'events':events,'generation':registry.generation,'status':status,
    'file_mode':stat.S_IMODE(path.stat().st_mode),'directory_mode':stat.S_IMODE(path.parent.stat().st_mode)}))
"""


def test_state_publication_applies_native_policy_and_syncs_in_durable_order(tmp_path: Path) -> None:
    """Real successful policy and sync operations precede and follow atomic publication."""
    path = tmp_path / "private-state" / "registry.json"
    result = subprocess.run(
        [sys.executable, "-c", _OBSERVE_PUBLICATION, str(path), str(_FIXTURES)],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    trace = json.loads(result.stdout)
    events: list[list[str]] = trace["events"]
    renames = [index for index, event in enumerate(events) if event[0] == "rename"]
    assert len(renames) == 1
    renamed = renames[0]
    temporary = events[renamed][1]
    policies = [
        index
        for index, event in enumerate(events)
        if event[0] == "policy" and event[1] == temporary
    ]
    assert len(policies) == 1
    assert policies[0] < renamed
    assert any(event[0] == "fsync" for event in events[policies[0] + 1 : renamed])
    published = next(
        index for index, event in enumerate(events) if index > renamed and event[0] == "published"
    )
    assert sum(event[0] == "fsync" for event in events[published + 1 :]) >= int(os.name == "posix")
    assert trace["generation"] == 7 and trace["status"] == "accepted"
    assert trace["file_mode"] == 0o600 or os.name == "nt"
    assert trace["directory_mode"] == 0o700 or os.name == "nt"


@pytest.mark.parametrize("kind", ["loose", "symlink", "dangling", "hardlink"])
def test_existing_state_links_and_loose_native_access_are_refused(
    tmp_path: Path, kind: str
) -> None:
    """Linked or broadened state cannot reset trusted generations or be overwritten."""
    path = tmp_path / "private-state" / "registry.json"
    seed = json.loads((_FIXTURES / "trust.json").read_text())
    raw = (_FIXTURES / "signed-registry.json").read_bytes()
    store = RegistryStore(path, seed)
    store.accept(raw)
    before = path.read_bytes()
    target = tmp_path / "target.json"
    if kind == "loose":
        command = {
            "posix": [
                sys.executable,
                "-c",
                "import os,sys; os.chmod(sys.argv[1], 0o644)",
                str(path),
            ],
            "nt": ["icacls", str(path), "/grant", "*S-1-1-0:(R)"],
        }[os.name]
        subprocess.run(command, check=True, capture_output=True)
    elif kind == "hardlink":
        os.link(path, target)
    else:
        if kind == "symlink":
            target.write_bytes(before)
            apply_owner_only_file(target)
        path.unlink()
        path.symlink_to(target)
    with pytest.raises((ValueError, OSError)):
        store.accept(raw)
    if kind in ("symlink", "dangling"):
        assert path.is_symlink()
        assert path.readlink() == target
    if kind == "dangling":
        assert not target.exists()
    else:
        assert path.read_bytes() == before


def test_generation_fork_preserves_the_public_error_classification(tmp_path: Path) -> None:
    """A real authenticated fork remains a ValueError with its stable taxonomy code."""
    path = tmp_path / "private-state" / "registry.json"
    seed = json.loads((_FIXTURES / "trust.json").read_text())
    store = RegistryStore(path, seed)
    store.accept((_FIXTURES / "registry-overlap.json").read_bytes())
    store.accept((_FIXTURES / "registry-owner.json").read_bytes())
    before = path.read_bytes()
    with pytest.raises(ValueError) as caught:
        store.accept((_FIXTURES / "registry-fork.json").read_bytes())
    assert isinstance(caught.value, RegistryForkError)
    assert isinstance(caught.value, SynapseError)
    assert error_code(caught.value) == "mcp_registry_fork"
    assert str(caught.value) == "registry generation fork"
    assert path.read_bytes() == before
