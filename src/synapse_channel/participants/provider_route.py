# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — choose which provider and model should answer a task
"""Route a task from explicit capability, price, quota, and data-policy evidence.

A candidate the roster declares local ranks before every hosted one. Within each
of those two tiers, current observations win over unknown or stale observations,
and known utilisation, comparable estimated cost, and channel robustness rank
candidates. A hosted priced candidate is used only when the task names the
explicit choice of metered use (``TaskProfile.metered_ref``); it is never an
automatic fallback. Unpriced use never appears as a zero-cost estimate. Advisory
routing can admit unknown observations under an explicit operator policy; a
bounded-cost task requires a current comparable quote independently of policy.
"""

from __future__ import annotations

import math
import shutil
import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Literal

from synapse_channel.core.accounting import ModelPrice
from synapse_channel.core.allowance_ledger import RoutingAllowance
from synapse_channel.participants.channel_select import (
    PathResolver,
    ProviderCapabilities,
    select_channel,
)
from synapse_channel.participants.model_catalogue import CatalogueRow, ModelCatalogue
from synapse_channel.participants.participant import ParticipantChannel
from synapse_channel.participants.provider_route_policy import (
    EvidenceStatus,
    PriceKind,
    RoutingPolicy,
    price_status,
    quota_status,
    valid_routing_number,
)

_CHANNEL_RANK = {channel: rank for rank, channel in enumerate(ParticipantChannel)}
"""Channel preference after comparable price and quota evidence."""

AccountStatus = Literal["active", "suspended", "expired"]
"""Account states that can affect dispatch eligibility."""

Locality = Literal["local", "hosted"]
"""Where a candidate runs, as the roster's author declares it."""

_LOCALITIES: frozenset[str] = frozenset({"local", "hosted"})


@dataclass(frozen=True)
class ModelCandidate:
    """One provider/model with its routing evidence.

    Attributes
    ----------
    name : str
        Candidate identity.
    model : str
        Model identifier.
    capabilities : ProviderCapabilities
        Channels that may drive the model.
    tags : frozenset[str], default=field(default_factory=frozenset)
        Task features the provider supports.
    data_classes : frozenset[str], default=field(default_factory=lambda: frozenset({"public"}))
        Data classifications the provider accepts.
    price : ModelPrice | None, default=None
        Quoted input/output cost per 1000 tokens. Absence means unknown unless
        ``price_kind=PriceKind.FREE`` is explicitly declared.
    price_kind : PriceKind | None, default=None
        Explicit free/priced/unknown classification; None infers priced from a
        quote and unknown from its absence for legacy callers.
    price_currency : str, default="USD"
        Currency of the quote, for comparison.
    price_revision : str, default=""
        Revision of the quote's source.
    price_source : str, default=""
        Provenance of the quote.
    price_observed_at : float | None, default=None
        UNIX time the quote was observed; ``None`` when unknown.
    price_valid_until : float | None, default=None
        UNIX time the quote expires; ``None`` when unknown.
    rate_limit_utilisation : float | None, default=None
        Observed fraction of quota consumed; absence is unknown.
    quota_source : str, default=""
        Provenance of the quota observation.
    quota_observed_at : float | None, default=None
        UNIX time the quota was observed; ``None`` when unknown.
    quota_valid_until : float | None, default=None
        UNIX time the quota observation expires; ``None`` when unknown.
    account_status : AccountStatus, default="active"
        Account eligibility. A suspended or expired account cannot be routed.
    locality : Locality, default="hosted"
        Where the model runs, as the roster's author declares it. A ``local``
        candidate ranks before every ``hosted`` one. The default is ``hosted``,
        so an undeclared candidate is never preferred as local.
    provider : str, default=""
        Exact catalogue provider identifier. An empty value uses the candidate name.
    allowance_account_id : str, default=""
        Optional exact owner-local account binding for subscription quota evidence.
    """

    name: str
    model: str
    capabilities: ProviderCapabilities
    tags: frozenset[str] = field(default_factory=frozenset)
    data_classes: frozenset[str] = field(default_factory=lambda: frozenset({"public"}))
    price: ModelPrice | None = None
    price_kind: PriceKind | None = None
    price_currency: str = "USD"
    price_revision: str = ""
    price_source: str = ""
    price_observed_at: float | None = None
    price_valid_until: float | None = None
    rate_limit_utilisation: float | None = None
    quota_source: str = ""
    quota_observed_at: float | None = None
    quota_valid_until: float | None = None
    account_status: AccountStatus = "active"
    locality: Locality = "hosted"
    provider: str = ""
    allowance_account_id: str = ""

    def __post_init__(self) -> None:
        """Reject a locality other than ``local`` or ``hosted``."""
        if self.locality not in _LOCALITIES:
            raise ValueError("locality must be 'local' or 'hosted'")

    @property
    def effective_price_kind(self) -> PriceKind:
        """Classify legacy quotes without treating a missing price as free."""
        if self.price_kind is not None:
            return self.price_kind
        return PriceKind.PRICED if self.price is not None else PriceKind.UNKNOWN


