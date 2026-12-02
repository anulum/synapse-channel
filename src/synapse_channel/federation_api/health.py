# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Fleet health and entitlement advertisements
"""Fleet health and entitlement advertisements."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ._public import resolve_export

if TYPE_CHECKING:
    from synapse_channel.federation_api._health import (
        EntitlementAdvertError,
        build_local_fleet_health,
        validate_advert,
    )

__all__ = [
    "EntitlementAdvertError",
    "build_local_fleet_health",
    "validate_advert",
]

__getattr__ = partial(resolve_export, __name__, dict.fromkeys(__all__, "._health"))
__dir__ = __all__.copy
