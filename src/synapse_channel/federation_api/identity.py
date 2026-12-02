# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Peer registration, identity keys and TLS pins
"""Peer registration, identity keys and TLS pins."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ._public import resolve_export

if TYPE_CHECKING:
    from synapse_channel.federation_api._identity import (
        IdentityKeyError,
        MTLSPeerTrustBundle,
        MTLSTrustedPeer,
        PeerRegistrationSigner,
        certificate_sha256_pin,
        certificate_sha256_pin_from_der,
        load_peer_registration_signer,
        load_signing_key,
    )

__all__ = [
    "IdentityKeyError",
    "MTLSPeerTrustBundle",
    "MTLSTrustedPeer",
    "PeerRegistrationSigner",
    "certificate_sha256_pin",
    "certificate_sha256_pin_from_der",
    "load_peer_registration_signer",
    "load_signing_key",
]

__getattr__ = partial(resolve_export, __name__, dict.fromkeys(__all__, "._identity"))
__dir__ = __all__.copy
