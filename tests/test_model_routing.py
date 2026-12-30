# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — offline model recommendation tests
"""Exercise exact pacing, policy precedence and deterministic advisory rankings."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import cast

import pytest

from synapse_channel.core.accounting import ModelPrice
from synapse_channel.core.allowance_history import AllowanceHeadroom
from synapse_channel.core.allowance_ledger import RoutingAllowance
from synapse_channel.core.allowance_snapshot import ReportedAllowanceWindow
from synapse_channel.participants.model_catalogue import CatalogueRow, ModelCatalogue
from synapse_channel.participants.routing_pace import PaceBand, account_pace
from synapse_channel.participants.routing_policy import (
    AccountKind,
    Effort,
    QualityBar,
    RoutingError,
    TaskClass,
    read_model_bars,
    read_task_classes,
    validate_classes,
)
from synapse_channel.participants.routing_recommend import NoCandidate, RoutingAccount, recommend

_NOW = datetime(2026, 1, 2, tzinfo=UTC)
_DATE = _NOW.date()
_CLASS = TaskClass(
    "review", "Review", QualityBar.STANDARD, Decimal(10), Effort.HIGH, "any", 1000, 500
)


def bucket(
    remaining: str,
    *,
    window: int | None = 300,
    minutes: int | None = 120,
    microseconds: int = 0,
    models: tuple[str, ...] = (),
    name: str = "hourly",
) -> AllowanceHeadroom:
    """Provide the shipped R-3a projection type with an exact headroom cap."""
    value = Decimal(remaining)
    expiry = (
        None if minutes is None else _NOW + timedelta(minutes=minutes, microseconds=microseconds)
    )
    observation = ReportedAllowanceWindow(name, Decimal(50), None, window, expiry, None, None)
    return AllowanceHeadroom("LAB/observer", _NOW, observation, value, models)


def account(
    *buckets: AllowanceHeadroom,
    vendor: str = "openai",
    usable: bool = True,
    kind: AccountKind = AccountKind.SUBSCRIPTION,
) -> RoutingAccount:
    """Construct an explicitly classified account around its owner ledger evidence."""
    return RoutingAccount(kind, RoutingAllowance(vendor, usable, buckets))


def quote(
    name: str,
    *,
    provider: str = "openai",
    input_price: float = 1,
    output_price: float = 1,
    currency: str = "USD",
    verified_at: date = _DATE,
) -> CatalogueRow:
    """Construct a source-dated quote without a live catalogue call."""
    return CatalogueRow(
        provider,
        name,
        ModelPrice(input_price, output_price),
        currency,
        "https://example.org/prices",
        verified_at,
    )


def bars_for(*models: CatalogueRow) -> dict[tuple[str, str], QualityBar]:
    """Provide a reviewed bar independently of the quote's provider tags."""
    return {(row.provider, row.model): QualityBar.REVIEWED_STRONG for row in models}


@pytest.mark.parametrize(
    ("remaining", "window", "minutes", "models", "pace", "band"),
    [
        ("90", 0, 10, (), None, PaceBand.UNKNOWN),
        ("90", None, 10, (), None, PaceBand.UNKNOWN),
        ("90", 300, -1, (), None, PaceBand.UNKNOWN),
        ("90", 300, 0, (), None, PaceBand.UNKNOWN),
        ("90", 300, None, (), None, PaceBand.UNKNOWN),
        ("90", 300, 10, ("other",), None, PaceBand.UNKNOWN),
        ("101", 300, 10, (), None, PaceBand.UNKNOWN),
        ("NaN", 300, 10, (), None, PaceBand.UNKNOWN),
        ("0", 300, 150, (), "0", PaceBand.TIGHT),
        ("50", 300, 150, (), "1", PaceBand.NORMAL),
        ("75", 300, 150, (), "1.5", PaceBand.NORMAL),
        ("100", 300, 150, (), "2", PaceBand.SURPLUS),
        ("100", 300, 1, (), "100", PaceBand.SURPLUS),
        ("75", 10080, 2880, (), "2.625", PaceBand.NORMAL),
        ("100", 300, 600, (), "1", PaceBand.NORMAL),
    ],
)
def test_pacing_boundaries(
    remaining: str,
    window: int | None,
    minutes: int | None,
    models: tuple[str, ...],
    pace: str | None,
    band: PaceBand,
) -> None:
    """Treat absent, expired, tight and surplus quota as distinct cases."""
    view = account(bucket(remaining, window=window, minutes=minutes, models=models)).allowance
    result = account_pace(view, "model", Decimal(0), now=_NOW)
    assert result.band == band
    assert result.pace == (Decimal(pace) if pace is not None else None)


