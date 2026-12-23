# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a new secret file is closed to others in a folder that is open to them
"""Prove on this platform who may open the files that hold keys.

Every file here is made in a folder that others may read. On Windows a new file
takes over the access list of its folder, so a mode alone would leave it open.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from synapse_channel.cli import main
from synapse_channel.core.event_row_mac import (
    load_or_create_row_mac_key,
    load_row_mac_key,
    rotate_row_mac_material,
)
from synapse_channel.core.event_row_mac_ring import save_row_mac_ring
from synapse_channel.core.owner_only_output import write_new_owner_only_text
from synapse_channel.core.role_keys import create_role_key
from synapse_channel.core.secure_path import (
    SecurePathCreateError,
    SecurePathError,
    assert_owner_only_file_path,
    open_new_owner_only_file,
)


@pytest.fixture
def shared(tmp_path: Path) -> Path:
    """Return a folder that every account of this machine may read."""
    folder = tmp_path / "shared"
    folder.mkdir()
    if os.name == "nt":
        subprocess.run(
            ["icacls", str(folder), "/grant", "*S-1-5-32-545:(OI)(CI)(RX)"],
            check=True,
            capture_output=True,
        )
    else:
        folder.chmod(0o755)
    (folder / "plain").write_text("open to others", encoding="utf-8")
    with pytest.raises(SecurePathError):
        assert_owner_only_file_path(folder / "plain", purpose="the folder shares its files")
    return folder


def _report(file: Path) -> None:
    write_new_owner_only_text(file, "text")


def _secret(file: Path) -> None:
    write_new_owner_only_text(file, "text", secret=True)


def _row_key(file: Path) -> None:
    load_or_create_row_mac_key(file, current_max_seq=0, log_has_macs=False)


def _row_key_ring(file: Path) -> None:
    _row_key(file)
    ring, _, _ = rotate_row_mac_material(load_row_mac_key(file), cutoff_seq=5)
    save_row_mac_ring(file, ring)


@pytest.mark.parametrize("write", [_report, _secret, _row_key, _row_key_ring])
def test_a_new_file_is_closed_to_others(shared: Path, write: Callable[[Path], None]) -> None:
    """The folder shares everything, and the new file nothing."""
    write(shared / "new")
    assert_owner_only_file_path(shared / "new", purpose="a new file")


@pytest.mark.parametrize("write", [_row_key, _row_key_ring])
def test_the_hub_accepts_the_row_key_that_it_made(
    shared: Path, write: Callable[[Path], None]
) -> None:
    """A hub that starts again reads its key back, also from a shared folder."""
    write(shared / "key")
    load_row_mac_key(shared / "key")


def test_private_signing_keys_are_closed_to_others(shared: Path) -> None:
    """The commands that make key pairs protect the private half."""
    pytest.importorskip("cryptography")
    create_role_key(shared / "role", "release", 1, scope="*", days=1, trial=True)
    key, trust = shared / "aef.key", shared / "aef.trust"
    assert main(["aef", "pq-key", "new", "--out", str(key), "--trust-out", str(trust)]) == 0
    for file in (key, *(shared / "role").glob("*.pem")):
        assert_owner_only_file_path(file, purpose="a private key")
    assert len(list((shared / "role").glob("*.pem"))) == 2


@pytest.mark.parametrize("strict", [True, False])
def test_an_existing_file_is_refused_and_kept(shared: Path, strict: bool) -> None:
    """Nothing is ever written over, however the file is created."""
    with pytest.raises(FileExistsError):
        open_new_owner_only_file(shared / "plain", strict=strict)
    with pytest.raises(FileExistsError):
        write_new_owner_only_text(shared / "plain", "other", secret=strict)
    assert (shared / "plain").read_text(encoding="utf-8") == "open to others"


@pytest.mark.parametrize("strict", [True, False])
def test_a_file_that_cannot_be_created_is_an_operating_system_error(
    shared: Path, strict: bool
) -> None:
    """Callers report it like every other file that they cannot write."""
    with pytest.raises(OSError):
        open_new_owner_only_file(shared / "missing" / "key", strict=strict)
    assert issubclass(SecurePathCreateError, SecurePathError)
    assert SecurePathCreateError(13, "refused by Windows").strerror == "refused by Windows"


@pytest.mark.parametrize("secret", [True, False])
def test_a_write_that_fails_leaves_no_file(shared: Path, secret: bool) -> None:
    """Half a document is never taken for a whole one."""
    with pytest.raises(UnicodeEncodeError):
        write_new_owner_only_text(shared / "half", "\ud800", secret=secret)
    assert not (shared / "half").exists()
