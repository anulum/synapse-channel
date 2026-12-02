# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Journal integrity and signed receipts
"""Journal integrity and signed receipts."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ._public import resolve_export

if TYPE_CHECKING:
    from synapse_channel.federation_api._receipts import (
        MerkleRoot,
        RowMacKey,
        RowMacRing,
        build_root,
        check_receipt_merkle_signature,
        load_or_create_row_mac_key,
        load_receipt_signing_key,
        load_receipt_verification_key,
        render_root_markdown,
        root_to_json,
        row_mac_key_path,
        sign_merkle_commitment,
        verify_root,
    )

__all__ = [
    "MerkleRoot",
    "RowMacKey",
    "RowMacRing",
    "build_root",
    "check_receipt_merkle_signature",
    "load_or_create_row_mac_key",
    "load_receipt_signing_key",
    "load_receipt_verification_key",
    "render_root_markdown",
    "root_to_json",
    "row_mac_key_path",
    "sign_merkle_commitment",
    "verify_root",
]

__getattr__ = partial(resolve_export, __name__, dict.fromkeys(__all__, "._receipts"))
__dir__ = __all__.copy