@pytest.mark.parametrize("micros", [1_000_001, 1_000_002, 1_000_019, 1_000_099])
def test_fractional_seconds_preserve_decimal_ratios(micros: int) -> None:
    """Pace responds to exact subsecond observations without a float conversion."""
    view = account(bucket("50", window=1, minutes=0, microseconds=micros)).allowance
    result = account_pace(view, "model", Decimal(0), now=_NOW)
    assert result.pace is not None
    precision = Decimal("0.00000000000000001")
    assert result.pace.quantize(precision) == (Decimal(30_000_000) / micros).quantize(precision)


def test_tightest_applicable_bucket_binds_even_with_an_unknown_bucket() -> None:
    """A five-hour cap beats weekly surplus and a known low still rejects."""
    tight = bucket("8", minutes=60, name="five_hours")
    weekly = bucket("80", window=10080, minutes=120, name="weekly")
    pending = bucket("90", window=None, name="pending")
    view = account(tight, weekly).allowance
    result = account_pace(view, "model", Decimal(10), now=_NOW)
    assert result.band == PaceBand.TIGHT and result.pace == Decimal("0.4")
    mixed = account(tight, weekly, pending).allowance
    result = account_pace(mixed, "model", Decimal(10), now=_NOW)
    assert result.band == PaceBand.UNKNOWN and result.pace is None and result.below_minimum


def test_model_rejections_are_complete_and_ordered() -> None:
    """Keep every rejection reason in policy order, including 30-day quote expiry."""
    old = _NOW.date() - timedelta(days=30)
    rows = ModelCatalogue((quote("missing", verified_at=old), quote("low", verified_at=old)))
    cls = replace(_CLASS, vendor_rule="not_author_vendor", quality_bar=QualityBar.FRONTIER)
    result = recommend(
        cls,
        "openai",
        {"unused": account(usable=False)},
        rows,
        {("openai", "low"): QualityBar.ECONOMY},
        _NOW,
    )
    assert isinstance(result, NoCandidate)
    assert [(row.model, row.reasons) for row in result.rejected] == [
        ("low", ("vendor_rule", "bar", "stale_catalogue", "allowance_unusable")),
        ("missing", ("vendor_rule", "no_bar", "stale_catalogue", "allowance_unusable")),
    ]


def test_account_and_model_orders_are_stable_and_quota_caps_apply() -> None:
    """Use exact account tie-breakers, compatible currency costs and per-model caps."""
    rows = (
        quote("expensive", input_price=8),
        quote("low"),
        quote("unknown"),
        quote("dollar-cheap"),
        quote("euro", input_price=300, currency="EUR"),
        quote("dollar-tie"),
    )
    good = account(
        bucket("70", models=("euro", "dollar-cheap", "dollar-tie", "expensive")),
        bucket("3", models=("low",)),
    )
    lower = account(bucket("50", models=("euro", "dollar-cheap", "dollar-tie", "expensive")))
    decision = recommend(
        _CLASS,
        None,
        {"b-good": good, "c-lower": lower, "a-good": good},
        ModelCatalogue(rows),
        bars_for(*rows),
        _NOW,
    )
    assert decision.chosen is not None and decision.chosen.model == "euro"
    assert decision.chosen.account_id == "a-good"
    assert [row.model for row in decision.ranked] == [
        "euro",
        "dollar-cheap",
        "dollar-tie",
        "expensive",
        "low",
        "unknown",
    ]
    assert decision.ranked[-1].pace is None
    ranked = cast(list[dict[str, object]], decision.to_payload()["ranked"])
    assert all(row["cost_incomparable"] is True for row in ranked)
    refused = recommend(
        _CLASS, None, {"a-good": good}, ModelCatalogue((rows[1],)), bars_for(rows[1]), _NOW
    )
    assert refused.rejected[0].reasons == ("allowance_low",)


