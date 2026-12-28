# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the key of one role and its request for a certificate
"""Make the key of a role where it is used, and ask the owner's root to certify it.

Only the request leaves the machine. It names the role, the scope and the days,
and the new key signs it, so nobody can ask for a certificate for a key that
they do not hold.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from synapse_channel.core.frame_canonical import frame_canonical_json
from synapse_channel.core.hybrid_keys import (
    ROLE_DAYS,
    HybridKey,
    HybridKeyError,
    key_stem,
    read_document,
    unverified_payload,
    verify,
)
from synapse_channel.core.owner_only_output import write_new_owner_only_text

REQUEST_TYPE = "application/vnd.gotm.role-request.v1+json"
REQUEST_FILE = "request.json"
BUNDLE_FILE = "bundle.json"
_SCOPE = re.compile(r"\*|[A-Z][A-Z0-9_-]{1,80}/(\*|[a-zA-Z0-9_.-]+)")


@dataclass(frozen=True)
class RoleRequest:
    """What a role key asks the root to certify.

    Attributes
    ----------
    bundle : dict[str, object]
        Public bundle of the role key.
    stem : str
        Full name of the role key.
    scope : str
        ``*``, ``GROUP/*`` or ``GROUP/project``.
    days : int
        How long the certificate shall hold.
    """

    bundle: dict[str, object]
    stem: str
    scope: str
    days: int


def _checked(scope: object, days: object, role: object) -> tuple[str, int]:
    limit = ROLE_DAYS.get(str(role), 0)
    if not isinstance(scope, str) or _SCOPE.fullmatch(scope) is None:
        raise HybridKeyError("the scope is '*', 'GROUP/*' or 'GROUP/project'")
    if type(days) is not int or not 1 <= days <= limit:
        raise HybridKeyError(f"a certificate for {role} holds from 1 to {limit} days")
    return scope, days


def create_role_key(
    folder: Path, role: str, epoch: int, *, scope: str, days: int | None, trial: bool
) -> str:
    """Make a role key and its request in a new folder that only the account can read.

    A role, a scope or a time that is not acceptable raises
    :class:`~synapse_channel.core.hybrid_keys.HybridKeyError`, and a folder that
    exists or cannot be written raises ``OSError``.

    Parameters
    ----------
    folder : Path
        New folder; an existing one is refused.
    role : str
        A role of :data:`~synapse_channel.core.hybrid_keys.ROLE_DAYS`.
    epoch : int
        Generation of the key, from 1.
    scope : str
        ``*``, ``GROUP/*`` or ``GROUP/project``.
    days : int | None
        Days of validity to ask for, or ``None`` for the longest time of the role.
    trial : bool
        Make a key for a rehearsal.

    Returns
    -------
    str
        Full name of the new key.
    """
    from cryptography.hazmat.primitives import serialization

    scope, days = _checked(scope, ROLE_DAYS.get(role) if days is None else days, role)
    key = HybridKey.generate(role, epoch)
    request = {"bundle": key.bundle, "delegation_scope": scope, "valid_days": days}
    envelope = key.sign(REQUEST_TYPE, request, trial=trial)
    folder.mkdir(mode=0o700, parents=True)
    for name, half in (("ed25519", key.ed25519), (key.algorithm, key.ml_dsa)):
        pem = half.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        write_new_owner_only_text(folder / f"{name}.key.pem", pem.decode("ascii"), secret=True)
    write_new_owner_only_text(folder / REQUEST_FILE, json.dumps(envelope, indent=2) + "\n")
    # The canonical text without a line end is what `synapse identity bundle-digest` reads.
    write_new_owner_only_text(
        folder / BUNDLE_FILE, frame_canonical_json(key.bundle).decode("ascii")
    )
    return key.stem


def read_request(file: Path, *, trial: bool) -> RoleRequest:
    """Read a request and check that its own key signed it.

    An ``OSError`` says that the file cannot be read.

    Parameters
    ----------
    file : Path
        The request that :func:`create_role_key` wrote.
    trial : bool
        Whether the ceremony is a rehearsal.

    Returns
    -------
    RoleRequest
        The checked request.

    Raises
    ------
    HybridKeyError
        If the request is malformed, asks for too much or was signed by another key.
    """
    envelope = read_document(file)
    claimed = unverified_payload(envelope)
    bundle = claimed.get("bundle")
    if not isinstance(bundle, dict) or set(claimed) != {"bundle", "delegation_scope", "valid_days"}:
        raise HybridKeyError(f"{file.name} is not a request for a role key")
    verify(envelope, bundle, REQUEST_TYPE, trial=trial)
    scope, days = _checked(claimed["delegation_scope"], claimed["valid_days"], bundle["role"])
    return RoleRequest(bundle, key_stem(bundle), scope, days)
