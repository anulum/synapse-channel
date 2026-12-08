# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — which checks accept the owner's private group under umask 0002
"""Run each call site under Ubuntu's umask 0002 with a fixed user database.

A stock Ubuntu user creates 0775 directories and 0664 files. The checks of the
user's own existing directories and non-secret files accept them when the group
is provably the owner's private group and refuse them for a shared group:
adapter parents, OpenCode adapter files, an MCP server's working directory and
the operator grants file. A prepared replacement keeps its target's 0664 mode
under the same rule, so an interrupted install stays recoverable. What Synapse
creates for itself (the adapter custody directory, its lock and its journal)
and protected-write objects stay owner-only even under a private group, and
so does an owner-only grants file.
"""

from __future__ import annotations

import argparse
import asyncio
import errno
import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from _platform_caps import requires_posix_mode_bits
from synapse_channel.adapter_custody import manage_adapter
from synapse_channel.adapter_custody_files import (
    AdapterCustodyError,
    validate_auxiliary,
    validate_directory,
    validate_private_directory,
)
from synapse_channel.adapter_custody_store import CustodyStore, Ownership, PendingUpdate
from synapse_channel.adapters import render_block, tool_for
from synapse_channel.cli import main
from synapse_channel.cli_integration_catalog import _pi_diagnose
from synapse_channel.core.mcp_config import McpConfigError
from synapse_channel.core.mcp_config_launch import _open_working_directory
from synapse_channel.core.protected_write_descriptors import hold_protected_path
from synapse_channel.core.protected_write_inspection import inspect_protected_file
from synapse_channel.opencode_adapter_files import OpenCodeAdapterFileError, read_text_snapshot
from synapse_channel.operations.runner import OperationRunRefused, load_grants

if TYPE_CHECKING:
    import grp

pytestmark = requires_posix_mode_bits
Database = Callable[[bool], None]


@pytest.fixture(autouse=True)
def group_umask() -> Iterator[None]:
    """Create every test file and directory under Ubuntu's default umask 0o002."""
    previous = os.umask(0o002)
    try:
        yield
    finally:
        os.umask(previous)


@pytest.fixture(autouse=True)
def no_acl(monkeypatch: pytest.MonkeyPatch) -> None:
    """Report no extended ACL, so the cases do not depend on the filesystem."""

    def getxattr(target: object, name: str, **_options: object) -> bytes:
        raise OSError(errno.ENODATA, "no data")

    monkeypatch.setattr(os, "getxattr", getxattr, raising=False)


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Database:
    """Return an installer: ``True`` makes the test files' group the owner's private group."""
    import grp
    import pwd

    euid = os.geteuid()
    gid = tmp_path.stat().st_gid

    def install(private: bool) -> None:
        name = "alice" if private else "staff"
        owner = pwd.struct_passwd(("alice", "x", euid, gid, "", "/home/alice", "/bin/sh"))

        def getgrgid(requested: int) -> grp.struct_group:
            return grp.struct_group((name, "x", requested, []))

        monkeypatch.setattr(pwd, "getpwuid", lambda uid: owner)
        monkeypatch.setattr(pwd, "getpwall", lambda: [owner])
        monkeypatch.setattr(grp, "getgrgid", getgrgid)

    return install


def _directory(path: Path) -> Path:
    path.mkdir(mode=0o775)
    path.chmod(0o775)
    return path


def _file(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o664)
    return path


@pytest.mark.parametrize("private", [True, False], ids=["private-group", "shared-group"])
def test_an_adapter_parent_passes_only_for_the_owners_private_group(
    tmp_path: Path, database: Database, private: bool
) -> None:
    database(private)
    parent = _directory(tmp_path / "project")
    if private:
        validate_directory(parent)
    else:
        with pytest.raises(AdapterCustodyError, match="other than the owner's private group"):
            validate_directory(parent)


def test_the_custody_directory_and_its_files_stay_owner_only(
    tmp_path: Path, database: Database
) -> None:
    database(True)
    not_a_directory = _file(tmp_path / ".CLAUDE.md.synapse-custody", "")
    with pytest.raises(AdapterCustodyError, match="custody directory is not a regular directory"):
        validate_private_directory(not_a_directory)
    custody = _directory(tmp_path / ".AGENTS.md.synapse-custody")
    with pytest.raises(AdapterCustodyError, match="custody directory is not owner-only"):
        validate_private_directory(custody)
    journal = _file(custody / "custody.sqlite3", "")
    with pytest.raises(AdapterCustodyError, match="not owner-only"):
        validate_auxiliary(journal)


@pytest.mark.parametrize("private", [True, False], ids=["private-group", "shared-group"])
def test_a_prepared_replacement_may_keep_a_private_group_targets_mode(
    tmp_path: Path, database: Database, private: bool
) -> None:
    """The scratch replacement of a 0664 target is 0664 between its chmod and the rename."""
    database(private)
    replacement = _file(tmp_path / "replacement", "new")
    if private:
        validate_auxiliary(replacement, allow_readable=True)
    else:
        with pytest.raises(AdapterCustodyError, match="not owner-only"):
            validate_auxiliary(replacement, allow_readable=True)
    with pytest.raises(AdapterCustodyError, match="not owner-only"):
        validate_auxiliary(replacement)


