# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Owner-only input checks
"""Owner-only input checks."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ._public import resolve_export

if TYPE_CHECKING:
    from synapse_channel.federation_api._security import (
        SecurePathError,
        WindowsAce,
        assert_owner_only_file_path,
        current_user_key,
        evaluate_windows_owner_only_policy,
    )

__all__ = [
    "SecurePathError",
    "WindowsAce",
    "assert_owner_only_file_path",
    "current_user_key",
    "evaluate_windows_owner_only_policy",
]

__getattr__ = partial(resolve_export, __name__, dict.fromkeys(__all__, "._security"))
__dir__ = __all__.copy
