# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Claim forwarding requests and results
"""Claim forwarding requests and results."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ._public import resolve_export

if TYPE_CHECKING:
    from synapse_channel.federation_api._claims import (
        DEFAULT_FORWARD_TIMEOUT,
        ClaimForwardError,
        ClaimForwardRequest,
        ClaimForwardResult,
        ClaimWireError,
        encode_claim_forward_request,
        forward_claim,
    )

__all__ = [
    "ClaimForwardError",
    "ClaimForwardRequest",
    "ClaimForwardResult",
    "ClaimWireError",
    "DEFAULT_FORWARD_TIMEOUT",
    "encode_claim_forward_request",
    "forward_claim",
]

__getattr__ = partial(resolve_export, __name__, dict.fromkeys(__all__, "._claims"))
__dir__ = __all__.copy