def test_an_install_interrupted_before_its_rename_is_recovered(
    tmp_path: Path, database: Database
) -> None:
    """A crash after the replacement took the 0664 target's mode leaves recovery possible."""
    database(True)
    tool = tool_for("codex")
    target = tmp_path / tool.target
    target.parent.mkdir(parents=True)
    _file(target, "original\n")
    custody = target.parent / f".{target.name}.synapse-custody"
    custody.mkdir(mode=0o700)
    block = render_block(tool, identity="new/agent", hub_uri="ws://localhost:8876")
    following = Ownership(tool.key, tool.mode, "original\n", block)
    with CustodyStore(custody / "custody.sqlite3", target) as store:
        store.save(None, PendingUpdate("original\n", block, following))
    stage = _file(custody / "replacement", following.owned)
    assert manage_adapter(tool, root=tmp_path, action="recover") == "recovered"
    assert not stage.exists()
    assert target.read_text(encoding="utf-8") == "original\n"


@pytest.mark.parametrize("private", [True, False], ids=["private-group", "shared-group"])
def test_an_mcp_cwd_passes_only_for_the_owners_private_group(
    tmp_path: Path, database: Database, private: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Checked without a sealed launch, so it holds where ``F_ADD_SEALS`` is missing."""
    database(private)
    cwd = _directory(tmp_path / "cwd")
    if not private:
        with pytest.raises(McpConfigError, match="must not be group/world-writable"):
            _open_working_directory("x", cwd)
        return
    os.close(_open_working_directory("x", cwd))
    euid = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: euid + 1)
    with pytest.raises(McpConfigError, match="owned by another user"):
        _open_working_directory("x", cwd)


@pytest.mark.parametrize(("private", "status"), [(True, 0), (False, 2)])
def test_installing_an_adapter_into_a_new_ubuntu_project(
    tmp_path: Path, database: Database, private: bool, status: int
) -> None:
    """``synapse adapters install`` works in a 0775 project of the user's private group."""
    database(private)
    root = _directory(tmp_path / "project")
    argv = ["adapters", "install", "aider", "--home", str(root), "--project", str(root)]
    assert main(argv) == status


@pytest.mark.parametrize("private", [True, False], ids=["private-group", "shared-group"])
def test_an_opencode_adapter_file_passes_only_for_the_owners_private_group(
    tmp_path: Path, database: Database, private: bool
) -> None:
    database(private)
    project = tmp_path / "project"
    project.mkdir(mode=0o755)
    project.chmod(0o755)
    config = _file(project / "opencode.json", "{}")
    if private:
        assert read_text_snapshot(config).text == "{}"
    else:
        # The parent has no group write, so the file's own check is what refuses.
        with pytest.raises(OpenCodeAdapterFileError, match=r"path is writable by group or others"):
            read_text_snapshot(config)


@pytest.mark.parametrize(
    ("owner_only", "loads"), [(False, True), (True, False)], ids=["grants", "owner-only"]
)
def test_a_private_group_grants_file_is_read_unless_owner_only_is_required(
    tmp_path: Path, database: Database, owner_only: bool, loads: bool
) -> None:
    database(True)
    grants = _file(tmp_path / "grants.json", json.dumps({"grants": []}))
    if loads:
        assert load_grants(grants, owner_only=owner_only) == []
    else:
        with pytest.raises(OperationRunRefused):
            load_grants(grants, owner_only=owner_only)


def test_a_protected_write_object_stays_owner_only_under_a_private_group(
    tmp_path: Path, database: Database
) -> None:
    database(True)
    (tmp_path / "parent").mkdir(mode=0o700)
    (tmp_path / "parent").chmod(0o700)
    _file(tmp_path / "parent" / "file", "content")
    root = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        info = os.fstat(root)
        expected = inspect_protected_file(
            root, "parent/file", root_identity=(info.st_dev, info.st_ino), max_bytes=64
        )
        with (
            pytest.raises(ValueError, match="owner and mode"),
            hold_protected_path(root, expected, owner_uid=os.getuid(), max_bytes=64),
        ):
            pass
    finally:
        os.close(root)


def test_a_pi_extension_of_a_shared_group_is_refused_before_anything_runs(
    tmp_path: Path, database: Database
) -> None:
    database(False)
    extension = _file(tmp_path / "guard.ts", "export default function () {}\n")
    arguments = argparse.Namespace(pi_model="local", pi_extension=str(extension))
    with pytest.raises(ValueError, match="private regular file"):
        asyncio.run(_pi_diagnose(arguments, tmp_path / "absent-pi"))
