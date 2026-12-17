# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the public view of a journal event that multi-hub followers see
"""The public view of a journal event that multi-hub followers see.

A hub serves its journal to authorised followers over the multi-hub log. Its own journal
keeps private accounting that no other hub needs: every claim-snapshot event
(:data:`~synapse_channel.core.replay.SNAPSHOT_KINDS`: ``claim``, ``task_update``,
``checkpoint`` and ``handoff``) carries
:meth:`~synapse_channel.core.state_models.TaskClaim.as_persisted_dict`, which adds the
credential-derived ``quota_principal`` and the forwarding ``via_peer`` to the public
:meth:`~synapse_channel.core.state_models.TaskClaim.as_dict` fields, and other kinds carry
principals, session identifiers, token identifiers and request keys.

:func:`public_event_view` is the one rule for what a follower sees (view
:data:`PUBLIC_VIEW_VERSION`). It denies by default, by kind:

* a kind with a named follower consumer is **served**, keeping only the fields its consumers
  read (an allow-list per kind), so a field added later stays private until it is listed;
* the operation records that followers read lose only ``request_key``;
* ``ledger_task`` is served unchanged, because a content-bound causal parent references it by
  its complete-event fingerprint;
* every other kind is **withheld**: it keeps its ``seq``, ``ts`` and ``kind``, and its payload
  becomes the constant stub ``{"_withheld": PUBLIC_VIEW_VERSION}``. The follower validates a
  contiguous log, so a withheld event is stubbed, never dropped.

The view is applied at both ends of the multi-hub log: the owning hub serves it
(``handlers.multihub._read_snapshot``), and a follower applies it to every fetched event
before it fingerprints or folds them
(:meth:`~synapse_channel.core.multihub_follower.MultiHubFollower.poll`). It is idempotent,
so a raw event from an older owner and the served event from a newer owner give the same
fingerprint, and an upgrade raises no false equivocation. A new kind is withheld until it is
listed here with its consumer and its fields, in a reviewed change.

Every released version stays available, frozen, through ``public_event_view(event,
version=...)`` (:data:`PUBLIC_VIEW_VERSIONS`), because a view that grows is not covered by
upgrading followers first: a follower that stored a row under an older view must compare a
row it reads again under that same older view. Version ``public-v3`` adds one field,
``dead_lettered`` on ``delivery_receipt_immediate``, for the dead-letter count of fleet health.
An older follower applies its own view to a ``public-v3`` row and gets exactly the row it
would have read before: the new field is dropped, and every withheld kind is re-stubbed.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.replay import SNAPSHOT_KINDS

__all__ = [
    "PUBLIC_CLAIM_FIELDS",
    "PUBLIC_VIEW_VERSION",
    "PUBLIC_VIEW_VERSIONS",
    "SERVED_KINDS",
    "is_withheld",
    "public_event_view",
]

PUBLIC_VIEW_VERSIONS: tuple[str, ...] = ("public-v2", "public-v3")
"""Every released view, oldest first. A released view is never changed again."""

PUBLIC_VIEW_VERSION = PUBLIC_VIEW_VERSIONS[-1]
"""The current version of the view, recorded in every withheld event's stub."""

_WITHHELD_FIELD = "_withheld"

PUBLIC_CLAIM_FIELDS: frozenset[str] = frozenset(
    {
        "checkpoint",
        "claimed_at",
        "data_ref",
        "epoch",
        "git",
        "lease_expires_at",
        "note",
        "owner",
        "ownership_epoch",
        "path_identity",
        "paths",
        "status",
        "task_id",
        "version",
        "worktree",
    }
)
"""The fields of :meth:`~synapse_channel.core.state_models.TaskClaim.as_dict`, the public claim."""

_RECEIPT_FIELDS = frozenset({"delivered", "message_seq"})

_V2_FIELD_LISTS: Mapping[str, frozenset[str]] = {
    **dict.fromkeys(SNAPSHOT_KINDS, PUBLIC_CLAIM_FIELDS),
    # The follower fold and Fleet's incident timeline read a release as a claim snapshot
    # plus how it was released.
    EventKind.RELEASE: PUBLIC_CLAIM_FIELDS | {"via"},
    # The follower fold's observed progress.
    EventKind.LEDGER_PROGRESS: frozenset({"author", "kind", "posted_at", "task_id", "text"}),
    # Fleet's pool adverts and journal checkpoints verify a signed advert.
    EventKind.ENTITLEMENT_ADVERT: frozenset(
        {"advert", "advertiser", "advertiser_key_id", "hub_id"}
    ),
    # Fleet's health view of partitions and heals.
    EventKind.MULTIHUB_PARTITION: frozenset(
        {
            "contesting_hubs",
            "local_hub_id",
            "namespace",
            "outcome",
            "owner_hub_id",
            "transition",
        }
    ),
    EventKind.MULTIHUB_HEAL: frozenset(
        {
            "local_hub_id",
            "namespace",
            "observation_refreshed",
            "outcome",
            "owner_hub_id",
            "previous_contesting_hubs",
        }
    ),
    # Fleet's ops mirror reads a receipt's state and the message it belongs to.
    EventKind.DELIVERY_RECEIPT_IMMEDIATE: _RECEIPT_FIELDS,
    EventKind.DELIVERY_RECEIPT_DEFERRED: _RECEIPT_FIELDS,
    EventKind.DELIVERY_RECEIPT_EXPIRED: _RECEIPT_FIELDS,
    EventKind.DELIVERY_RECEIPT_REQUESTED: _RECEIPT_FIELDS,
}
"""The field lists of view ``public-v2`` (Core 0.99.66 to 0.99.70), frozen."""

