# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — durable local seat-model apply evidence
"""Append model change intents and outcomes to an owner-local EventStore."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, cast

from synapse_channel.advisory_lock import locked
from synapse_channel.core.allowance_account import SEAT_MODEL_REF
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.secure_path import assert_owner_only_file_path, create_owner_only_file
from synapse_channel.operations.seat_model_policy import ApplyChoice, Refusal, SeatModel
from synapse_channel.operations.seat_model_refusals import record_suppression, suppression_count
from synapse_channel.operations.seat_model_transport import Readback

_INTENT = EventKind.SEAT_MODEL_APPLY_INTENT
_APPLIED = EventKind.SEAT_MODEL_APPLIED
_REFUSED = EventKind.SEAT_MODEL_APPLY_REFUSED
_UNKNOWN = EventKind.SEAT_MODEL_APPLY_UNKNOWN
_RESOLVED = EventKind.SEAT_MODEL_APPLY_RESOLVED
_OUTCOMES = frozenset({_INTENT, _APPLIED, _UNKNOWN})
_REFUSAL_SECONDS = 600
_DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
State = Literal["refused", "in_flight", "applied", "unknown"]
Resolution = Literal["applied", "not_applied"]


@dataclass(frozen=True)
class ApplyResult:
    """An owner-facing status without a private seat or account identity."""

    state: State
    digest: str | None = None
    reason: Refusal | None = None
    verification: Readback | None = None

    def to_payload(self) -> dict[str, str | None]:
        """Report the operation state and the opaque recommendation digest."""
        return {
            "state": self.state,
            "recommendation_digest": self.digest,
            "reason": self.reason,
            "verification": self.verification,
        }


@dataclass(frozen=True)
class ModelIntent:
    """A typed intent with exactly the permitted persistent fields."""

    seat_ref: str
    choice: ApplyChoice
    grant_digest: str
    prior: SeatModel | None

    def payload(self, *, now: datetime) -> dict[str, object]:
        """Render the operation for the owner-local event store."""
        return {
            "seat_ref": self.seat_ref,
            "recommendation_digest": self.choice.digest,
            "grant_digest": self.grant_digest,
            "from": None if self.prior is None else self.prior.to_payload(),
            "to": self.choice.target.to_payload(),
            "at": now.isoformat(),
        }


class SeatModelJournal:
    """Serialise owner-local event writes and hold per-seat operation locks."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    @contextmanager
    def seat_lock(self, seat_ref: str) -> Iterator[bool]:
        """Reserve the local writer for this opaque seat across processes."""
        if SEAT_MODEL_REF.fullmatch(seat_ref) is None:
            raise ValueError("invalid opaque seat reference")
        with locked(
            self.directory / f"seat-{seat_ref}.lock", blocking=False, purpose="model apply journal"
        ) as acquired:
            yield acquired

    @contextmanager
    def _store(self) -> Iterator[EventStore]:
        with locked(self.directory / "events.lock", blocking=True, purpose="model apply journal"):
            path = self.directory / "events.sqlite3"
            create_owner_only_file(path)
            assert_owner_only_file_path(
                path, purpose="model apply events", require_single_link=True
            )
            with closing(EventStore(path)) as store:
                yield store

    def _results(self, store: EventStore, seat_ref: str) -> dict[str, ApplyResult]:
        results = {}
        for event in store.iter_events(kinds=_OUTCOMES):
            if event.payload.get("seat_ref") != seat_ref:
                continue
            digest = event.payload.get("recommendation_digest")
            if not isinstance(digest, str) or _DIGEST.fullmatch(digest) is None:
                raise ValueError("invalid model apply history")
            if event.kind == _INTENT:
                results[digest] = ApplyResult("in_flight", digest)
            elif event.kind == _APPLIED:
                verification = event.payload.get("verification")
                if verification not in ("verified", "unverified", "mismatch"):
                    raise ValueError("invalid model apply history")
                results[digest] = ApplyResult(
                    "applied", digest, verification=cast(Readback, verification)
                )
            else:
                results[digest] = ApplyResult("unknown", digest)
        return results

    def prior(self, seat_ref: str, digest: str) -> ApplyResult | None:
        """Return an already recorded result or live intent for this digest."""
        with self._store() as store:
            return self._results(store, seat_ref).get(digest)

    def recover(self, seat_ref: str, *, now: datetime) -> ApplyResult | None:
        """Mark unresolved intents unknown while the caller owns the seat lock."""
        with self._store() as store:
            events = [
                (
                    _UNKNOWN,
                    {"seat_ref": seat_ref, "recommendation_digest": digest, "at": now.isoformat()},
                )
                for digest, result in self._results(store, seat_ref).items()
                if result.state == "in_flight"
            ]
            if not events:
                return None
            store.append_batch(events, ts=now.timestamp(), durable=True)
            return ApplyResult("unknown", events[-1][1]["recommendation_digest"])

    def _unresolved(self, store: EventStore, seat_ref: str) -> dict[str, ApplyResult]:
        blocked: dict[str, ApplyResult] = {}
        for event in store.iter_events(kinds=(_UNKNOWN, _RESOLVED)):
            if event.payload.get("seat_ref") != seat_ref:
                continue
            digest = event.payload.get("recommendation_digest")
            if not isinstance(digest, str) or _DIGEST.fullmatch(digest) is None:
                raise ValueError("invalid model apply history")
            if event.kind == _UNKNOWN:
                blocked[digest] = ApplyResult("unknown", digest)
            else:
                blocked.pop(digest, None)
        return blocked

    def unresolved(self, seat_ref: str) -> ApplyResult | None:
        """Read the oldest outstanding unknown result for a seat."""
        with self._store() as store:
            return next(iter(self._unresolved(store, seat_ref).values()), None)

    def resolve_unknown(
        self,
        seat_ref: str,
        digest: str,
        resolution: Resolution,
        grant_digest: str,
        *,
        now: datetime,
    ) -> bool:
        """Record the owner's observed result while the caller holds the seat lock."""
        if _DIGEST.fullmatch(digest) is None or resolution not in ("applied", "not_applied"):
            raise ValueError("invalid unknown model apply resolution")
        with self._store() as store:
            if digest not in self._unresolved(store, seat_ref):
                return False
            store.append(
                _RESOLVED,
                {
                    "seat_ref": seat_ref,
                    "recommendation_digest": digest,
                    "grant_digest": grant_digest,
                    "resolution": resolution,
                    "at": now.isoformat(),
                },
                ts=now.timestamp(),
                durable=True,
            )
            return True

    def refuse(self, seat_ref: str, result: ApplyResult, *, now: datetime) -> ApplyResult:
        """Record at most one immutable refusal per reason and ten-minute window."""
        reason = result.reason
        if reason is None:
            raise ValueError("a refusal needs a reason")
        stamp = now.timestamp()
        with self._store() as store:
            latest = max(
                (
                    event
                    for event in store.iter_events(kinds=(_REFUSED,))
                    if event.payload.get("seat_ref") == seat_ref
                    and event.payload.get("reason") == reason
                ),
                key=lambda event: (event.ts, event.seq),
                default=None,
            )
            if latest is not None and stamp - latest.ts < _REFUSAL_SECONDS:
                record_suppression(store.storage, seat_ref, reason, latest.seq)
                return result
            prior = (
                0
                if latest is None
                else suppression_count(store.storage, seat_ref, reason, latest.seq)
            )
            store.append(
                _REFUSED,
                {
                    "seat_ref": seat_ref,
                    "reason": reason,
                    "recommendation_digest": result.digest,
                    "suppressed_prior": prior,
                    "at": now.isoformat(),
                },
                ts=stamp,
                durable=True,
            )
        return result

    def intent(
        self,
        seat_ref: str,
        choice: ApplyChoice,
        grant_digest: str,
        prior: SeatModel | None,
        *,
        now: datetime,
    ) -> ModelIntent:
        """Durably record the exact operation before the adapter receives its apply."""
        intent = ModelIntent(seat_ref, choice, grant_digest, prior)
        with self._store() as store:
            store.append(_INTENT, intent.payload(now=now), ts=now.timestamp(), durable=True)
        return intent

    def applied(self, intent: ModelIntent, verification: Readback, *, now: datetime) -> ApplyResult:
        """Append an immutable verified, unverified or mismatched result."""
        with self._store() as store:
            store.append(
                _APPLIED,
                {**intent.payload(now=now), "verification": verification},
                ts=now.timestamp(),
                durable=True,
            )
        return ApplyResult("applied", intent.choice.digest, verification=verification)
