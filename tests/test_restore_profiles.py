# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the permission profiles a host's owner gives restored seats
"""Permission profiles: where they are read, what a file must be, and what a seat gets."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from _platform_caps import requires_geteuid, requires_posix_mode_bits
from synapse_channel.restore_profiles import (
    MAX_OPTION_CHARS,
    MAX_OPTIONS,
    NO_PROFILES,
    Profiles,
    load_profiles,
    profiles_path,
)

HOST = "ws"
BYPASS = {"agy": ["--dangerously-skip-permissions"], "claude": ["--permission-mode", "acceptEdits"]}


def _write(path: Path, document: object, *, mode: int = 0o600) -> Path:
    path.write_text(json.dumps(document), encoding="utf-8")
    path.chmod(mode)
    return path


def _host(entry: object) -> dict[str, object]:
    return {"hosts": {HOST: entry}}


# --- where the file is ---------------------------------------------------------------------


def test_the_file_lies_in_the_users_configuration() -> None:
    assert profiles_path({"XDG_CONFIG_HOME": "/cfg", "HOME": "/h"}) == Path(
        "/cfg/synapse/permissions.json"
    )
    assert profiles_path({"XDG_CONFIG_HOME": "relative", "HOME": "/h"}) == Path(
        "/h/.config/synapse/permissions.json"
    )
    assert profiles_path({"HOME": " "}) is None
    assert profiles_path({}) is None


def test_no_file_means_no_profiles(tmp_path: Path) -> None:
    assert load_profiles(None, HOST) is NO_PROFILES
    assert load_profiles(tmp_path / "permissions.json", HOST) is NO_PROFILES


# --- what a file must be -------------------------------------------------------------------


def test_a_host_gets_its_profiles_and_seats(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "permissions.json",
        {
            "hosts": {
                HOST: {"profiles": {"owner-bypass": BYPASS}, "seats": {"P/agy": "owner-bypass"}},
                "other": {"profiles": {"x": {"codex": ["--full-auto"]}}},
            }
        },
    )
    found = load_profiles(path, HOST)
    assert found.profiles == {
        "owner-bypass": {
            "agy": ("--dangerously-skip-permissions",),
            "claude": ("--permission-mode", "acceptEdits"),
        }
    }
    assert found.seats == {"P/agy": "owner-bypass"}
    assert load_profiles(path, "elsewhere") == Profiles()  # no entry for this host


@requires_posix_mode_bits
@pytest.mark.parametrize("mode", [0o666, 0o620, 0o602])
def test_a_file_another_user_may_write_is_refused(tmp_path: Path, mode: int) -> None:
    path = _write(tmp_path / "permissions.json", _host({}), mode=mode)
    with pytest.raises(ValueError, match="writable by nobody else"):
        load_profiles(path, HOST)


@requires_geteuid
def test_a_file_another_user_owns_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "permissions.json", _host({}))
    owner = path.stat().st_uid
    monkeypatch.setattr("os.geteuid", lambda: owner + 1)
    with pytest.raises(ValueError, match="must belong to this user"):
        load_profiles(path, HOST)


def test_without_user_ids_the_owner_is_not_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path / "permissions.json", _host({"profiles": {"p": BYPASS}}))
    monkeypatch.delattr(os, "geteuid", raising=False)
    assert set(load_profiles(path, HOST).profiles) == {"p"}


def test_a_file_that_cannot_be_read_or_is_not_json_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "permissions.json"
    folder.mkdir(mode=0o700)
    folder.chmod(0o700)
    with pytest.raises(ValueError, match="cannot be read"):
        load_profiles(folder, HOST)
    path = tmp_path / "broken.json"
    path.write_text("{", encoding="utf-8")
    path.chmod(0o600)
    with pytest.raises(ValueError, match="is not JSON"):
        load_profiles(path, HOST)


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ([], "with a 'hosts' object"),
        ({"profiles": {}}, "with a 'hosts' object"),
        (_host([]), f"hosts.{HOST} must be an object"),
        (_host({"profile": {}}), "unknown key: profile"),
        (_host({"profiles": []}), "profiles must be an object"),
        (_host({"profiles": {"-x": BYPASS}}), "is not a profile name"),
        (_host({"profiles": {"a b": BYPASS}}), "is not a profile name"),
        (_host({"profiles": {"p": {}}}), "at least one vendor"),
        (_host({"profiles": {"p": ["--x"]}}), "at least one vendor"),
        (_host({"profiles": {"p": {"vim": ["--x"]}}}), "unknown vendor: vim"),
        (_host({"profiles": {"p": {"agy": "--x"}}}), "list of 1 to"),
        (_host({"profiles": {"p": {"agy": []}}}), "list of 1 to"),
        (_host({"profiles": {"p": {"agy": ["--x"] * (MAX_OPTIONS + 1)}}}), "list of 1 to"),
        (_host({"profiles": {"p": {"agy": [7]}}}), "list of 1 to"),
        (_host({"profiles": {"p": {"agy": [""]}}}), "list of 1 to"),
        (_host({"profiles": {"p": {"agy": ["x" * (MAX_OPTION_CHARS + 1)]}}}), "list of 1 to"),
        (_host({"profiles": {"p": {"agy": ["--x\n--y"]}}}), "list of 1 to"),
        (_host({"profiles": {"p": BYPASS}, "seats": []}), "seats must be an object"),
        (_host({"profiles": {"p": BYPASS}, "seats": {"P/a": "q"}}), "a profile this host lacks"),
        (_host({"profiles": {"p": BYPASS}, "seats": {"P/a": 7}}), "a profile this host lacks"),
        (_host({"profiles": {"p": BYPASS}, "seats": {"": "p"}}), "a profile this host lacks"),
    ],
)
def test_a_file_not_as_described_is_refused_whole(
    tmp_path: Path, document: object, message: str
) -> None:
    path = _write(tmp_path / "permissions.json", document)
    with pytest.raises(ValueError, match=message):
        load_profiles(path, HOST)


def test_the_largest_profile_the_bounds_allow_is_read(tmp_path: Path) -> None:
    options = ["x" * MAX_OPTION_CHARS] * MAX_OPTIONS
    path = _write(tmp_path / "permissions.json", _host({"profiles": {"p": {"codex": options}}}))
    assert load_profiles(path, HOST).options("p", "codex") == tuple(options)


# --- what a seat gets ----------------------------------------------------------------------


def test_a_recorded_profile_wins_over_the_hosts_choice() -> None:
    profiles = Profiles({"p": {"agy": ("--x",)}}, {"P/a": "p"})
    assert profiles.name_for("P/a", None) == "p"
    assert profiles.name_for("P/a", "") == "p"
    assert profiles.name_for("P/a", "recorded") == "recorded"
    assert profiles.name_for("P/a", 7) == "7"  # never a valid name: the seat is held back
    assert profiles.name_for("P/b", None) is None


def test_a_profile_gives_options_only_to_its_vendors() -> None:
    profiles = Profiles({"p": {"agy": ("--x",)}})
    assert profiles.options("p", "agy") == ("--x",)
    assert profiles.options("p", "claude") is None
    assert profiles.options("p", None) is None
    assert profiles.options("q", "agy") is None
