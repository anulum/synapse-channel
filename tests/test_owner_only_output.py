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

import contextlib
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from native_access_support import shared_folder
from synapse_channel.cli import main
from synapse_channel.core.aead_envelope import init_key_ring_file
from synapse_channel.core.at_rest_keys import generate_key_file, write_owner_only
from synapse_channel.core.event_row_mac import (
    load_or_create_row_mac_key,
    load_row_mac_key,
    rotate_row_mac_material,
)
from synapse_channel.core.event_row_mac_ring import save_row_mac_ring
from synapse_channel.core.identity_keys import (
    IdentityKeyError,
    generate_signing_key,
    write_signing_key,
)
from synapse_channel.core.owner_only_output import (
    replace_owner_only_text,
    write_new_owner_only_text,
    write_new_secret,
)
from synapse_channel.core.receipt_signing import generate_receipt_signing_key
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
    folder = shared_folder(tmp_path / "shared")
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


def test_a_report_written_again_replaces_an_open_file_by_a_closed_one(shared: Path) -> None:
    """The former file was open to others; its access does not pass to the new one."""
    replace_owner_only_text(shared / "plain", "zwei\r\nZeilen: ü\n")

    assert (shared / "plain").read_bytes() == "zwei\r\nZeilen: ü\n".encode()
    assert_owner_only_file_path(shared / "plain", purpose="a replaced file")
    assert [file.name for file in shared.iterdir()] == ["plain"]


def test_a_report_that_cannot_take_its_name_leaves_nothing(shared: Path) -> None:
    """The system refuses to put a file in the place of a folder."""
    (shared / "taken").mkdir()

    with pytest.raises(OSError):
        replace_owner_only_text(shared / "taken", "text")

    assert sorted(file.name for file in shared.iterdir()) == ["plain", "taken"]


def test_private_signing_keys_are_closed_to_others(shared: Path) -> None:
    """The commands that make key pairs protect the private half."""
    create_role_key(shared / "role", "release", 1, scope="*", days=1, trial=True)
    key, trust = shared / "aef.key", shared / "aef.trust"
    assert main(["aef", "pq-key", "new", "--out", str(key), "--trust-out", str(trust)]) == 0
    for file in (key, *(shared / "role").glob("*.pem")):
        assert_owner_only_file_path(file, purpose="a private key")
    assert len(list((shared / "role").glob("*.pem"))) == 2


def _token(file: Path) -> None:
    tokens = file.with_name("tokens.json")
    assert main(["token-set", "new", str(tokens), "--id", "a", "--secret-out", str(file)]) == 0


def _identity(file: Path) -> None:
    write_signing_key(file, generate_signing_key())


def _key_ring(file: Path) -> None:
    init_key_ring_file(file, service="s", purpose="p", kid="k1")


def _staged(file: Path) -> None:
    write_owner_only(file, b"key")


_WATCH: list[Callable[[str, tuple[object, ...]], None]] = []


def _observe(event: str, args: tuple[object, ...]) -> None:
    """Call the watching test before a file is opened or restricted, never for its own acts."""
    if _WATCH and event in {"open", "os.chmod"}:
        watch = _WATCH.pop()
        watch(event, args)
        _WATCH.append(watch)


sys.addaudithook(_observe)


@pytest.fixture
def watch() -> Iterator[Callable[[Callable[[str, tuple[object, ...]], None]], None]]:
    """Return a way to watch the next acts; the watching ends with the test."""
    yield _WATCH.append
    _WATCH.clear()


@pytest.mark.parametrize(
    "write",
    [
        *(_secret, _row_key, _token, _identity, _key_ring, _staged),
        *(generate_receipt_signing_key, generate_key_file),
    ],
)
def test_a_secret_goes_into_a_file_that_was_never_open_to_others(
    shared: Path,
    watch: Callable[[Callable[[str, tuple[object, ...]], None]], None],
    write: Callable[[Path], object],
) -> None:
    """The opening that takes the secret makes the file, or finds it empty and closed."""
    openings: list[str] = []

    def look(event: str, args: tuple[object, ...]) -> None:
        file, flags = Path(str(args[0])), args[2]
        if event != "open" or args[1] is not None or "secret" not in file.name:
            return
        if isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR):
            if file.exists():
                assert_owner_only_file_path(file, purpose="a file that takes a secret")
                openings.append(f"closed to others, {file.stat().st_size} bytes")
            else:
                openings.append("absent")

    watch(look)
    write(shared / "secret")
    assert openings[-1] == ("closed to others, 0 bytes" if os.name == "nt" else "absent")
    assert_owner_only_file_path(shared / "secret", purpose="a secret")


def test_a_file_put_in_its_place_gets_no_secret(
    shared: Path, watch: Callable[[Callable[[str, tuple[object, ...]], None]], None]
) -> None:
    """Whoever may write to the folder can replace the new file, and learns nothing."""
    target = shared / "key"
    decoys: list[Path] = []

    def replace(_event: str, _args: tuple[object, ...]) -> None:
        if target.exists() and not decoys:
            decoys.append(target)
            target.unlink()
            target.write_text("decoy", encoding="utf-8")

    watch(replace)
    with contextlib.suppress(SecurePathCreateError):
        write_new_secret(target, "secret")
    assert decoys == [target]
    assert not target.exists() or target.read_text(encoding="utf-8") == "decoy"


def test_a_file_with_a_second_name_gets_no_secret(
    shared: Path, watch: Callable[[Callable[[str, tuple[object, ...]], None]], None]
) -> None:
    """A name that somebody else gave to the new file would keep the key alive."""
    target, second = shared / "key", shared / "second"

    def link(_event: str, _args: tuple[object, ...]) -> None:
        if target.exists() and not second.exists():
            os.link(target, second)

    watch(link)
    with pytest.raises(IdentityKeyError, match="cannot write identity key .* 2 hard links"):
        write_signing_key(target, generate_signing_key())
    assert not target.exists()
    assert second.read_bytes() == b""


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
