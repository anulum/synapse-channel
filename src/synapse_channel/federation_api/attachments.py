# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Attachment grants, storage and peer fetch
"""Attachment grants, storage and peer fetch."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ._public import resolve_export

if TYPE_CHECKING:
    from synapse_channel.federation_api._attachments import (
        MAX_CHUNK_BYTES,
        AttachmentError,
        AttachmentStore,
        request_attachment,
    )

__all__ = [
    "AttachmentError",
    "AttachmentStore",
    "MAX_CHUNK_BYTES",
    "request_attachment",
]

__getattr__ = partial(resolve_export, __name__, dict.fromkeys(__all__, "._attachments"))
__dir__ = __all__.copy
