# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — provenance and freshness of model catalogue routing
"""Exercise the public parser, capability adapters and participant router together."""

from __future__ import annotations

from dataclasses import replace

import pytest

from synapse_channel.participants.channel_select import ProviderCapabilities
from synapse_channel.participants.model_catalogue import (
    MODEL_CATALOGUE_SCHEMA,
    CatalogueError,
    read_model_catalogue,
)
from synapse_channel.participants.model_catalogue_adapters import merge_model_list
from synapse_channel.participants.provider_route import (
    ModelCandidate,
    TaskProfile,
    route_candidates,
)
from synapse_channel.participants.provider_route_policy import EvidenceStatus


def _row(**changes: object) -> dict[str, object]:
    """Return one valid source row with the requested variations."""
    return {
        "provider": "anthropic",
        "model": "claude-sonnet-5-5",
        "currency": "USD",
        "input_per_1k": 0.002,
        "output_per_1k": 0.01,
        "source_url": "https://platform.claude.com/docs/en/about-claude/pricing",
        "verified_at": "2026-12-04",
        "tags": ["text"],
        **changes,
    }


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"provider": "Anthropic"}, "lowercase"),
        ({"model": "has spaces"}, "identifier"),
        ({"currency": "usd"}, "uppercase"),
        ({"source_url": "http://example.org/price"}, "HTTPS"),
        ({"source_url": "https://user@example.org/price"}, "user information"),
        ({"source_url": "https://[invalid"}, "absolute HTTPS"),
        ({"verified_at": "2026-02-30"}, "YYYY-MM-DD"),
        ({"verified_at": "20261204"}, "YYYY-MM-DD"),
        ({"input_per_1k": True}, "nonnegative numbers"),
        ({"output_per_1k": -1}, "nonnegative numbers"),
        ({"input_per_1k": float("nan")}, "nonnegative numbers"),
        ({"input_per_1k": 10**400}, "out of range"),
        ({"tags": "vision"}, "must be an array"),
        ({"tags": [""]}, "nonempty identifier"),
        ({"unrecognised": None}, "fields do not match"),
    ],
)
def test_model_catalogue_refuses_invalid_quote_fields(
    changes: dict[str, object], error: str
) -> None:
    """Reject malformed, unsourced or ambiguous quote fields at the reader boundary."""
    with pytest.raises(CatalogueError, match=error):
        read_model_catalogue({"schema": MODEL_CATALOGUE_SCHEMA, "rows": [_row(**changes)]})


def test_model_catalogue_refuses_duplicate_pairs_and_bad_document_shape() -> None:
    """Prevent ambiguous prices and unknown root formats entering the router."""
    with pytest.raises(CatalogueError, match="duplicate provider"):
        read_model_catalogue({"schema": MODEL_CATALOGUE_SCHEMA, "rows": [_row(), _row()]})
    with pytest.raises(CatalogueError, match="expected"):
        read_model_catalogue({"schema": "unknown", "rows": []})
    with pytest.raises(CatalogueError, match="must be an array"):
        read_model_catalogue({"schema": MODEL_CATALOGUE_SCHEMA, "rows": {}})
    with pytest.raises(CatalogueError, match="must be an object"):
        read_model_catalogue(None)


def test_sourced_quote_is_selected_only_for_its_exact_current_pair() -> None:
    """Use sourced price and capabilities without relaxing spend or freshness gates."""
    source = read_model_catalogue({"schema": MODEL_CATALOGUE_SCHEMA, "rows": [_row()]})
    catalogue = merge_model_list(
        source,
        "anthropic",
        {
            "data": [
                {
                    "type": "model",
                    "id": "claude-sonnet-5-5",
                    "capabilities": {
                        "image_input": {"supported": True},
                        "pdf_input": {"supported": False},
                    },
                }
            ]
        },
    )
    row = catalogue.rows[0]
    assert row.tags == frozenset({"text", "vision"})
    candidate = ModelCandidate(
        "configured-seat", row.model, ProviderCapabilities(mcp_reachable=True), provider="anthropic"
    )
    task = TaskProfile(
        required_tags=frozenset({"vision"}),
        estimated_input_tokens=1000,
        estimated_output_tokens=1000,
        max_estimated_cost=0.02,
        metered_ref="owner-grant",
    )
    choice = route_candidates(task, [candidate], now=row.observed_at, catalogue=catalogue).choice
    assert choice is not None
    assert choice.estimated_cost == pytest.approx(0.012)
    assert choice.price_status is EvidenceStatus.CURRENT
    assert choice.candidate.price_source == row.source_url
    outcome = route_candidates(
        task, [replace(candidate, provider="other")], now=row.observed_at, catalogue=catalogue
    )
    assert outcome.choice is None and outcome.rejected[0].code == "missing_capability"


def test_sourced_quote_does_not_select_expired_future_or_unmetered_hosted_model() -> None:
    """Report each refusal through the same route used by participant sessions."""
    catalogue = read_model_catalogue({"schema": MODEL_CATALOGUE_SCHEMA, "rows": [_row()]})
    row = catalogue.rows[0]
    candidate = ModelCandidate("anthropic", row.model, ProviderCapabilities(mcp_reachable=True))
    task = TaskProfile(metered_ref="owner-grant")
    for request, now, code in (
        (task, row.valid_until, "stale_catalogue_price"),
        (task, row.observed_at - 1, "invalid_price"),
        (TaskProfile(), row.observed_at, "metered_without_reference"),
    ):
        decision = route_candidates(request, [candidate], now=now, catalogue=catalogue)
        assert decision.choice is None
        assert decision.rejected[0].code == code


@pytest.mark.parametrize(
    ("adapter", "payload", "error"),
    [
        ("other", {"data": []}, "unknown model list adapter"),
        ("codex", {"result": {}}, "data array"),
        ("codex", {"data": [{"model": "gpt-5.2", "inputModalities": "text"}]}, "inputModalities"),
        (
            "codex",
            {"data": [{"model": "gpt-5.2", "supportedReasoningEfforts": {}}]},
            "supportedReasoningEfforts",
        ),
        ("codex", {"data": [{"model": "gpt-5.2"}, {"model": "gpt-5.2"}]}, "duplicate model"),
        ("anthropic", {"data": [{"id": "claude-sonnet-5-5"}]}, "must have type model"),
    ],
)
def test_model_catalogue_rejects_invalid_capability_evidence(
    adapter: str, payload: object, error: str
) -> None:
    """Reject malformed declarations before an import can replace known evidence."""
    catalogue = read_model_catalogue({"schema": MODEL_CATALOGUE_SCHEMA, "rows": [_row()]})
    with pytest.raises(CatalogueError, match=error):
        merge_model_list(catalogue, adapter, payload)


def test_model_list_without_optional_capabilities_does_not_change_a_quote() -> None:
    """Preserve existing tags and source dates with an older Claude response."""
    catalogue = read_model_catalogue({"schema": MODEL_CATALOGUE_SCHEMA, "rows": [_row()]})
    listing = {"data": [{"id": "claude-sonnet-5-5", "type": "model", "capabilities": None}]}
    assert merge_model_list(catalogue, "anthropic", listing).rows == catalogue.rows
