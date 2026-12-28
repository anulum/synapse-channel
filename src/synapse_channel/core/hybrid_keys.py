# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — keys that sign with Ed25519 and ML-DSA together
"""Make and use the hybrid keys that the owner's root delegates.

A hybrid key is one Ed25519 key and one ML-DSA key for one role and one epoch.
Both sign the same text, and a signature counts only when both are right. The
text starts with a domain of its own and with the name of the key, so neither
half passes as an ordinary DSSE signature when the other is taken away.

The name of a key is the digest of its public bundle; see
:mod:`synapse_channel.core.rehearsal_bundle` for the form of the bundle.
"""

from __future__ import annotations

import base64
import binascii
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.frame_canonical import frame_canonical_json
from synapse_channel.core.protected_write_json import (
    ProtectedWriteJsonError,
    ProtectedWriteJsonLimits,
    decode_protected_write_json,
)
from synapse_channel.core.rehearsal_bundle import identity

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.asymmetric.mldsa import (
        MLDSA65PrivateKey,
        MLDSA87PrivateKey,
    )

ROOT = "root"
ROLE_DAYS = {
    "group_intermediate": 365,
    "committer_seat": 30,
    "reviewer": 30,
    "release": 180,
    "rigor_gate": 180,
    "hub_sequencer": 90,
    "uwg_service": 90,
    "revocation_delegate": 365,
    "approver": 30,
    "observer": 90,
    "custodian": 90,
}
"""The delegated roles and the longest time, in days, that a certificate gives each."""

SEED_BYTES = 32
_DOMAIN = b"gotm.hybrid-dsse.v1"
_TRIAL_DOMAIN = _DOMAIN + b".dry-run"
_LIMITS = ProtectedWriteJsonLimits(1048576, 8, 65536, 8192)


class HybridKeyError(SynapseError, ValueError):
    """Raised when a hybrid key, a bundle or a signed document is not acceptable."""

    code = "hybrid_key_invalid"


def _signed_text(stem: str, payload_type: str, payload: bytes, domain: bytes) -> bytes:
    kind = payload_type.encode()
    pae = b"DSSEv1 %d %b %d %b" % (len(kind), kind, len(payload), payload)
    return b"\x00".join((domain, stem.encode("ascii"), pae))


