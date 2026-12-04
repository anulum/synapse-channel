# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — capability adapters for saved model-list responses
"""Merge capability declarations without treating model discovery as pricing evidence."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from synapse_channel.participants.model_catalogue import (
    CatalogueError,
    ModelCatalogue,
    identifier,
    object_fields,
)

_CapabilitiesReader = Callable[[dict[str, object]], tuple[str, frozenset[str]]]
_MODALITY_TAGS = {"text": "text", "image": "vision", "audio": "audio"}
_ANTHROPIC_TAGS = {"image_input": "vision", "pdf_input": "pdf", "thinking": "reasoning"}


def merge_model_list(catalogue: ModelCatalogue, adapter: str, payload: object) -> ModelCatalogue:
    """Attach observed tags to matching quotes by exact provider and model."""
    provider, reader = _adapter(adapter)
    obj = object_fields(payload, "model list")
    if adapter == "codex" and "result" in obj:
        obj = object_fields(obj["result"], "model/list result")
    data = obj.get("data")
    if not isinstance(data, list):
        raise CatalogueError("model list must have a data array")
    observed: dict[str, frozenset[str]] = {}
    for record in data:
        model, tags = reader(object_fields(record, "listed model"))
        if model in observed:
            raise CatalogueError("duplicate model in the capability list")
        observed[model] = tags
    return ModelCatalogue(
        tuple(
            replace(row, tags=row.tags | observed[row.model])
            if row.provider == provider and row.model in observed
            else row
            for row in catalogue.rows
        )
    )


def _adapter(name: str) -> tuple[str, _CapabilitiesReader]:
    """Select one supported vendor response format."""
    if name == "codex":
        return "openai", _codex_capabilities
    if name == "anthropic":
        return "anthropic", _anthropic_capabilities
    raise CatalogueError(f"unknown model list adapter: {name!r}")


def _codex_capabilities(row: dict[str, object]) -> tuple[str, frozenset[str]]:
    """Read modalities and reasoning support from the built-in provider list."""
    model = identifier(row.get("model"), "listed model")
    modalities = row.get("inputModalities", [])
    if not isinstance(modalities, list):
        raise CatalogueError("inputModalities must be an array")
    tags = {
        _MODALITY_TAGS[name]
        for value in modalities
        if (name := identifier(value, "input modality")) in _MODALITY_TAGS
    }
    efforts = row.get("supportedReasoningEfforts", [])
    if not isinstance(efforts, list):
        raise CatalogueError("supportedReasoningEfforts must be an array")
    supported = {
        identifier(
            object_fields(effort, "reasoning effort").get("reasoningEffort"), "reasoning effort"
        )
        for effort in efforts
    }
    if supported - {"none"}:
        tags.add("reasoning")
    return model, frozenset(tags)


def _anthropic_capabilities(row: dict[str, object]) -> tuple[str, frozenset[str]]:
    """Read supported input and thinking capabilities from a Claude model row."""
    model = identifier(row.get("id"), "listed model")
    if row.get("type") != "model":
        raise CatalogueError("Claude model rows must have type model")
    tags = {"text"}
    data = row.get("capabilities")
    if data is not None:
        capabilities = object_fields(data, "model capabilities")
        for field, tag in _ANTHROPIC_TAGS.items():
            if field in capabilities:
                capability = object_fields(capabilities[field], field)
                if capability.get("supported") is True:
                    tags.add(tag)
    return model, frozenset(tags)
