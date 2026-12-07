# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — offline local model catalogue storage
"""Read bounded local catalogue files and install verified snapshots atomically."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from synapse_channel.core.protocol import loads_document
from synapse_channel.participants.model_catalogue import (
    CatalogueError,
    ModelCatalogue,
    read_model_catalogue,
)

_MAX_JSON_BYTES = 1024 * 1024


def default_model_catalogue_path() -> Path:
    """Return the per-user path shared by import and participant orchestration."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config / "synapse" / "model-catalog.json"


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate keys instead of silently making the last one effective."""
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise CatalogueError("duplicate key in model catalogue JSON")
    return fields


def read_catalogue_json(path: Path) -> object:
    """Read a bounded local JSON document without accessing any source URL."""
    with path.open("rb") as stream:
        data = stream.read(_MAX_JSON_BYTES + 1)
    if len(data) > _MAX_JSON_BYTES:
        raise CatalogueError("model catalogue input exceeds 1 MiB")
    try:
        payload: object = loads_document(data, object_pairs_hook=_unique_fields)
    except CatalogueError:
        raise
    except (ValueError, RecursionError) as error:
        raise CatalogueError("invalid model catalogue JSON") from error
    return payload


def load_model_catalogue(path: Path) -> ModelCatalogue:
    """Read and validate a named model catalogue snapshot."""
    return read_model_catalogue(read_catalogue_json(path))


def load_configured_catalogue() -> ModelCatalogue | None:
    """Load the installed snapshot, treating only its absence as unconfigured."""
    try:
        return load_model_catalogue(default_model_catalogue_path())
    except FileNotFoundError:
        return None


def install_model_catalogue(path: Path, catalogue: ModelCatalogue) -> None:
    """Replace one local snapshot atomically after validating its encoded size."""
    encoded = (json.dumps(catalogue.to_payload(), indent=2, allow_nan=False) + "\n").encode()
    if len(encoded) > _MAX_JSON_BYTES:
        raise CatalogueError("formatted model catalogue exceeds 1 MiB")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        temporary = Path(staged.name)
        try:
            staged.write(encoded)
            staged.flush()
            os.fsync(staged.fileno())
            staged.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
