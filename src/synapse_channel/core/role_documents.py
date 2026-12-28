# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — one document signed with the key of a role
"""Sign a document with the key of a role, and check such a signature offline.

The document is signed in its RFC 8785 form, so its digest does not depend on how
the file was laid out. Whether the root key certified the signer is a question of
its own, and nothing here answers it.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from synapse_channel.core.hybrid_keys import (
    HybridKey,
    HybridKeyError,
    key_stem,
    read_document,
    verify,
)
from synapse_channel.core.role_keys import REQUEST_FILE, REQUEST_TYPE, read_request
from synapse_channel.core.root_ceremony import CERTIFICATE_TYPE, REVOCATIONS_TYPE, ROOT_TYPE
from synapse_channel.core.secure_path import read_owner_only_file_bytes

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.types import PrivateKeyTypes

_DOCUMENT_TYPE = re.compile(r"application/vnd\.[a-z0-9][a-z0-9.-]{0,99}\+json")
_CEREMONY_TYPES = frozenset({CERTIFICATE_TYPE, REQUEST_TYPE, REVOCATIONS_TYPE, ROOT_TYPE})
_MAX_KEY_BYTES = 16384


@dataclass(frozen=True)
class SignedDocument:
    """What a good signature says.

    Attributes
    ----------
    stem : str
        Full name of the key that signed.
    role : str
        Role of that key.
    payload_sha256 : str
        SHA-256 of the RFC 8785 form of the document.
    """

    stem: str
    role: str
    payload_sha256: str


def _private_half(file: Path) -> PrivateKeyTypes:
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    raw = read_owner_only_file_bytes(file, purpose="role key", max_bytes=_MAX_KEY_BYTES)
    try:
        return load_pem_private_key(raw, password=None)
    except (ValueError, TypeError) as error:
        raise HybridKeyError(f"{file.name} holds no private key that can be read") from error


def load_role_key(folder: Path) -> tuple[HybridKey, bool]:
    """Return the key that ``synapse identity role-key`` left in a folder.

    Parameters
    ----------
    folder : Path
        The folder with both private keys and the request.

    Returns
    -------
    HybridKey
        The key, once both halves are the ones that the request names.
    bool
        Whether the key was made for a rehearsal.

    Raises
    ------
    HybridKeyError
        If a file is missing its key, or the key is not the one of the request.
    """
    from cryptography.hazmat.primitives.asymmetric import ed25519, mldsa

    trial = read_document(folder / REQUEST_FILE).get("dry_run") is True
    request = read_request(folder / REQUEST_FILE, trial=trial)
    _, _, role, epoch, _ = request.stem.split(":")
    classical = _private_half(folder / "ed25519.key.pem")
    post_quantum = _private_half(folder / "ml-dsa-65.key.pem")
    if isinstance(classical, ed25519.Ed25519PrivateKey) and isinstance(
        post_quantum, mldsa.MLDSA65PrivateKey
    ):
        key = HybridKey(role, int(epoch.removeprefix("e")), classical, post_quantum)
        if key.stem == request.stem:
            return key, trial
    raise HybridKeyError("the folder holds another key than the one its request names")


def sign_document(
    folder: Path, payload_type: str, document: Mapping[str, object]
) -> tuple[dict[str, object], SignedDocument]:
    """Sign a document with the key in a folder.

    The key of a rehearsal signs a rehearsal, which no ordinary check accepts. The errors
    of :func:`load_role_key` pass through.

    Parameters
    ----------
    folder : Path
        The folder of the role key.
    payload_type : str
        Media type of the document, ``application/vnd.<name>+json``.
    document : Mapping[str, object]
        What to sign.

    Returns
    -------
    dict[str, object]
        The envelope with both signatures.
    SignedDocument
        Who signed what.

    Raises
    ------
    HybridKeyError
        If the type is malformed, or only the root ceremony signs such documents.
    """
    if _DOCUMENT_TYPE.fullmatch(payload_type) is None:
        raise HybridKeyError("the type of a document is application/vnd.<name>+json")
    if payload_type in _CEREMONY_TYPES:
        raise HybridKeyError("a document of this type is made in the root ceremony alone")
    key, trial = load_role_key(folder)
    envelope = key.sign(payload_type, dict(document), trial=trial)
    return envelope, check_document(envelope, key.bundle, payload_type, trial=trial)


def check_document(
    envelope: Mapping[str, object], bundle: Mapping[str, object], payload_type: str, *, trial: bool
) -> SignedDocument:
    """Check both signatures of a document against the public bundle of its signer.

    A signature that is not good raises
    :class:`~synapse_channel.core.hybrid_keys.HybridKeyError`.

    Parameters
    ----------
    envelope : Mapping[str, object]
        The envelope that :func:`sign_document` returned.
    bundle : Mapping[str, object]
        Public bundle of the expected signer.
    payload_type : str
        The media type that the caller expects.
    trial : bool
        Whether a rehearsal is expected.

    Returns
    -------
    SignedDocument
        Who signed what; the caller compares the name of the key with a trusted record.
    """
    payload = verify(envelope, bundle, payload_type, trial=trial)
    digest = hashlib.sha256(payload).hexdigest()
    return SignedDocument(key_stem(bundle), str(bundle["role"]), digest)