def test_unregistered_api_is_never_a_fallback() -> None:
    """Select only the accounts explicitly authorised for the class's access mode."""
    row = quote("a")
    accounts = {
        "primary": account(bucket("1")),
        "api": account(bucket("80"), kind=AccountKind.HOSTED_API),
    }
    result = recommend(_CLASS, None, accounts, ModelCatalogue((row,)), bars_for(row), _NOW)
    assert isinstance(result, NoCandidate)
    assert result.rejected[0].reasons == ("allowance_low",)
    enabled = replace(_CLASS, hosted_api_accounts=frozenset({"api"}))
    result = recommend(enabled, None, accounts, ModelCatalogue((row,)), bars_for(row), _NOW)
    assert result.chosen is not None and result.chosen.account_id == "api"


def test_weighted_cost_uses_input_and_output_estimates() -> None:
    """A class's token split changes the ranking without changing cost units."""
    first = quote("input-heavy", input_price=9, output_price=1)
    second = quote("output-heavy", input_price=1, output_price=9)
    policy = replace(_CLASS, expected_input_tokens=200, expected_output_tokens=1800)
    decision = recommend(
        policy,
        None,
        {"local": account(bucket("55"))},
        ModelCatalogue((first, second)),
        bars_for(first, second),
        _NOW,
    )
    assert decision.chosen is not None and decision.chosen.model == "input-heavy"
    assert [row.cost for row in decision.ranked] == [Decimal("3.6"), Decimal("16.4")]


@pytest.mark.parametrize(
    ("remaining", "default", "risk", "expected"),
    [
        ("20", Effort.HIGH, None, Effort.MEDIUM),
        ("20", Effort.LOW, None, Effort.LOW),
        ("90", Effort.HIGH, None, Effort.XHIGH),
        ("90", Effort.MAX, None, Effort.MAX),
        ("90", Effort.LOW, "high", Effort.MAX),
        ("20", Effort.LOW, "high", Effort.XHIGH),
        ("55", Effort.LOW, "high", Effort.XHIGH),
        ("20", Effort.LOW, "medium", Effort.MEDIUM),
        ("20", Effort.MAX, "medium", Effort.MEDIUM),
        ("20", Effort.HIGH, "low", Effort.HIGH),
        ("90", Effort.HIGH, "low", Effort.XHIGH),
    ],
)
def test_effort_moves_one_step_with_pacing(
    remaining: str, default: Effort, risk: str | None, expected: Effort
) -> None:
    """A low allowance lowers the default effort only; with a stated risk nothing goes down."""
    row = quote("a")
    by_risk = {"high": Effort.XHIGH, "medium": Effort.MEDIUM}
    cls = replace(_CLASS, default_effort=default, review_effort_by_risk=by_risk)
    result = recommend(
        cls,
        None,
        {"seat-account": account(bucket(remaining))},
        ModelCatalogue((row,)),
        bars_for(row),
        _NOW,
        risk=risk,
    )
    assert result.chosen is not None and result.chosen.effort == expected


def test_class_validation_catches_duplicate_and_missing_seat_references() -> None:
    """The explicit seat reference registry controls offline class removal."""
    with pytest.raises(RoutingError, match="duplicate"):
        validate_classes((_CLASS, _CLASS), frozenset())
    with pytest.raises(RoutingError, match="unregistered"):
        validate_classes((_CLASS,), frozenset({"missing"}))
    assert validate_classes((_CLASS,), frozenset({"review"})) == {"review": _CLASS}


def test_invalid_model_bar_is_refused() -> None:
    """Vendor tags and unknown bar names cannot assign quality."""
    with pytest.raises(ValueError):
        read_model_bars(
            {
                "schema": "synapse.model-bars.v1",
                "rows": [{"provider": "openai", "model": "a", "bar": "unreviewed"}],
            }
        )


def class_payload(**changes: object) -> dict[str, object]:
    """Provide one valid owner-local row for policy and CLI fixtures."""
    return {
        "id": "review",
        "title": "Review",
        "quality_bar": "standard",
        "min_headroom_percent": 10,
        "default_effort": "high",
        "review_effort_by_risk": {"high": "xhigh"},
        "vendor_rule": "any",
        "expected_input_tokens": 1000,
        "expected_output_tokens": 500,
        **changes,
    }