@dataclass(frozen=True)
class TaskProfile:
    """Capability, data, and spend requirements for one routed task.

    Attributes
    ----------
    required_tags : frozenset[str], default=field(default_factory=frozenset)
        Features the chosen candidate must expose.
    estimated_input_tokens : int, default=0
        Forecast input tokens, used for price ranking and a cost ceiling.
    estimated_output_tokens : int, default=0
        Forecast output tokens, used for price ranking and a cost ceiling.
    data_classification : str, default="public"
        Classification the candidate must explicitly accept.
    max_estimated_cost : float | None, default=None
        Hard upper bound on the routing estimate in ``currency``. This checks a
        quotation; it is not a provider-side spending reservation or billing cap.
    currency : str, default="USD"
        Currency of ``max_estimated_cost`` and comparable quotes.
    policy : RoutingPolicy, default=field(default_factory=RoutingPolicy)
        Operator rules for unknown/stale observations in unbounded advisory use.
    metered_ref : str, default=""
        The explicit choice of metered use for this task, for example the run
        id the caller records. Empty, the default, excludes every hosted priced
        candidate with ``metered_without_reference``.
    """

    required_tags: frozenset[str] = field(default_factory=frozenset)
    estimated_input_tokens: int = 0
    estimated_output_tokens: int = 0
    data_classification: str = "public"
    max_estimated_cost: float | None = None
    currency: str = "USD"
    policy: RoutingPolicy = field(default_factory=RoutingPolicy)
    metered_ref: str = ""

    def __post_init__(self) -> None:
        """Reject invalid task estimates before evaluating candidates."""
        for count in (self.estimated_input_tokens, self.estimated_output_tokens):
            if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                raise ValueError("estimated token counts must be nonnegative integers")
        if self.max_estimated_cost is not None and not valid_routing_number(
            self.max_estimated_cost
        ):
            raise ValueError("max_estimated_cost must be finite and nonnegative")
        if not self.currency or not self.data_classification:
            raise ValueError("currency and data_classification must be nonempty")
        if self.metered_ref != self.metered_ref.strip():
            raise ValueError("metered_ref must be empty or a reference without surrounding spaces")


@dataclass(frozen=True)
class RouteRejection:
    """Stable reason code for a candidate excluded before ranking."""

    candidate: str
    code: str


@dataclass(frozen=True)
class RoutingChoice:
    """The selected participant and the evidence used to rank it.

    ``estimated_cost`` is None when cost is unknown; it never encodes unknown
    as zero. Price and quota statuses remain visible to downstream callers.
    """

    candidate: ModelCandidate
    channel: ParticipantChannel
    estimated_cost: float | None
    price_status: EvidenceStatus
    quota_status: EvidenceStatus
    reason: str


@dataclass(frozen=True)
class RoutingDecision:
    """One selection, or no selection, plus exclusions with stable reason codes."""

    choice: RoutingChoice | None
    rejected: tuple[RouteRejection, ...]


_Eligible = tuple[
    ModelCandidate, ParticipantChannel, float | None, EvidenceStatus, EvidenceStatus, float
]
"""An eligible candidate with its channel, estimated cost, and price and quota status."""