_V3_FIELD_LISTS: Mapping[str, frozenset[str]] = {
    **_V2_FIELD_LISTS,
    # Fleet's health view counts a mirrored dead letter. The flag adds one bit to an
    # undelivered receipt, that the message was directed; its target stays private.
    EventKind.DELIVERY_RECEIPT_IMMEDIATE: _RECEIPT_FIELDS | {"dead_lettered"},
}
"""The field lists of view ``public-v3``."""

_FIELD_LISTS_BY_VERSION: Mapping[str, Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        "public-v2": MappingProxyType(dict(_V2_FIELD_LISTS)),
        "public-v3": MappingProxyType(dict(_V3_FIELD_LISTS)),
    }
)

_OPERATION_KINDS: frozenset[str] = frozenset(
    {
        # Fleet's operation evidence and its scope-stop reading.
        EventKind.OPERATION_DECLARED,
        EventKind.OPERATION_OUTCOME,
        EventKind.OPERATION_VERIFIED,
        EventKind.OPERATION_ATTEMPT_ANSWERED,
        EventKind.OPERATION_SEALED,
        EventKind.OPERATION_STOP_READBACK,
        EventKind.OPERATION_STOPPED,
        EventKind.OPERATION_RESUMED,
    }
)
_OPERATION_PRIVATE_FIELDS = frozenset({"request_key"})
_OWNER_LOCAL_OPERATION_KINDS = frozenset(
    {
        EventKind.GUARDRAIL_VERDICT,
        EventKind.SEAT_MODEL_APPLY_INTENT,
        EventKind.SEAT_MODEL_APPLIED,
        EventKind.SEAT_MODEL_APPLY_REFUSED,
        EventKind.SEAT_MODEL_APPLY_UNKNOWN,
        EventKind.SEAT_MODEL_APPLY_RESOLVED,
    }
)

_WHOLE_KINDS: frozenset[str] = frozenset({EventKind.LEDGER_TASK})

SERVED_KINDS: frozenset[str] = (
    frozenset(_FIELD_LISTS_BY_VERSION[PUBLIC_VIEW_VERSION]) | _OPERATION_KINDS | _WHOLE_KINDS
)
"""The kinds a follower receives with a payload; every other kind is withheld."""


def _withheld_payload(version: str = PUBLIC_VIEW_VERSION) -> dict[str, Any]:
    """Return a fresh copy of the constant stub of a withheld event under ``version``."""
    return {_WITHHELD_FIELD: version}


def is_withheld(event: StoredEvent) -> bool:
    """Return whether ``event`` is the stub of a withheld event.

    Parameters
    ----------
    event : StoredEvent
        One event as a follower received it.

    Returns
    -------
    bool
        ``True`` when the payload is exactly the withheld stub of a released view version,
        so a stub a follower stored under an older view stays recognisable.
    """
    return any(event.payload == _withheld_payload(version) for version in PUBLIC_VIEW_VERSIONS)


def public_event_view(event: StoredEvent, *, version: str = PUBLIC_VIEW_VERSION) -> StoredEvent:
    """Return ``event`` as a multi-hub follower may see it.

    Parameters
    ----------
    event : StoredEvent
        One event read from a hub's journal, raw or already viewed.
    version : str, default=PUBLIC_VIEW_VERSION
        The released view to apply, one of :data:`PUBLIC_VIEW_VERSIONS`; the current one
        by default. A follower that stored a row under an older view compares a row it
        reads again under that view.

    Returns
    -------
    StoredEvent
        The event with only its kind's listed fields, without ``request_key`` for an
        operation record, unchanged for ``ledger_task``, or as the withheld stub of
        ``version`` for a kind no follower consumes. The same object when nothing changes.

    Raises
    ------
    ValueError
        If ``version`` is not a released view.
    """
    field_lists = _FIELD_LISTS_BY_VERSION.get(version)
    if field_lists is None:
        known = ", ".join(PUBLIC_VIEW_VERSIONS)
        raise ValueError(f"unknown public view version {version!r}; known: {known}")
    if event.kind in _WHOLE_KINDS:
        return event
    fields = field_lists.get(event.kind)
    if event.kind in _OWNER_LOCAL_OPERATION_KINDS:
        payload = _withheld_payload(version)
    elif fields is not None:
        payload = {key: value for key, value in event.payload.items() if key in fields}
    elif event.kind in _OPERATION_KINDS:
        payload = {
            key: value
            for key, value in event.payload.items()
            if key not in _OPERATION_PRIVATE_FIELDS
        }
    else:
        payload = _withheld_payload(version)
    if payload == event.payload:
        return event
    return StoredEvent(seq=event.seq, ts=event.ts, kind=event.kind, payload=payload)
