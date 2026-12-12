# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — grant-bound model choice for an idle seat
"""Apply one privately authorised model choice under a qualified seat reservation."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from synapse_channel.operations.seat_model_journal import ApplyResult, Resolution, SeatModelJournal
from synapse_channel.operations.seat_model_policy import (
    ApplyChoice,
    BoundSeat,
    InvalidSeatReferenceError,
    ModelApplyRequest,
    SeatModelRefusalError,
    enforce_pins,
    exact_model_grant,
    load_bound_seat,
    require_opaque_ref,
    require_signed_in_seat,
    resolve_choice,
    validate_opaque_ref,
)
from synapse_channel.operations.seat_model_transport import (
    QualifiedSeatModelAdapter,
    SeatModelTransport,
    SeatState,
)
from synapse_channel.participants.routing_recommend import Recommendation, RoutingAccount

# The qualified adapter stores the observer on the instance. Other
# transports supply a method with the same call signature.
_Adapter = QualifiedSeatModelAdapter | SeatModelTransport
DecisionReader = Callable[[datetime], tuple[Recommendation, Mapping[str, RoutingAccount]]]
_LOG = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class ModelApplyContext:
    """Owner inputs, clock and optionally a qualified adapter for an apply."""

    subject: str
    grants: Path
    ledger: Path
    pins: Path
    escalations: Path
    journal: SeatModelJournal
    read_decision: DecisionReader
    transport: SeatModelTransport | None = None
    registry_names: tuple[str, ...] = ()
    clock: Callable[[], datetime] = _utc_now
    timeout: float = 60


@dataclass(frozen=True)
class _Approved:
    choice: ApplyChoice
    grant_digest: str
    binding: BoundSeat


def _precheck(
    request: ModelApplyRequest,
    context: ModelApplyContext,
    *,
    now: datetime,
    grant: str,
    previous: _Approved | None = None,
) -> _Approved | ApplyResult:
    choice = None
    try:
        decision, accounts = context.read_decision(now)
        choice = resolve_choice(request, decision, accounts, context.escalations, now=now)
        enforce_pins(context.pins, request.seat_ref, choice.target)
        binding = load_bound_seat(context.ledger, request, choice)
        require_signed_in_seat(context.ledger, binding, now=now)
        if previous is not None and binding != previous.binding:
            raise SeatModelRefusalError("account_mismatch")
        if previous is not None and choice.digest != previous.choice.digest:
            raise SeatModelRefusalError("stale")
        return _Approved(choice, grant, binding)
    except SeatModelRefusalError as refusal:
        digest = previous.choice.digest if previous is not None else None
        return ApplyResult("refused", digest if choice is None else choice.digest, refusal.reason)


def _ready(adapter: _Adapter | None, binding: BoundSeat) -> tuple[_Adapter, SeatState]:
    if adapter is None or not adapter.lifecycles:
        raise SeatModelRefusalError("no_transport")
    observed = adapter.observe(binding)
    if observed is not None and observed.lifecycle not in adapter.lifecycles:
        raise SeatModelRefusalError("no_transport")
    if observed is None or not observed.idle:
        raise SeatModelRefusalError("seat_busy")
    return adapter, observed


async def _apply_reserved(
    request: ModelApplyRequest,
    context: ModelApplyContext,
    before: _Approved,
    adapter: _Adapter,
    state: SeatState,
) -> ApplyResult:
    journal = context.journal
    digest = before.choice.digest
    intent = None
    try:
        async with asyncio.timeout(context.timeout):
            async with adapter.reserve(before.binding, state, before.choice.target) as apply:
                now = context.clock()
                try:
                    grant = exact_model_grant(
                        context.grants, request.seat_ref, context.subject, now=now
                    )
                except SeatModelRefusalError:
                    return ApplyResult("refused", digest, "grant")
                if grant != before.grant_digest:
                    return ApplyResult("refused", digest, "grant")
                require_opaque_ref(context.ledger, request.seat_ref)
                after = _precheck(request, context, now=now, grant=grant, previous=before)
                if isinstance(after, ApplyResult):
                    return journal.refuse(request.seat_ref, after, now=now)
                _, observed = _ready(adapter, after.binding)
                if observed != state:
                    raise SeatModelRefusalError("seat_busy")
                intent = journal.intent(
                    request.seat_ref, after.choice, after.grant_digest, observed.model, now=now
                )
                result = journal.applied(intent, await apply(), now=context.clock())
                if result.verification == "mismatch":
                    _LOG.warning("Seat model read-back differs from the granted target")
                return result
    except (OSError, ValueError) as error:
        now = context.clock()
        if intent is not None:
            return (
                journal.recover(request.seat_ref, now=now)
                or journal.prior(request.seat_ref, digest)
                or ApplyResult("unknown", digest)
            )
        if isinstance(error, InvalidSeatReferenceError):
            raise
        reason = error.reason if isinstance(error, SeatModelRefusalError) else "seat_busy"
        return journal.refuse(request.seat_ref, ApplyResult("refused", digest, reason), now=now)


async def apply_to_seat(request: ModelApplyRequest, context: ModelApplyContext) -> ApplyResult:
    """Recompute and apply one granted choice without changing the seat's account."""
    if not 0 < context.timeout <= 60:
        raise ValueError("model apply timeout must be greater than zero and at most 60 seconds")
    seat = request.seat_ref
    validate_opaque_ref(seat, context.registry_names)
    try:
        initial_grant = exact_model_grant(
            context.grants, seat, context.subject, now=context.clock()
        )
    except SeatModelRefusalError:
        return ApplyResult("refused", reason="grant")
    require_opaque_ref(context.ledger, seat)
    journal = context.journal
    with journal.seat_lock(seat) as acquired:
        now = context.clock()
        try:
            grant = exact_model_grant(context.grants, seat, context.subject, now=now)
        except SeatModelRefusalError:
            return ApplyResult("refused", reason="grant")
        if grant != initial_grant:
            return ApplyResult("refused", reason="grant")
        require_opaque_ref(context.ledger, seat)
        if acquired:
            journal.recover(seat, now=now)
        halt = journal.unresolved(seat)
        if halt is not None:
            return halt
        before = _precheck(request, context, now=now, grant=grant)
        if isinstance(before, ApplyResult):
            return journal.refuse(seat, before, now=now)
        digest = before.choice.digest
        prior = journal.prior(seat, digest)
        if prior is not None:
            return prior
        try:
            adapter, state = _ready(context.transport, before.binding)
            if not acquired:
                raise SeatModelRefusalError("seat_busy")
        except SeatModelRefusalError as refusal:
            return journal.refuse(
                request.seat_ref, ApplyResult("refused", digest, refusal.reason), now=now
            )
        return await _apply_reserved(request, context, before, adapter, state)


def resolve_unknown_apply(
    seat_ref: str,
    digest: str,
    resolution: Resolution,
    *,
    subject: str,
    grants: Path,
    ledger: Path,
    journal: SeatModelJournal,
    registry_names: tuple[str, ...] = (),
    clock: Callable[[], datetime] = _utc_now,
) -> bool:
    """Acknowledge an inspected unknown result with a separate exact operator grant."""
    validate_opaque_ref(seat_ref, registry_names)
    first = exact_model_grant(grants, seat_ref, subject, now=clock(), resolving=True)
    require_opaque_ref(ledger, seat_ref)
    with journal.seat_lock(seat_ref) as acquired:
        now = clock()
        grant = exact_model_grant(grants, seat_ref, subject, now=now, resolving=True)
        if not acquired or grant != first:
            return False
        require_opaque_ref(ledger, seat_ref)
        return journal.resolve_unknown(seat_ref, digest, resolution, grant, now=now)