def route_candidates(
    task: TaskProfile,
    candidates: list[ModelCandidate],
    *,
    which: PathResolver = shutil.which,
    now: float | None = None,
    catalogue: ModelCatalogue | None = None,
    allowance_limits: Mapping[str, RoutingAllowance] | None = None,
) -> RoutingDecision:
    """Evaluate each candidate and return the ranked choice with exclusions.

    Parameters
    ----------
    task : TaskProfile
        Feature, data, cost, and uncertainty policy for the turn.
    candidates : list[ModelCandidate]
        Provider observations to evaluate in their given order.
    which : PathResolver, default=shutil.which
        Binary resolver for headless channels.
    now : float | None, default=None
        UNIX time for observation expiry; defaults to current wall time.
    catalogue : ModelCatalogue | None, default=None
        Exact provider and model quotes to apply. Expired catalogue rows are excluded.
    allowance_limits : Mapping[str, RoutingAllowance] | None, default=None
        Owner-local quota caps for candidates that declare an exact account binding.

    Returns
    -------
    RoutingDecision
        Chosen route, if any, and a reason code per excluded candidate.

    Raises
    ------
    ValueError
        If ``now`` is not finite and non-negative.
    """
    observed_now = time.time() if now is None else now
    if not valid_routing_number(observed_now):
        raise ValueError("now must be finite and nonnegative")
    eligible: list[_Eligible] = []
    rejected: list[RouteRejection] = []
    for candidate in candidates:
        row = (
            catalogue.find(candidate.provider or candidate.name, candidate.model)
            if catalogue is not None
            else None
        )
        if row is not None:
            if observed_now >= row.valid_until:
                rejected.append(RouteRejection(candidate.name, "stale_catalogue_price"))
                continue
            candidate = _apply_quote(candidate, row)
        channel = select_channel(candidate.capabilities, which=which)
        if channel is None:
            rejected.append(RouteRejection(candidate.name, "unreachable"))
            continue
        price_state, quota_state = _evidence(candidate, observed_now)
        cost = None if price_state is EvidenceStatus.INVALID else _estimated_cost(candidate, task)
        code = _rejection_code(task, candidate, price_state, quota_state, cost)
        if code is not None:
            rejected.append(RouteRejection(candidate.name, code))
            continue
        utilisation, code = _allowance_constraint(candidate, allowance_limits or {})
        if code is not None:
            rejected.append(RouteRejection(candidate.name, code))
            continue
        eligible.append((candidate, channel, cost, price_state, quota_state, utilisation))
    if not eligible:
        return RoutingDecision(choice=None, rejected=tuple(rejected))

    candidate, channel, cost, price_state, quota_state, utilisation = min(eligible, key=_rank_key)
    cost_text = "unknown" if cost is None else f"{cost:.4f} {task.currency}"
    reason = (
        f"selected {candidate.name!r} (model {candidate.model!r}) via {channel.value} "
        f"from {len(eligible)} eligible in the {candidate.locality} tier: est_cost={cost_text}, "
        f"price={price_state.value}, quota={quota_state.value}, "
        f"utilisation={candidate.rate_limit_utilisation}"
        + (f", effective_utilisation={utilisation}" if candidate.allowance_account_id else "")
    )
    return RoutingDecision(
        choice=RoutingChoice(candidate, channel, cost, price_state, quota_state, reason),
        rejected=tuple(rejected),
    )


def select_provider(
    task: TaskProfile,
    candidates: list[ModelCandidate],
    *,
    which: PathResolver = shutil.which,
    catalogue: ModelCatalogue | None = None,
    allowance_limits: Mapping[str, RoutingAllowance] | None = None,
) -> RoutingChoice | None:
    """Return the chosen route, or None; use :func:`route_candidates` for exclusions."""
    return route_candidates(
        task, candidates, which=which, catalogue=catalogue, allowance_limits=allowance_limits
    ).choice


def _evidence(
    candidate: ModelCandidate, observed_now: float
) -> tuple[EvidenceStatus, EvidenceStatus]:
    """Classify the original candidate evidence without importing allowance authority."""
    price_state = price_status(
        candidate.effective_price_kind,
        candidate.price,
        observed_at=candidate.price_observed_at,
        valid_until=candidate.price_valid_until,
        now=observed_now,
    )
    quota_state = quota_status(
        candidate.rate_limit_utilisation,
        observed_at=candidate.quota_observed_at,
        valid_until=candidate.quota_valid_until,
        now=observed_now,
    )
    return price_state, quota_state


def _apply_quote(candidate: ModelCandidate, row: CatalogueRow) -> ModelCandidate:
    """Fold in a sourced quote while preserving account and channel evidence."""
    return replace(
        candidate,
        tags=candidate.tags | row.tags,
        price=row.price,
        price_kind=PriceKind.PRICED,
        price_currency=row.currency,
        price_revision=row.verified_at.isoformat(),
        price_source=row.source_url,
        price_observed_at=row.observed_at,
        price_valid_until=row.valid_until,
    )


