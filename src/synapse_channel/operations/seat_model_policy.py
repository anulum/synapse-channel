# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner policy for a seat model change
"""Resolve current owner evidence and enforce the seat model policy."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

from synapse_channel.core.aef_canonical import canonical_json
from synapse_channel.core.allowance_account import (
    SEAT_MODEL_REF,
    AllowanceClockSeat,
    parse_allowance_account,
)
from synapse_channel.core.allowance_ledger import allowance_report, bound_allowance_accounts
from synapse_channel.core.entitlements import parse_time
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.frame_canonical import FrameCanonicalError, frame_canonical_json
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.secret_files import read_secret_file
from synapse_channel.core.secure_path import SecurePathError, assert_owner_only_dir_path
from synapse_channel.operations.row import AUTHORITY_OF_EFFECT, SEAT_MODEL_APPLY_OPERATION
from synapse_channel.operations.runner import OperationRunRefused, load_grants
from synapse_channel.participants.model_catalogue import MAX_PRICE_AGE_DAYS, identifier
from synapse_channel.participants.routing_policy import KNOWN_VENDORS, Effort
from synapse_channel.participants.routing_recommend import (
    ModelChoice,
    Recommendation,
    RoutingAccount,
    matching_bucket_times,
)

Refusal = Literal[
    "grant",
    "stale",
    "no_candidate",
    "runner_class",
    "owner_pin",
    "account_mismatch",
    "no_transport",
    "seat_busy",
]
MAX_AGE = timedelta(minutes=10)
SEAT_MODEL_RESOLVE_AUTHORITY = "seat.model.resolve"
_EXECUTE_AUTHORITY = AUTHORITY_OF_EFFECT["execute"]
_GRANT_KEYS = {"subject", "permissions", "component", "expires_at"}
_EVENT_ID = re.compile(r"[0-9a-f]{32}")


class InvalidSeatReferenceError(SynapseError, ValueError):
    """A reference conflicts with the owner-local identity boundary."""

    code = "invalid_seat_model_reference"


class SeatModelRefusalError(SynapseError, ValueError):
    """One stable explanation for an unapplied seat change."""

    code = "seat_model_refusal"

    def __init__(self, reason: Refusal) -> None:
        self.reason: Refusal = reason
        super().__init__(reason)


@dataclass(frozen=True)
class ModelApplyRequest:
    """A new recommendation request attached to an owner-assigned seat reference."""

    seat_ref: str
    class_id: str
    author_vendor: str | None
    risk: str | None
    escalation_ref: str | None = None

    def __post_init__(self) -> None:
        """Require short opaque references before using them for a local path or record."""
        if SEAT_MODEL_REF.fullmatch(self.seat_ref) is None:
            raise InvalidSeatReferenceError("invalid opaque seat reference")
        if self.escalation_ref is not None and _EVENT_ID.fullmatch(self.escalation_ref) is None:
            raise ValueError("invalid escalation reference")


@dataclass(frozen=True)
class BoundSeat:
    """Owner-local association of an exact seat and a subscription account."""

    ref: str
    host: str
    identity: str
    vendor: str
    account_id: str


@dataclass(frozen=True)
class SeatModel:
    """A model and effort without any account or seat identity."""

    provider: str
    model: str
    effort: Effort

    def to_payload(self) -> dict[str, str]:
        """Render the configured or observed model."""
        return {"provider": self.provider, "model": self.model, "effort": self.effort.value}


@dataclass(frozen=True)
class ApplyChoice:
    """A fresh model and its exact account and digest."""

    target: SeatModel
    account_id: str
    digest: str


def _digest(data: bytes) -> str:
    return "sha256:" + sha256(data).hexdigest()


def exact_model_grant(
    path: Path, seat_ref: str, subject: str, *, now: datetime, resolving: bool = False
) -> str:
    """Require all authorities in one fresh, exact-component grant."""
    if not isinstance(subject, str) or not subject.strip():
        raise SeatModelRefusalError("grant")
    authority = SEAT_MODEL_RESOLVE_AUTHORITY if resolving else SEAT_MODEL_APPLY_OPERATION
    required = {_EXECUTE_AUTHORITY, authority}
    try:
        grants = load_grants(path, owner_only=True)
        matches = [
            entry
            for entry in grants
            if entry.keys() == _GRANT_KEYS
            and entry["subject"] == subject
            and entry["component"] == seat_ref
            and entry["expires_at"] > now.timestamp()
            and isinstance(entry["permissions"], list)
            and all(isinstance(permission, str) for permission in entry["permissions"])
            and required <= set(entry["permissions"])
        ]
        if len(matches) != 1:
            raise SeatModelRefusalError("grant")
        return _digest(frame_canonical_json(matches[0]))
    except (OperationRunRefused, FrameCanonicalError):
        raise SeatModelRefusalError("grant") from None


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    document = dict(pairs)
    if len(pairs) != len(document):
        raise ValueError("duplicate owner record field")
    return document


def _owner_document(path: Path, purpose: str) -> object:
    return loads_document(
        read_secret_file(path, flag=purpose, require_single_link=True),
        object_pairs_hook=_unique_object,
    )


def _private_escalation(
    directory: Path, event_ref: str, request: ModelApplyRequest, *, now: datetime
) -> tuple[str, str, str]:
    try:
        assert_owner_only_dir_path(directory, purpose="model escalation journal")
        event = directory / event_ref
        assert_owner_only_dir_path(event, purpose="model escalation record")
        payload = _owner_document(event / "event.json", "model escalation")
        if (
            not isinstance(payload, dict)
            or payload.get("schema") != "synapse.model-escalation.v1"
            or payload.get("kind") != "model_escalation"
            or payload.get("event_id") != event_ref
            or payload.get("class") != request.class_id
        ):
            raise ValueError("incompatible escalation")
        stamp = parse_time(payload.get("recorded_at"), "escalation time")
        if not timedelta(0) <= now - stamp <= MAX_AGE:
            raise ValueError("stale escalation")
        target = payload["escalated"]
        if not isinstance(target, dict) or set(target) != {"provider", "model"}:
            raise ValueError("invalid escalation target")
        return (
            identifier(target["provider"], "provider"),
            identifier(target["model"], "model"),
            identifier(payload.get("account_id"), "account ID"),
        )
    except (KeyError, OSError, ValueError, UnicodeError, RecursionError):
        raise SeatModelRefusalError("stale") from None


def _escalated_choice(
    root: Path, request: ModelApplyRequest, decision: Recommendation, *, now: datetime
) -> ModelChoice | None:
    if request.escalation_ref is None:
        return decision.chosen
    expected = _private_escalation(root, request.escalation_ref, request, now=now)
    return next(
        (row for row in decision.ranked if (row.provider, row.model, row.account_id) == expected),
        None,
    )


def _fresh_epoch(account: RoutingAccount, model: str, *, now: datetime) -> datetime:
    stamps = matching_bucket_times(account, model)
    if not stamps or any(not timedelta(0) <= now - stamp <= MAX_AGE for stamp in stamps):
        raise SeatModelRefusalError("stale")
    return min(stamps)


def resolve_choice(
    request: ModelApplyRequest,
    decision: Recommendation,
    accounts: Mapping[str, RoutingAccount],
    escalations: Path,
    *,
    now: datetime,
) -> ApplyChoice:
    """Resolve the exact model and bind its current evidence to an idempotence digest."""
    if decision.runner is not None:
        raise SeatModelRefusalError("runner_class")
    if decision.chosen is None:
        raise SeatModelRefusalError("no_candidate")
    chosen = _escalated_choice(escalations, request, decision, now=now)
    if chosen is None:
        raise SeatModelRefusalError("stale")
    account = accounts.get(chosen.account_id)
    if account is None:
        raise SeatModelRefusalError("stale")
    stamp = _fresh_epoch(account, chosen.model, now=now)
    verified = decision.catalogue_as_of
    age = now.astimezone(UTC).date() - verified if isinstance(verified, date) else None
    if (
        decision.ledger_as_of is None
        or not timedelta(0) <= now - decision.ledger_as_of <= MAX_AGE
        or verified is None
        or age is None
        or not 0 <= age.days < MAX_PRICE_AGE_DAYS
    ):
        raise SeatModelRefusalError("stale")
    model = SeatModel(chosen.provider, chosen.model, chosen.effort)
    digest = _digest(
        canonical_json(
            {
                "request": {
                    "class": request.class_id,
                    "author_vendor": request.author_vendor,
                    "risk": request.risk,
                },
                "to": {**model.to_payload(), "account_id": chosen.account_id},
                "escalation_ref": request.escalation_ref,
                "ledger_as_of": stamp.isoformat(),
                "catalogue_as_of": verified.isoformat(),
            }
        )
    )
    return ApplyChoice(model, chosen.account_id, digest)


def _parse_pin(pin: object) -> tuple[str | None, Effort | None]:
    if not isinstance(pin, dict) or not pin or pin.keys() - {"model", "effort"}:
        raise ValueError("invalid seat model pin")
    model = None
    if "model" in pin:
        model = identifier(pin["model"], "pinned model")
        vendor, _, name = model.partition("/")
        if vendor not in KNOWN_VENDORS or not name:
            raise ValueError("pin needs an exact provider and model")
    effort = Effort(identifier(pin["effort"], "pinned effort")) if "effort" in pin else None
    return model, effort


def enforce_pins(path: Path, seat_ref: str, choice: SeatModel) -> None:
    """Apply partial owner pins and refuse unreadable or ambiguous pin policy."""
    try:
        try:
            path.lstat()
        except FileNotFoundError:
            return
        data = _owner_document(path, "seat model pins")
        if (
            not isinstance(data, dict)
            or set(data) != {"schema", "pins"}
            or data.get("schema") != "synapse.seat-pins.v1"
            or not isinstance(data["pins"], dict)
        ):
            raise ValueError("invalid pin schema")
        named = f"{choice.provider}/{choice.model}"
        for ref, pin in data["pins"].items():
            if SEAT_MODEL_REF.fullmatch(ref) is None:
                raise ValueError("invalid seat model pin")
            model, effort = _parse_pin(pin)
            if ref == seat_ref:
                if model is not None and model != named:
                    raise ValueError("pinned model differs")
                if effort is not None and effort != choice.effort:
                    raise ValueError("pinned effort differs")
    except (OSError, ValueError, UnicodeError, RecursionError):
        raise SeatModelRefusalError("owner_pin") from None


def _bindings(path: Path) -> tuple[tuple[str, str, AllowanceClockSeat], ...]:
    items = []
    for account_id, row in bound_allowance_accounts(path).items():
        account = parse_allowance_account(row["allowance"])
        if account.clock_start is not None:
            items.append((account_id, account.vendor, account.clock_start))
    return tuple(items)


def validate_opaque_ref(seat_ref: str, names: Iterable[str]) -> None:
    """Reject malformed references or references containing registered identity data."""
    if not isinstance(seat_ref, str) or SEAT_MODEL_REF.fullmatch(seat_ref) is None:
        raise InvalidSeatReferenceError("invalid opaque seat reference")
    for name in names:
        if not isinstance(name, str) or (name and name.casefold() in seat_ref):
            raise InvalidSeatReferenceError("invalid opaque seat reference")


def require_opaque_ref(path: Path, seat_ref: str) -> None:
    """Refuse account IDs, labels and bound seat names from the authorised ledger."""
    private: set[str] = set()
    for account_id, row in bound_allowance_accounts(path, include_unbound=True).items():
        private.update((account_id, str(row["label"])))
        if "allowance" not in row:
            continue
        account = parse_allowance_account(row["allowance"])
        private.add(account.label)
        clock = account.clock_start
        if clock is not None:
            private.update((clock.host, clock.seat, clock.seat.rsplit("/", 1)[-1]))
    validate_opaque_ref(seat_ref, private)


def _seen(account: Mapping[str, Any], place: tuple[str, str]) -> datetime | None:
    """Return when a seat was last verified as signed in to an account, if ever."""
    sign_ins: list[dict[str, str]] = account.get("sign_ins", [])
    times = [
        parse_time(row["seen_at"], "allowance sign-in")
        for row in sign_ins
        if (row["host"], row["seat"]) == place
    ]
    return max(times, default=None)


def require_signed_in_seat(path: Path, binding: BoundSeat, *, now: datetime) -> None:
    """Refuse a seat that is not freshly verified as signed in to its bound account.

    This applies only to an account whose binding lists sign-in fingerprints.
    The seat must have a verified reading from the last ten minutes, and no
    other account may hold a newer verified sign-in for the same seat.
    """
    try:
        accounts = allowance_report(path, as_of=now)["accounts"]
        account = accounts[binding.account_id]
    except (KeyError, OSError, ValueError):
        raise SeatModelRefusalError("account_mismatch") from None
    if "sign_ins" not in account:
        return
    place = (binding.host, binding.identity)
    seen = _seen(account, place)
    if seen is None or not timedelta(0) <= now - seen <= MAX_AGE:
        raise SeatModelRefusalError("stale")
    for other_id, other in accounts.items():
        elsewhere = _seen(other, place) if other_id != binding.account_id else None
        if elsewhere is not None and elsewhere >= seen:
            raise SeatModelRefusalError("account_mismatch")


def load_bound_seat(path: Path, request: ModelApplyRequest, choice: ApplyChoice) -> BoundSeat:
    """Read a unique R-2b binding under the current owner allowance ledger."""
    try:
        items = _bindings(path)
        matches = [item for item in items if item[2].seat_ref == request.seat_ref]
        if len(matches) != 1:
            raise ValueError("ambiguous seat binding")
        account_id, vendor, clock = matches[0]
        if (
            sum(other.seat == clock.seat for _, _, other in items) != 1
            or account_id != choice.account_id
            or vendor != choice.target.provider
        ):
            raise ValueError("seat account changed")
        return BoundSeat(request.seat_ref, clock.host, clock.seat, vendor, account_id)
    except (KeyError, OSError, ValueError, SecurePathError):
        raise SeatModelRefusalError("account_mismatch") from None
