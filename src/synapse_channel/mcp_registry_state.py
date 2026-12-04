# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — atomic registry generation state
"""Keep accepted registry content and rotation roots in one owner-only update."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

from synapse_channel.advisory_lock import locked
from synapse_channel.core.aef_canonical import canonical_json, canonicalize_json
from synapse_channel.core.secret_files import read_secret_file
from synapse_channel.core.secure_path import apply_owner_only_file
from synapse_channel.durable_dir import sync_directory
from synapse_channel.mcp_registry import (
    REGISTRY_LIMIT,
    VerifiedRegistry,
    registry_trust,
    verify_registry,
)
from synapse_channel.mcp_registry_schema import object_fields, validate_document


class RegistryForkError(ValueError):
    """Two authenticated documents claim the same generation with different content."""


class RegistryStore:
    """Serialize accepted registry generations and authenticated trust transitions.

    Parameters
    ----------
    path : pathlib.Path
        Owner-only local state file in its own private directory.
    seed : object
        Explicit owner-provisioned seed public-key bundle.
    """

    def __init__(self, path: Path, seed: object) -> None:
        registry_trust(seed)
        self.path = path
        self.seed = canonical_json(seed)
        self.seed_digest = "sha256:" + hashlib.sha256(self.seed).hexdigest()

    def _read(self) -> tuple[VerifiedRegistry, object] | None:
        if not self.path.exists() and not self.path.is_symlink():
            return None
        raw = read_secret_file(
            self.path, flag="registry state", require_single_link=True, limit=4 * REGISTRY_LIMIT
        )
        record = object_fields(
            json.loads(canonicalize_json(raw)),
            {"schema", "seed_digest", "generation", "digest", "registry", "trust"},
        )
        if (
            record["schema"] != "synapse.mcp-registry-state.v1"
            or record["seed_digest"] != self.seed_digest
        ):
            raise ValueError("registry state seed binding is invalid")
        content = record["registry"]
        if not isinstance(content, str):
            raise ValueError("registry state content is invalid")
        registry = verify_registry(content.encode("utf-8"), record["trust"])
        if (
            type(record["generation"]) is not int
            or record["generation"] != registry.generation
            or record["digest"] != registry.digest
        ):
            raise ValueError("registry state generation binding is invalid")
        return registry, record["trust"]

    def _write(self, registry: VerifiedRegistry, trust: object) -> None:
        record = {
            "schema": "synapse.mcp-registry-state.v1",
            "seed_digest": self.seed_digest,
            "generation": registry.generation,
            "digest": registry.digest,
            "registry": registry.canonical.decode("utf-8"),
            "trust": trust,
        }
        handle = tempfile.NamedTemporaryFile(
            mode="wb", prefix=self.path.name + ".", dir=self.path.parent, delete=False
        )
        temporary = Path(handle.name)
        try:
            with handle:
                apply_owner_only_file(temporary)
                handle.write(canonical_json(record))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
            sync_directory(self.path.parent)
        finally:
            temporary.unlink(missing_ok=True)

    def accept(self, raw: bytes) -> tuple[VerifiedRegistry, str]:
        """Accept one authenticated generation, returning current content and outcome.

        Parameters
        ----------
        raw : bytes
            Candidate signed registry data.

        Returns
        -------
        tuple[VerifiedRegistry, str]
            Governing registry and accepted, unchanged, or stale status.

        Raises
        ------
        RegistryForkError
            A verified equal generation carries another content digest.
        ValueError
            Data, trust, state or lock admission fails.
        OSError
            State cannot be durably read or published.
        """
        if len(raw) > REGISTRY_LIMIT:
            raise ValueError("registry exceeds its size limit")
        incoming = validate_document(json.loads(canonicalize_json(raw)))
        incoming_generation = incoming["generation"]
        assert isinstance(incoming_generation, int)
        with locked(self.path.with_name(self.path.name + ".lock"), blocking=False) as held:
            if not held:
                raise ValueError("registry state is busy")
            previous = self._read()
            trust: object = json.loads(self.seed) if previous is None else previous[1]
            if previous is not None and incoming_generation < previous[0].generation:
                return previous[0], "stale"
            registry = verify_registry(raw, trust)
            if previous is not None and registry.generation == previous[0].generation:
                if registry.digest != previous[0].digest:
                    raise RegistryForkError("registry generation fork")
                return previous[0], "unchanged"
            announced = registry.document().get("next_trust_bundle", trust)
            if registry.key_id not in registry_trust(announced):
                raise ValueError("registry announcement revokes its own signer")
            self._write(registry, announced)
            return registry, "accepted"


def registry_diff(before: VerifiedRegistry, after: VerifiedRegistry) -> dict[str, object]:
    """Return verified entry differences without modifying state.

    Parameters
    ----------
    before : VerifiedRegistry
        Authenticated earlier registry.
    after : VerifiedRegistry
        Authenticated later registry.

    Returns
    -------
    dict[str, object]
        Sorted names and complete before/after data for changed entries.
    """
    old_entries = before.document()["entries"]
    new_entries = after.document()["entries"]
    assert isinstance(old_entries, list) and isinstance(new_entries, list)
    old = {entry["name"]: entry for entry in old_entries}
    new = {entry["name"]: entry for entry in new_entries}
    return {
        "added": sorted(new.keys() - old.keys()),
        "removed": sorted(old.keys() - new.keys()),
        "changed": [
            {"name": name, "before": old[name], "after": new[name]}
            for name in sorted(old.keys() & new.keys())
            if old[name] != new[name]
        ],
    }
