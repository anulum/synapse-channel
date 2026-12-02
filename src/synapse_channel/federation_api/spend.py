# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Shared-spend requests and grant validation
"""Shared-spend requests and grant validation."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ._public import resolve_export

if TYPE_CHECKING:
    from synapse_channel.federation_api._spend import (
        DEFAULT_SPEND_TIMEOUT,
        Connector,
        OwnerRevocation,
        SpendEpochError,
        SpendTransportError,
        SpendTransportTimeoutError,
        request_spend,
        usable_grant,
        verify_owner_revocation,
    )

__all__ = [
    "Connector",
    "DEFAULT_SPEND_TIMEOUT",
    "OwnerRevocation",
    "SpendEpochError",
    "SpendTransportError",
    "SpendTransportTimeoutError",
    "request_spend",
    "usable_grant",
    "verify_owner_revocation",
]

__getattr__ = partial(resolve_export, __name__, dict.fromkeys(__all__, "._spend"))
__dir__ = __all__.copy
