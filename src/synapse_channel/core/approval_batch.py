# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — one signed decision over a homogeneous batch of open approvals
"""Decide a homogeneous batch of open reversible approvals, or write nothing.

The hub checks the whole batch before any note is journalled. Every item must
be reversible and open, and the batch must share one intent template, one
scope, one tenant and one policy generation. The person's signature covers the
ordered list of item digests. Each granted item is an ordinary approval note
that names the batch. The review dwell is one measurement for the batch, from
the latest request to the decision, not a separate clock per item.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from synapse_channel.core.aef_canonical import AefCanonicalizationError, canonical_json
from synapse_channel.core.approvals import (
    APPROVAL_NOTE_KIND,
    STATE_APPROVED,
    format_approval_note,
)
from synapse_channel.core.finite_numbers import finite_number
from synapse_channel.core.journal import EventKind
from synapse_channel.core.ledger import ProgressNote
from synapse_channel.core.persistence import EventStore

REVERSIBLE = "reversible"
"""The only effect class a batch may contain."""

_DIGEST = re.compile(r"[0-9a-f]{64}")
_REFUSAL = "the batch signature does not verify"


@dataclass(frozen=True)
class OpenApproval:
    """One open approval the hub already holds, keyed by its subject digest.

    Attributes
    ----------
    subject_digest : str
        Lower-case SHA-256 of the item the approval names.
    effect_class : str
        ``reversible``, ``restorable``, ``one_way`` or ``extend``.
    template_digest : str
        Digest of the intent template the item was declared under.
    scope : str
        The one scope the item belongs to.
    tenant_id : str
        The tenant the item belongs to.
    policy_generation : int
        The policy generation the item was planned under.
    requested_at : float
        When the request was journalled, in seconds.
    open : bool
        Whether the request is still awaiting a decision.
    """

    subject_digest: str
    effect_class: str
    template_digest: str
    scope: str
    tenant_id: str
    policy_generation: int
    requested_at: float
    open: bool


@dataclass(frozen=True)
class BatchDecision:
    """The outcome of one batch decision.

    Attributes
    ----------
    granted : bool
        Whether every item was journalled.
    reason : str
        Why the batch was refused, or ``""`` when it was granted.
    batch_id : str
        The 64-hex name of a granted batch, or ``""``.
    subjects : tuple[str, ...]
        The ordered digests that were journalled, or empty.
    review_elapsed : float | None
        Seconds from the latest request to the decision, or ``None`` when refused.
    review_fast : bool
        Whether that one elapsed time is inside the minimum review.
    """

    granted: bool
    reason: str
    batch_id: str
    subjects: tuple[str, ...]
    review_elapsed: float | None
    review_fast: bool


def _refused(reason: str) -> BatchDecision:
    """Return a refusal that journalled nothing."""
    return BatchDecision(False, reason, "", (), None, False)


def _request_problem(
    approver: str,
    ordered: Sequence[str],
    max_batch_size: int,
    min_review_seconds: object,
    now: object,
) -> str | None:
    """Return why the request shape is unusable, or ``None``."""
    if not approver or any(ord(char) < 32 for char in approver):
        return "the batch needs a person"
    if isinstance(max_batch_size, bool) or not isinstance(max_batch_size, int):
        return "max_batch_size must be an integer of at least 1"
    if max_batch_size < 1:
        return "max_batch_size must be an integer of at least 1"
    review_seconds = finite_number(min_review_seconds)
    if review_seconds is None or review_seconds < 0:
        return "min_review_seconds must be a non-negative number"
    if finite_number(now) is None:
        return "the decision time must be a number"
    count = len(ordered)
    if count < 1 or count > max_batch_size:
        return f"a batch needs 1 to {max_batch_size} items"
    return None


def _bound_items(
    ordered: Sequence[str], lookup: Mapping[str, OpenApproval]
) -> tuple[OpenApproval, ...] | str:
    """Return the open items in signature order, or why the list cannot be a batch."""
    seen: set[str] = set()
    items: list[OpenApproval] = []
    for digest in ordered:
        if not isinstance(digest, str) or _DIGEST.fullmatch(digest) is None:
            return "each item digest must be 64 lower-case hex characters"
        if digest in seen:
            return "a batch item repeats"
        seen.add(digest)
        item = lookup.get(digest)
        if item is None or not item.open:
            return "a batch item is not open"
        if finite_number(item.requested_at) is None:
            return "the time of a request must be a finite number"
        items.append(item)
    return tuple(items)


def _homogeneous(items: Sequence[OpenApproval]) -> str | None:
    """Return why the open items are not one reversible batch, or ``None``."""
    if any(item.effect_class != REVERSIBLE for item in items):
        return "a batch item is not reversible"
    first = items[0]
    generations = (item.policy_generation for item in items)
    if any(isinstance(value, bool) or value < 1 for value in generations):
        return "a policy generation must be an integer of at least 1"
    if any(item.template_digest != first.template_digest for item in items):
        return "a batch mixes intent templates"
    if any(item.scope != first.scope for item in items):
        return "a batch mixes scopes"
    if any(item.tenant_id != first.tenant_id for item in items):
        return "a batch mixes tenants"
    if any(item.policy_generation != first.policy_generation for item in items):
        return "a batch mixes policy generations"
    return None


def _signature_verifies(ordered: Sequence[str], signature: bytes, public_key: bytes) -> bool:
    """Return whether ``public_key`` signed the ordered digests."""
    if len(public_key) != 32 or len(signature) != 64:
        return False
    try:
        signed = canonical_json(list(ordered))
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, signed)
    except (AefCanonicalizationError, InvalidSignature, ValueError):
        return False
    return True


def _dwell(
    items: Sequence[OpenApproval], now: float, min_review_seconds: float
) -> tuple[float, bool] | None:
    """Return the batch's one elapsed review and whether it is inside the minimum.

    The clock starts at the latest request, when the batch first existed whole.
    The times are subtracted and compared as they were written. ``None`` means
    that no float can hold their distance.
    """
    elapsed = Fraction(now) - max(Fraction(item.requested_at) for item in items)
    try:
        return float(elapsed), elapsed < Fraction(min_review_seconds)
    except OverflowError:
        return None


def _notes(
    approver: str, items: Sequence[OpenApproval], batch_id: str, now: float
) -> tuple[tuple[str, dict[str, object]], ...]:
    """Return one approval note per item, each naming ``batch_id``."""
    rows: list[tuple[str, dict[str, object]]] = []
    for item in items:
        subject = f"sha256:{item.subject_digest}"
        text = format_approval_note(
            subject=subject, state=STATE_APPROVED, reason=f"batch {batch_id}"
        )
        note = ProgressNote(subject, approver, APPROVAL_NOTE_KIND, text, now)
        rows.append((EventKind.LEDGER_PROGRESS, note.as_dict()))
    return tuple(rows)


def decide_homogeneous_batch(
    store: EventStore,
    approver: str,
    ordered: Sequence[str],
    lookup: Mapping[str, OpenApproval],
    *,
    signature: bytes,
    public_key: bytes,
    max_batch_size: int,
    min_review_seconds: float,
    now: float,
) -> BatchDecision:
    """Journal every item of one homogeneous batch, or journal nothing.

    Parameters
    ----------
    store : EventStore
        The hub journal. A grant is one transaction of approval notes.
    approver : str
        The person who decided.
    ordered : Sequence[str]
        Item digests in the signed order.
    lookup : Mapping[str, OpenApproval]
        Open approvals keyed by subject digest.
    signature : bytes
        Ed25519 signature over the ordered item digests.
    public_key : bytes
        Raw Ed25519 public key the signature verifies under.
    max_batch_size : int
        The most items one batch may hold.
    min_review_seconds : float
        The dwell the batch as a whole is measured against.
    now : float
        The decision time, in seconds.

    Returns
    -------
    BatchDecision
        The grant, or the reason nothing was written.
    """
    problem = _request_problem(approver, ordered, max_batch_size, min_review_seconds, now)
    if problem is not None:
        return _refused(problem)
    bound = _bound_items(ordered, lookup)
    if isinstance(bound, str):
        return _refused(bound)
    problem = _homogeneous(bound)
    if problem is not None:
        return _refused(problem)
    if not _signature_verifies(ordered, signature, public_key):
        return _refused(_REFUSAL)
    dwell = _dwell(bound, now, min_review_seconds)
    if dwell is None:
        return _refused("the time of the review must be a finite number")
    elapsed, fast = dwell
    batch_id = hashlib.sha256(canonical_json(list(ordered))).hexdigest()
    store.append_batch(_notes(approver, bound, batch_id, float(now)), ts=float(now), durable=True)
    return BatchDecision(True, "", batch_id, tuple(ordered), elapsed, fast)