def _rank_key(entry: _Eligible) -> tuple[int, int, float, int, float, int]:
    """Rank local before hosted, then by today's evidence, utilisation, cost and channel."""
    candidate, channel, cost, price_state, quota_state, utilisation = entry
    return (
        0 if candidate.locality == "local" else 1,
        0 if quota_state is EvidenceStatus.CURRENT else 1,
        utilisation,
        0 if price_state is EvidenceStatus.CURRENT else 1,
        cost if cost is not None else math.inf,
        _CHANNEL_RANK[channel],
    )


def _allowance_constraint(
    candidate: ModelCandidate, limits: Mapping[str, RoutingAllowance]
) -> tuple[float, str | None]:
    """Apply a ceiling only after the candidate passes its existing routing policy."""
    utilisation = candidate.rate_limit_utilisation or 0.0
    if not candidate.allowance_account_id:
        return utilisation, None
    cap = limits.get(candidate.allowance_account_id)
    if cap is None or not cap.usable or cap.vendor != (candidate.provider or candidate.name):
        return utilisation, "allowance_account_unavailable"
    remaining = cap.remaining(candidate.model)
    if remaining is None:
        return utilisation, None
    if remaining == 0:
        return utilisation, "allowance_exhausted"
    return max(utilisation, 1.0 - float(remaining) / 100.0), None


def _estimated_cost(candidate: ModelCandidate, task: TaskProfile) -> float | None:
    """Estimate comparable cost, preserving unknown as None."""
    if candidate.effective_price_kind is PriceKind.FREE:
        return 0.0
    if candidate.price is None:
        return None
    try:
        return candidate.price.estimate(task.estimated_input_tokens, task.estimated_output_tokens)
    except OverflowError:
        return math.inf


def _rejection_code(
    task: TaskProfile,
    candidate: ModelCandidate,
    price_state: EvidenceStatus,
    quota_state: EvidenceStatus,
    estimated: float | None,
) -> str | None:
    """Return the first stable exclusion reason in policy precedence order."""
    if not task.required_tags <= candidate.tags:
        return "missing_capability"
    if task.data_classification not in candidate.data_classes:
        return "data_policy"
    if candidate.account_status != "active":
        return "account_" + candidate.account_status
    if price_state is EvidenceStatus.INVALID:
        return "invalid_price"
    if estimated is not None and not valid_routing_number(estimated):
        return "invalid_price"
    if quota_state is EvidenceStatus.INVALID:
        return "invalid_quota"
    if candidate.rate_limit_utilisation is not None and candidate.rate_limit_utilisation >= 1:
        return "quota_exhausted"
    cost_code = _cost_rejection(task, candidate, price_state, estimated)
    return cost_code or _policy_code(task, price_state, quota_state)


def _cost_rejection(
    task: TaskProfile,
    candidate: ModelCandidate,
    price_state: EvidenceStatus,
    estimated: float | None,
) -> str | None:
    """Apply metering, currency and ceiling rules to the estimate used for ranking."""
    if (
        candidate.effective_price_kind is PriceKind.PRICED
        and candidate.locality == "hosted"
        and not task.metered_ref
    ):
        return "metered_without_reference"
    if (
        candidate.effective_price_kind is PriceKind.PRICED
        and candidate.price_currency != task.currency
    ):
        return "currency_mismatch"
    if task.max_estimated_cost is not None:
        if estimated is None or price_state is not EvidenceStatus.CURRENT:
            return "cost_unverified"
        if estimated > task.max_estimated_cost:
            return "cost_ceiling"
    return None


def _policy_code(
    task: TaskProfile, price_state: EvidenceStatus, quota_state: EvidenceStatus
) -> str | None:
    """Return the exclusion the operator's policy makes of unknown or stale evidence."""
    if price_state is EvidenceStatus.UNKNOWN and task.policy.unknown_price == "refuse":
        return "unknown_price"
    if price_state is EvidenceStatus.STALE and task.policy.stale_price == "refuse":
        return "stale_price"
    if quota_state is EvidenceStatus.UNKNOWN and task.policy.unknown_quota == "refuse":
        return "unknown_quota"
    if quota_state is EvidenceStatus.STALE and task.policy.stale_quota == "refuse":
        return "stale_quota"
    return None
