# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — pure advisory model recommendations
"""Rank exact owner-approved model and account choices without performing I/O."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Context, Decimal, localcontext

from synapse_channel.core.allowance_ledger import RoutingAllowance
from synapse_channel.participants.model_catalogue import (
    MAX_PRICE_AGE_DAYS,
    CatalogueRow,
    ModelCatalogue,
)
from synapse_channel.participants.routing_pace import AccountPace, PaceBand, account_pace
from synapse_channel.participants.routing_policy import (
    KNOWN_VENDORS,
    AccountKind,
    Effort,
    QualityBar,
    RoutingError,
    TaskClass,
)

RECOMMENDATION_SCHEMA = "synapse.model-recommendation.v1"
_PRICE_LIFETIME = timedelta(days=MAX_PRICE_AGE_DAYS)
_ZERO = Decimal(0)


@dataclass(frozen=True)
class RoutingAccount:
    """Owner-classified account and the effective R-3a allowance evidence."""

    kind: AccountKind
    allowance: RoutingAllowance


@dataclass(frozen=True)
class ModelChoice:
    """One eligible model and its selected account, effort and pacing band."""

    provider: str
    model: str
    account_id: str
    effort: Effort
    band: PaceBand
    pace: Decimal | None
    currency: str
    cost: Decimal

    def chosen_payload(self) -> dict[str, object]:
        """Expose only the selected model, effort and opaque account ID."""
        return {
            "provider": self.provider,
            "model": self.model,
            "effort": self.effort.value,
            "account_id": self.account_id,
            "band": self.band.value,
        }

    def ranked_payload(self, incomparable: bool) -> dict[str, object]:
        """Render ranking evidence without disclosing private ledger data."""
        return {
            "provider": self.provider,
            "model": self.model,
            "account_id": self.account_id,
            "headroom": "unknown" if self.pace is None else "known",
            "pace": None if self.pace is None else format(self.pace, ".3f"),
            "cost_incomparable": incomparable,
        }


@dataclass(frozen=True)
class Rejection:
    """All rejection reasons for a model, in policy precedence."""

    provider: str
    model: str
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class Recommendation:
    """A ranked advisory decision or the name of a deterministic runner."""

    class_id: str
    chosen: ModelChoice | None
    runner: str | None
    ranked: tuple[ModelChoice, ...]
    rejected: tuple[Rejection, ...]
    catalogue_as_of: date | None
    ledger_as_of: datetime | None

    def to_payload(self) -> dict[str, object]:
        """Render the identical public schema for a recommendation or refusal."""
        incomparable = len({choice.currency for choice in self.ranked}) > 1
        return {
            "schema": RECOMMENDATION_SCHEMA,
            "class": self.class_id,
            "chosen": None if self.chosen is None else self.chosen.chosen_payload(),
            "runner": self.runner,
            "ranked": [choice.ranked_payload(incomparable) for choice in self.ranked],
            "rejected": [
                {"provider": entry.provider, "model": entry.model, "reasons": list(entry.reasons)}
                for entry in self.rejected
            ],
            "catalogue_as_of": None
            if self.catalogue_as_of is None
            else self.catalogue_as_of.isoformat(),
            "ledger_as_of": None if self.ledger_as_of is None else self.ledger_as_of.isoformat(),
        }


@dataclass(frozen=True)
class NoCandidate(Recommendation):
    """An advisory decision whose models were all rejected."""


def validate_request(cls: TaskClass, author_vendor: str | None, risk: str | None) -> None:
    """Require the author for cross-vendor review before considering any candidates."""
    if cls.vendor_rule == "not_author_vendor" and author_vendor is None:
        raise RoutingError("the cross-vendor class requires --author-vendor")
    if author_vendor is not None and author_vendor not in KNOWN_VENDORS:
        raise RoutingError("the author vendor is unknown")
    if risk is not None and risk not in {"low", "medium", "high"}:
        raise RoutingError("risk must be low, medium or high")


def _vendor_fits(rule: str, provider: str, author_vendor: str | None) -> bool:
    if rule == "not_author_vendor":
        return provider != author_vendor
    return rule == "any" or rule == f"pinned:{provider}"


def _policy_accounts(
    cls: TaskClass, accounts: Mapping[str, RoutingAccount]
) -> dict[str, list[tuple[str, RoutingAllowance]]]:
    result: dict[str, list[tuple[str, RoutingAllowance]]] = {}
    for ident, entry in accounts.items():
        eligible = (
            entry.kind == AccountKind.HOSTED_API and ident in cls.hosted_api_accounts
            if cls.hosted_api_accounts
            else entry.kind == AccountKind.SUBSCRIPTION
        )
        if eligible and entry.allowance.usable:
            result.setdefault(entry.allowance.vendor, []).append((ident, entry.allowance))
    return result


def _account_order(choice: tuple[str, AccountPace]) -> tuple[bool, Decimal, bytes]:
    ident, pacing = choice
    return pacing.pace is None, -(pacing.pace or _ZERO), ident.encode("utf-8")


def _best_account(
    accounts: list[tuple[str, RoutingAllowance]], row: CatalogueRow, cls: TaskClass, now: datetime
) -> tuple[str, AccountPace] | None:
    paced = (
        (ident, account_pace(allowance, row.model, cls.min_headroom_percent, now=now))
        for ident, allowance in accounts
    )
    return min(
        (item for item in paced if not item[1].below_minimum), key=_account_order, default=None
    )


def _row_reasons(
    row: CatalogueRow,
    cls: TaskClass,
    author_vendor: str | None,
    bars: Mapping[tuple[str, str], QualityBar],
    now: datetime,
) -> list[str]:
    reasons = []
    if not _vendor_fits(cls.vendor_rule, row.provider, author_vendor):
        reasons.append("vendor_rule")
    bar = bars.get((row.provider, row.model))
    if bar is None:
        reasons.append("no_bar")
    elif not bar.meets(cls.quality_bar):
        reasons.append("bar")
    verified = datetime.combine(row.verified_at, time.min, UTC)
    if not timedelta(0) <= now - verified < _PRICE_LIFETIME:
        reasons.append("stale_catalogue")
    return reasons


def _model_choice(
    row: CatalogueRow, cls: TaskClass, account: tuple[str, AccountPace], risk: str | None
) -> ModelChoice:
    ident, pacing = account
    effort = (
        cls.review_effort_by_risk.get(risk, cls.default_effort)
        if risk is not None
        else cls.default_effort
    )
    shift = {PaceBand.TIGHT: -1, PaceBand.SURPLUS: 1}.get(pacing.band, 0)
    if risk is not None:
        shift = max(shift, 0)  # a stated risk sets the least effort, whatever is left
    with localcontext(Context(prec=36)):
        cost = (
            Decimal(str(row.price.input_per_1k)) * cls.expected_input_tokens
            + Decimal(str(row.price.output_per_1k)) * cls.expected_output_tokens
        ) / 1000
    return ModelChoice(
        row.provider,
        row.model,
        ident,
        effort.shifted(shift),
        pacing.band,
        pacing.pace,
        row.currency,
        cost,
    )


def _model_order(choice: ModelChoice) -> tuple[bool, bytes, Decimal, bytes, bytes]:
    return (
        choice.pace is None,
        choice.currency.encode("utf-8"),
        choice.cost,
        choice.provider.encode("utf-8"),
        choice.model.encode("utf-8"),
    )


def matching_bucket_times(account: RoutingAccount, model: str) -> tuple[datetime, ...]:
    """Return observations for every bucket that constrains this model."""
    return tuple(
        bucket.observed_at
        for bucket in account.allowance.buckets
        if not bucket.models or model in bucket.models
    )


def recommend(
    cls: TaskClass,
    author_vendor: str | None,
    accounts: Mapping[str, RoutingAccount],
    catalogue: ModelCatalogue | None,
    bars: Mapping[tuple[str, str], QualityBar],
    now: datetime,
    *,
    risk: str | None = None,
) -> Recommendation | NoCandidate:
    """Choose a deterministic runner or rank models for a task that has yet to start."""
    validate_request(cls, author_vendor, risk)
    if cls.runner is not None:
        return Recommendation(cls.id, None, cls.runner, (), (), None, None)
    if catalogue is None:
        raise RoutingError("a model class needs a catalogue")
    available = _policy_accounts(cls, accounts)
    ranked = []
    rejected = []
    for row in sorted(
        catalogue.rows, key=lambda item: (item.provider.encode(), item.model.encode())
    ):
        reasons = _row_reasons(row, cls, author_vendor, bars, now)
        vendor_accounts = available.get(row.provider, [])
        account = _best_account(vendor_accounts, row, cls, now)
        if not vendor_accounts:
            reasons.append("allowance_unusable")
        elif account is None:
            reasons.append("allowance_low")
        if account is None or reasons:
            rejected.append(Rejection(row.provider, row.model, tuple(reasons)))
        else:
            ranked.append(_model_choice(row, cls, account, risk))
    ordered = tuple(sorted(ranked, key=_model_order))
    as_of = min((row.verified_at for row in catalogue.rows), default=None)
    if not ordered:
        return NoCandidate(cls.id, None, None, (), tuple(rejected), as_of, None)
    chosen = ordered[0]
    ledger_as_of = min(
        matching_bucket_times(accounts[chosen.account_id], chosen.model), default=None
    )
    return Recommendation(cls.id, chosen, None, ordered, tuple(rejected), as_of, ledger_as_of)
