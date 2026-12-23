# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the root key as three shares, of which any two restore it
"""Keep the owner's root key as three shares.

The secret is the exclusive-or of three parts, two of them random. Share 1 holds
the parts 1 and 2, share 2 the parts 2 and 3, share 3 the parts 3 and 1. Any two
shares therefore hold all three parts, and one share alone leaves every value of
the secret equally possible. Losing one share loses nothing.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import secrets
from collections.abc import Sequence

from synapse_channel.core.errors import SynapseError

SHARES = (1, 2, 3)
SCHEMA = "gotm-root-share.v1"


class RootShareError(SynapseError, ValueError):
    """Raised when shares are damaged, repeated or belong to different keys."""

    code = "root_share_invalid"


def _joined(parts: Sequence[bytes]) -> bytes:
    return bytes(a ^ b ^ c for a, b, c in zip(*parts, strict=True))


def _checksum(stem: str, trial: bool, number: int, parts: dict[str, str]) -> str:
    kind = "trial" if trial else "live"
    held = [f"{name}:{parts[name]}" for name in sorted(parts)]
    text = "\n".join([SCHEMA, stem, kind, str(number), *held])
    return hashlib.sha256(text.encode()).hexdigest()


def split(secret: bytes, stem: str, *, trial: bool) -> list[dict[str, object]]:
    """Return the three shares of a secret.

    Parameters
    ----------
    secret : bytes
        The seeds of the root key.
    stem : str
        Full name of the root key, which every share repeats.
    trial : bool
        Mark the shares as those of a rehearsal.

    Returns
    -------
    list[dict[str, object]]
        One JSON document for each share.
    """
    first, second = secrets.token_bytes(len(secret)), secrets.token_bytes(len(secret))
    parts = [first, second, _joined([secret, first, second])]
    shares: list[dict[str, object]] = []
    for number in SHARES:
        held = {
            str(which): base64.b64encode(parts[which - 1]).decode("ascii")
            for which in (number, number % 3 + 1)
        }
        shares.append(
            {
                "schema": SCHEMA,
                "root_stem": stem,
                "trial": trial,
                "share": number,
                "parts": held,
                "sha256": _checksum(stem, trial, number, held),
            }
        )
    return shares


def _parts(share: dict[str, object], stem: object, trial: object) -> dict[str, bytes]:
    number, held = share.get("share"), share.get("parts")
    if share.get("schema") != SCHEMA or number not in SHARES or not isinstance(held, dict):
        raise RootShareError("this is not a share of a root key")
    if share.get("root_stem") != stem or share.get("trial") is not trial:
        raise RootShareError("the shares belong to different root keys")
    parts = {str(name): str(value) for name, value in held.items()}
    if share.get("sha256") != _checksum(str(stem), trial is True, int(str(number)), parts):
        raise RootShareError(f"share {number} is damaged")
    try:
        return {name: base64.b64decode(value, validate=True) for name, value in parts.items()}
    except binascii.Error as error:
        raise RootShareError(f"share {number} is damaged") from error


def combine(first: dict[str, object], second: dict[str, object]) -> bytes:
    """Return the secret that two different shares hold.

    Parameters
    ----------
    first : dict[str, object]
        One share.
    second : dict[str, object]
        Another share of the same key.

    Returns
    -------
    bytes
        The seeds of the root key.

    Raises
    ------
    RootShareError
        If a share is damaged, or the two are the same or of different keys.
    """
    stem, trial = first.get("root_stem"), first.get("trial")
    mine, other = _parts(first, stem, trial), _parts(second, stem, trial)
    parts = mine | other
    if first["share"] == second["share"] or sorted(parts) != ["1", "2", "3"]:
        raise RootShareError("two different shares are needed")
    if any(mine[name] != other[name] for name in mine.keys() & other.keys()):
        raise RootShareError("the shares do not fit together")
    if len({len(part) for part in parts.values()}) != 1:
        raise RootShareError("the shares do not fit together")
    return _joined([parts[name] for name in sorted(parts)])