def _text(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


@dataclass(frozen=True, repr=False)
class HybridKey:
    """The two private keys of one role and epoch.

    Attributes
    ----------
    role : str
        ``root`` or a role of :data:`ROLE_DAYS`.
    epoch : int
        Generation of the key, from 1.
    ed25519 : Ed25519PrivateKey
        The classical half.
    ml_dsa : MLDSA65PrivateKey | MLDSA87PrivateKey
        The post-quantum half: ML-DSA-87 for the root and ML-DSA-65 for every other role.
    """

    role: str
    epoch: int
    ed25519: Ed25519PrivateKey
    ml_dsa: MLDSA65PrivateKey | MLDSA87PrivateKey

    @classmethod
    def from_seeds(cls, role: str, epoch: int, seeds: bytes) -> HybridKey:
        """Return the key that two seeds give.

        Parameters
        ----------
        role : str
            ``root`` or a role of :data:`ROLE_DAYS`.
        epoch : int
            Generation of the key, from 1.
        seeds : bytes
            The seed of Ed25519 and then the seed of ML-DSA, 32 bytes each.

        Returns
        -------
        HybridKey
            The same key for the same input, on every machine.

        Raises
        ------
        HybridKeyError
            If the role is unknown or the seeds have a wrong length.
        """
        from cryptography.hazmat.primitives.asymmetric import ed25519, mldsa

        if role != ROOT and role not in ROLE_DAYS:
            raise HybridKeyError(f"unknown role: {role!r}")
        if len(seeds) != 2 * SEED_BYTES:
            raise HybridKeyError(f"expected {2 * SEED_BYTES} bytes of seeds, got {len(seeds)}")
        kind = mldsa.MLDSA87PrivateKey if role == ROOT else mldsa.MLDSA65PrivateKey
        return cls(
            role,
            epoch,
            ed25519.Ed25519PrivateKey.from_private_bytes(seeds[:SEED_BYTES]),
            kind.from_seed_bytes(seeds[SEED_BYTES:]),
        )

    @classmethod
    def generate(cls, role: str, epoch: int) -> HybridKey:
        """Return a new random key; see :meth:`from_seeds` for the parameters."""
        return cls.from_seeds(role, epoch, secrets.token_bytes(2 * SEED_BYTES))

    @property
    def seeds(self) -> bytes:
        """Return the two seeds, from which :meth:`from_seeds` makes this key again."""
        return self.ed25519.private_bytes_raw() + self.ml_dsa.private_bytes_raw()

    @property
    def algorithm(self) -> str:
        """Return the name of the post-quantum half."""
        return "ml-dsa-87" if self.role == ROOT else "ml-dsa-65"

    @property
    def bundle(self) -> dict[str, object]:
        """Return the public bundle, whose digest names the key."""
        return {
            "schema": "gotm-key-bundle.v1",
            "role": self.role,
            "epoch": self.epoch,
            "algs": ["ed25519", self.algorithm],
            "pubkeys": {
                "ed25519": _text(self.ed25519.public_key().public_bytes_raw()),
                self.algorithm: _text(self.ml_dsa.public_key().public_bytes_raw()),
            },
        }

    @property
    def stem(self) -> str:
        """Return the full name of the key."""
        return key_stem(self.bundle)

    def sign(self, payload_type: str, document: object, *, trial: bool) -> dict[str, object]:
        """Sign a document with both halves.

        Parameters
        ----------
        payload_type : str
            Media type of the document.
        document : object
            JSON value; its RFC 8785 form is what is signed.
        trial : bool
            Mark the envelope as a rehearsal, which no ordinary verifier accepts.

        Returns
        -------
        dict[str, object]
            DSSE envelope with one signature of each half.
        """
        domain = _TRIAL_DOMAIN if trial else _DOMAIN
        payload, stem = frame_canonical_json(document), self.stem
        text = _signed_text(stem, payload_type, payload, domain)
        envelope: dict[str, object] = {
            "payloadType": payload_type,
            "payload": _text(payload),
            "signatures": [
                {"keyid": f"{stem}:ed25519", "sig": _text(self.ed25519.sign(text))},
                {
                    "keyid": f"{stem}:{self.algorithm}",
                    "sig": _text(self.ml_dsa.sign(text, context=domain)),
                },
            ],
        }
        return envelope | {"dry_run": True} if trial else envelope


def read_document(source: Path | bytes) -> dict[str, object]:
    """Read one JSON object with a bounded size and without repeated names.

    An ``OSError`` says that the file cannot be read.

    Parameters
    ----------
    source : Path | bytes
        A file, or the text itself.

    Returns
    -------
    dict[str, object]
        The decoded object.

    Raises
    ------
    HybridKeyError
        If this is not such a document.
    """
    if isinstance(source, Path):
        with source.open("rb") as stream:
            raw = stream.read(_LIMITS.max_wire_bytes + 1)
    else:
        raw = source
    try:
        return decode_protected_write_json(raw, limits=_LIMITS)
    except ProtectedWriteJsonError as error:
        raise HybridKeyError(f"not a document of this kind: {error}") from error


def unverified_payload(envelope: Mapping[str, object]) -> dict[str, object]:
    """Return the document of an envelope whose signer is named only inside it.

    An envelope without a document raises :class:`HybridKeyError`.

    Parameters
    ----------
    envelope : Mapping[str, object]
        The envelope that :meth:`HybridKey.sign` made.

    Returns
    -------
    dict[str, object]
        The document; :func:`verify` has to follow before anything uses it.
    """
    return read_document(_raw(envelope.get("payload")))


def key_stem(bundle: Mapping[str, object]) -> str:
    """Return the full name of the key that a public bundle describes.

    Parameters
    ----------
    bundle : Mapping[str, object]
        A ``gotm-key-bundle.v1`` document.

    Returns
    -------
    str
        ``gotm:key:<role>:e<epoch>:<digest>``.

    Raises
    ------
    HybridKeyError
        If the bundle is malformed.
    """
    try:
        return str(identity(frame_canonical_json(dict(bundle)))["stem"])
    except ValueError as error:
        raise HybridKeyError(f"not a public key bundle: {error}") from error


def _raw(text: object) -> bytes:
    try:
        return base64.b64decode(str(text), validate=True)
    except binascii.Error as error:
        raise HybridKeyError("the envelope is malformed") from error


def _public_keys(bundle: Mapping[str, object]) -> list[bytes]:
    public = bundle["pubkeys"]
    return [_raw(key) for _, key in sorted(public.items())] if isinstance(public, dict) else []


def _signatures(envelope: Mapping[str, object]) -> dict[str, bytes]:
    halves = envelope.get("signatures")
    if not isinstance(halves, list) or not all(isinstance(half, dict) for half in halves):
        raise HybridKeyError("the envelope is malformed")
    return {str(half.get("keyid")): _raw(half.get("sig")) for half in halves}


def verify(
    envelope: Mapping[str, object], bundle: Mapping[str, object], payload_type: str, *, trial: bool
) -> bytes:
    """Check both signatures of an envelope.

    Parameters
    ----------
    envelope : Mapping[str, object]
        The envelope that :meth:`HybridKey.sign` made.
    bundle : Mapping[str, object]
        Public bundle of the expected signer.
    payload_type : str
        The media type that the caller expects.
    trial : bool
        Whether a rehearsal is expected; the other kind is refused.

    Returns
    -------
    bytes
        The signed document in its canonical form.

    Raises
    ------
    HybridKeyError
        If anything in the envelope differs from what the signer would have written.
    """
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric import ed25519, mldsa

    stem, root = key_stem(bundle), bundle["role"] == ROOT
    classical, post_quantum = _public_keys(bundle)
    names = [f"{stem}:ed25519", f"{stem}:ml-dsa-87" if root else f"{stem}:ml-dsa-65"]
    if envelope.get("dry_run", False) is not trial:
        raise HybridKeyError("a rehearsal and a live document do not mix")
    halves = _signatures(envelope)
    if envelope.get("payloadType") != payload_type or sorted(halves) != sorted(names):
        raise HybridKeyError("another key signed this, or it is another kind of document")
    payload = _raw(envelope.get("payload"))
    domain = _TRIAL_DOMAIN if trial else _DOMAIN
    text = _signed_text(stem, payload_type, payload, domain)
    kind = mldsa.MLDSA87PublicKey if root else mldsa.MLDSA65PublicKey
    try:
        ed25519.Ed25519PublicKey.from_public_bytes(classical).verify(halves[names[0]], text)
        kind.from_public_bytes(post_quantum).verify(halves[names[1]], text, context=domain)
    except InvalidSignature as error:
        raise HybridKeyError("a signature is wrong") from error
    return payload