@pytest.mark.parametrize(
    "updates",
    [
        {"vendor_rule": "pinned:unregistered"},
        {"vendor_rule": None},
        {"runner": "missing"},
        {"expected_input_tokens": True},
        {"min_headroom_percent": "10"},
        {"min_headroom_percent": Decimal("101")},
        {"title": ""},
        {"id": "has whitespace"},
        {"review_effort_by_risk": {"urgent": "high"}},
        {"review_effort_by_risk": []},
        {"hosted_api_accounts": ["missing"]},
        {"hosted_api_accounts": ["one", "one"]},
        {"hosted_api_accounts": "one"},
        {"vendor_tag": "strong"},
    ],
)
def test_policy_refuses_invalid_class_fields(updates: dict[str, object]) -> None:
    """Refuse unregistered references and malformed owner class fields."""
    with pytest.raises(ValueError):
        read_task_classes(
            {
                "schema": "synapse.task-classes.v1",
                "classes": [class_payload(**updates)],
                "seat_refs": ["review"],
                "runners": [],
                "accounts": {},
            }
        )


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {
            "schema": "synapse.task-classes.v1",
            "classes": {},
            "seat_refs": [],
            "runners": [],
            "accounts": {},
        },
    ],
)
def test_task_classes_require_a_versioned_document(payload: object) -> None:
    """Require a class document with explicit references and account kinds."""
    with pytest.raises(RoutingError):
        read_task_classes(payload)


@pytest.mark.parametrize(
    "rows",
    [
        {},
        [{"provider": "openai", "model": "a", "tag": "strong"}],
        [
            {"provider": "openai", "model": "a", "bar": "strong"},
            {"provider": "openai", "model": "a", "bar": "frontier"},
        ],
    ],
)
def test_model_bars_refuse_malformed_or_ambiguous_rows(rows: object) -> None:
    """Keep owner review data unambiguous for every provider and model pair."""
    with pytest.raises(RoutingError):
        read_model_bars({"schema": "synapse.model-bars.v1", "rows": rows})


def test_model_bars_refuse_unsupported_documents() -> None:
    """A table without the reviewed model-bar schema cannot supply eligible bars."""
    with pytest.raises(RoutingError, match="version-one"):
        read_model_bars({"schema": "unknown", "rows": []})


def test_empty_catalogue_has_no_verification_date() -> None:
    """Keep a missing quote set distinct from a catalogue with rejected quotes."""
    result = recommend(_CLASS, None, {}, ModelCatalogue(()), {}, _NOW)
    assert isinstance(result, NoCandidate) and result.to_payload()["catalogue_as_of"] is None
    with pytest.raises(RoutingError, match="needs a catalogue"):
        recommend(_CLASS, None, {}, None, {}, _NOW)


@pytest.mark.parametrize(("author", "risk"), [("unregistered", None), (None, "urgent")])
def test_public_recommend_refuses_unknown_author_and_risk(
    author: str | None, risk: str | None
) -> None:
    """Apply request validation to package callers as well as the CLI parser."""
    with pytest.raises(RoutingError, match="author vendor|risk"):
        recommend(_CLASS, author, {}, ModelCatalogue(()), {}, _NOW, risk=risk)


def test_pinned_vendor_class_rejects_an_equally_eligible_other_vendor() -> None:
    """Read a valid pinned rule and retain it through account and model selection."""
    policy = read_task_classes(
        {
            "schema": "synapse.task-classes.v1",
            "classes": [class_payload(vendor_rule="pinned:anthropic")],
            "seat_refs": ["review"],
            "runners": [],
            "accounts": {"anthropic-account": "subscription", "openai-account": "subscription"},
        }
    )
    rows = (quote("pinned", provider="anthropic", input_price=9), quote("cheaper"))
    accounts = {
        "anthropic-account": account(bucket("50"), vendor="anthropic"),
        "openai-account": account(bucket("50")),
    }
    result = recommend(
        policy.classes["review"], None, accounts, ModelCatalogue(rows), bars_for(*rows), _NOW
    )
    assert result.chosen is not None and result.chosen.provider == "anthropic"
    assert [(row.provider, row.reasons) for row in result.rejected] == [
        ("openai", ("vendor_rule",)),
    ]
