# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — JSON documents that a command takes from a file
"""Read a JSON object that a command hands on to the hub, strictly and with a size limit."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from synapse_channel.core.aef_canonical import canonicalize_json
from synapse_channel.core.protocol import loads_document

MAX_OBJECT_BYTES = 64 * 1024
"""The largest file that is read."""

__all__ = ["MAX_OBJECT_BYTES", "read_json_object"]


def read_json_object(path: Path, name: str) -> dict[str, Any]:
    """Read one JSON object with whole numbers only and no repeated key.

    Parameters
    ----------
    path : Path
        The file; it is not changed.
    name : str
        What the document is, for the text of a refusal.

    Returns
    -------
    dict[str, Any]
        The object.

    Raises
    ------
    ValueError
        When the file is too large, or holds something else.
    """
    with path.open("rb") as handle:
        data = handle.read(MAX_OBJECT_BYTES + 1)
    if len(data) > MAX_OBJECT_BYTES:
        raise ValueError(f"the {name} is larger than {MAX_OBJECT_BYTES} bytes")
    document = loads_document(canonicalize_json(data))
    if not isinstance(document, dict):
        raise ValueError(f"the {name} is not a JSON object")
    return document
