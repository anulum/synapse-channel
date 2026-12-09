# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — permission profiles: the options a host's owner gives a restored seat
"""Permission profiles: the options a restore adds to a seat's resume command.

The shipped resume forms carry no permission option. A host's owner may name
profiles in ``$XDG_CONFIG_HOME/synapse/permissions.json``
(``~/.config/synapse/permissions.json``), under ``hosts`` and the host name,
and give seats one by identity::

    {"hosts": {"ws": {
        "profiles": {"owner-bypass": {"agy": ["--dangerously-skip-permissions"]}},
        "seats": {"PROJECT/agy-seat": "owner-bypass"}}}}

A seat's profile is the one its ledger row recorded, or else the one the
host's ``seats`` gives its identity. The restore adds the profile's options
for the seat's vendor right after the vendor's executable, where each CLI
takes its own permission options. A seat whose profile this host does not
define, or defines without options for the seat's vendor, is held back: it
never starts with permissions other than the ones its owner set.

The options run with this user's rights, so the file must belong to this user
and be writable by nobody else. A file that is not as described is an error,
never read in part; a missing file means no profiles.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from synapse_channel.core.protocol import loads_document
from synapse_channel.session_ledger_vendors import SESSION_ID_SHAPES

PROFILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
"""A profile's name: a plain token."""

MAX_OPTIONS = 16
"""The most options one profile gives one vendor."""

MAX_OPTION_CHARS = 256
"""The longest option a profile may give."""

HOST_KEYS = frozenset({"profiles", "seats"})
"""The only keys a host's entry may hold."""


@dataclass(frozen=True)
class Profiles:
    """A host's permission profiles and the seats they are given to."""

    profiles: Mapping[str, Mapping[str, tuple[str, ...]]] = field(default_factory=dict)
    seats: Mapping[str, str] = field(default_factory=dict)

    def name_for(self, identity: str, recorded: object) -> str | None:
        """Return the seat's profile: the one its row recorded, else the host's for it."""
        if recorded:
            return str(recorded)
        return self.seats.get(identity)

    def options(self, name: str, vendor: str | None) -> tuple[str, ...] | None:
        """Return the options profile ``name`` gives ``vendor``, or ``None`` when it gives none."""
        return self.profiles.get(name, {}).get(vendor or "")


NO_PROFILES = Profiles()
"""The profiles of a host without a profile file."""


def profiles_path(environ: Mapping[str, str]) -> Path | None:
    """Return the permission profile file the environment names, if any."""
    base = environ.get("XDG_CONFIG_HOME", "").strip()
    home = environ.get("HOME", "").strip()
    if base and Path(base).is_absolute():
        return Path(base) / "synapse" / "permissions.json"
    return Path(home) / ".config" / "synapse" / "permissions.json" if home else None


def _owned_by_this_user(path: Path) -> None:
    """Refuse a file that another user owns or may write."""
    info = path.stat()
    if not hasattr(os, "geteuid"):
        return
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ValueError(f"{path} must belong to this user and be writable by nobody else")


def _options(path: Path, where: str, value: object) -> tuple[str, ...]:
    """Return a vendor's options as given, or refuse them."""
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= MAX_OPTIONS
        or not all(
            isinstance(option, str)
            and 1 <= len(option) <= MAX_OPTION_CHARS
            and option.isprintable()
            for option in value
        )
    ):
        raise ValueError(
            f"{path}: {where} must be a list of 1 to {MAX_OPTIONS} printable options, "
            f"each at most {MAX_OPTION_CHARS} characters"
        )
    return tuple(value)


def _profiles(path: Path, host: str, given: object) -> dict[str, dict[str, tuple[str, ...]]]:
    """Return a host's profiles, each vendor's options checked."""
    if not isinstance(given, dict):
        raise ValueError(f"{path}: hosts.{host}.profiles must be an object")
    found: dict[str, dict[str, tuple[str, ...]]] = {}
    for name, vendors in given.items():
        if not PROFILE_NAME.fullmatch(name):
            raise ValueError(f"{path}: {name!r} is not a profile name (a plain token)")
        if not isinstance(vendors, dict) or not vendors:
            raise ValueError(f"{path}: profile {name} must give options to at least one vendor")
        unknown = sorted(set(vendors) - set(SESSION_ID_SHAPES))
        if unknown:
            raise ValueError(f"{path}: profile {name} names an unknown vendor: {unknown[0]}")
        found[name] = {
            vendor: _options(path, f"profile {name}, vendor {vendor}", options)
            for vendor, options in vendors.items()
        }
    return found


def _seats(path: Path, host: str, given: object, defined: Mapping[str, object]) -> dict[str, str]:
    """Return which profile each seat is given; every one must be defined."""
    if not isinstance(given, dict):
        raise ValueError(f"{path}: hosts.{host}.seats must be an object")
    for identity, name in given.items():
        if not identity or not isinstance(name, str) or name not in defined:
            raise ValueError(f"{path}: seat {identity!r} is given a profile this host lacks")
    return dict(given)


def load_profiles(path: Path | None, host: str) -> Profiles:
    """Return this host's permission profiles.

    Parameters
    ----------
    path : pathlib.Path or None
        The profile file; a missing one gives :data:`NO_PROFILES`.
    host : str
        This host's name, the key under ``hosts``.

    Returns
    -------
    Profiles
        The host's profiles and seat assignments; empty when the file names
        no entry for the host.

    Raises
    ------
    ValueError
        When the file cannot be read, belongs to another user, may be written
        by another, or is not as the module describes.
    """
    if path is None or not path.exists():
        return NO_PROFILES
    try:
        _owned_by_this_user(path)
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"{path} cannot be read: {exc}") from exc
    try:
        document = loads_document(text)
    except ValueError as exc:
        raise ValueError(f"{path} is not JSON: {exc}") from exc
    hosts = document.get("hosts") if isinstance(document, dict) else None
    if not isinstance(hosts, dict):
        raise ValueError(f"{path} must hold an object with a 'hosts' object")
    given = hosts.get(host, {})
    if not isinstance(given, dict):
        raise ValueError(f"{path}: hosts.{host} must be an object")
    unknown = sorted(set(given) - HOST_KEYS)
    if unknown:
        raise ValueError(f"{path}: hosts.{host} holds an unknown key: {unknown[0]}")
    profiles = _profiles(path, host, given.get("profiles", {}))
    return Profiles(profiles, _seats(path, host, given.get("seats", {}), profiles))
