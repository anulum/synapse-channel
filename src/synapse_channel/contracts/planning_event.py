# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — reference reader for synapse.planning-event.v1
"""Read an append-only planning event and rebuild its item index.

A planning event carries no authority. ``created`` starts an item with
``prev`` null. Every later event of that item sets ``prev`` to the SHA-256
of the previous event's canonical bytes. The author's key signs those bytes
with the signature suite. ``state_derived`` must name a derivation. An
upcaster from schema version 0 to 1 is pure and adds no field of its own.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from typing import Any

from synapse_channel.core.aef_canonical import IJSON_MAX_INTEGER, canonical_json
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.signature_suite import SignatureSuiteError, unb64, verify
from synapse_channel.core.waist_compatibility import (
    EnumPolicy,
    WaistCompatibilityError,
    WaistReaderSpec,
    read_waist_document,
)

CONTRACT = "synapse.planning-event.v1"
"""The contract name a planning event carries."""

DOMAIN = CONTRACT
"""Domain separation for the author's signature."""

KINDS = frozenset({"created", "edited", "linked", "state_derived", "closed", "superseded"})
"""The planning changes an event may name."""

DERIVATION_SOURCES = frozenset({"core", "git", "review"})
"""Facts a derived state may cite."""

_AUTHORITY = frozenset({"grant", "claim", "approve", "authority"})
_ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_ITEM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*:[A-Za-z0-9][A-Za-z0-9._-]*:[A-Za-z0-9]+-[0-9]+$")
_AUTHOR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_SPEC = WaistReaderSpec(
    contract_name="synapse.planning-event",
    major=1,
    known_fields=frozenset(
        {
            "id",
            "item",
            "kind",
            "schema_version",
            "prev",
            "author",
            "at_ms",
            "body",
            "refs",
            "signature",
            "adapter_ref",
        }
    ),
    required_fields=frozenset(
        {
            "id",
            "item",
            "kind",
            "schema_version",
            "prev",
            "author",
            "at_ms",
            "body",
            "refs",
            "signature",
        }
    ),
    enum_policies={"kind": EnumPolicy(allowed=KINDS)},
)

KeyRing = Mapping[str, tuple[str, bytes]]
"""``key_id`` to ``(suite, public_bytes)``."""


class PlanningEventError(SynapseError, ValueError):
    """A planning event, its chain, or its signature was refused."""

    code = "planning_event"


def unsigned_document(event: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``event`` without its signature.

    Parameters
    ----------
    event : Mapping[str, Any]
        One stored planning event.

    Returns
    -------
    dict[str, Any]
        The bytes that the author's key signs.
    """
    return {key: value for key, value in event.items() if key != "signature"}


def signed_message(event: Mapping[str, Any]) -> bytes:
    """Return the canonical bytes an author's key signs.

    Parameters
    ----------
    event : Mapping[str, Any]
        One stored planning event.

    Returns
    -------
    bytes
        Canonical JSON of the event with the signature removed.
    """
    return canonical_json(unsigned_document(event))


def event_digest(event: Mapping[str, Any]) -> str:
    """Return the SHA-256 hex digest of one stored event.

    Parameters
    ----------
    event : Mapping[str, Any]
        The event as it was stored, signature included.

    Returns
    -------
    str
        Lower-case hex digest. The next event's ``prev`` is this value.
    """
    return hashlib.sha256(canonical_json(dict(event))).hexdigest()


def upcast(event: Mapping[str, Any]) -> dict[str, Any]:
    """Return schema version 1 of ``event`` without changing ``event``.

    Parameters
    ----------
    event : Mapping[str, Any]
        A version 0 or version 1 document.

    Returns
    -------
    dict[str, Any]
        A new mapping. Version 0 gains ``schema_version`` 1 and nothing else.

    Raises
    ------
    PlanningEventError
        If the version is not 0 or 1.
    """
    version = event.get("schema_version", 0)
    if isinstance(version, bool) or not isinstance(version, int):
        raise PlanningEventError("schema_version must be an integer")
    if version == 0:
        lifted = dict(event)
        lifted["schema_version"] = 1
        return lifted
    if version == 1:
        return dict(event)
    raise PlanningEventError("unknown schema version")


def read_event(
    event: Mapping[str, Any],
    *,
    previous: Mapping[str, Any] | None,
    keys: KeyRing,
) -> dict[str, Any]:
    """Read one event against ``previous`` and the author's key.

    Parameters
    ----------
    event : Mapping[str, Any]
        The stored event.
    previous : Mapping[str, Any] | None
        The previous stored event of the same item, or ``None`` at the start.
    keys : KeyRing
        Public keys addressed by ``key_id``.

    Returns
    -------
    dict[str, Any]
        The event at schema version 1.

    Raises
    ------
    PlanningEventError
        If the event is unsigned, the chain is broken, or a derived state
        names no derivation.
    """
    if not isinstance(event, Mapping):
        raise PlanningEventError("event must be an object")
    _require_signature(event, keys)
    lifted = upcast(event)
    _accept_waist(lifted)
    _require_shape(lifted)
    body = _checked_body(lifted.get("body"))
    if lifted.get("kind") == "state_derived" and not _has_derivation(body):
        raise PlanningEventError("state without a derivation")
    if not _prev_holds(lifted, previous):
        raise PlanningEventError("broken prev")
    return lifted


def read_chain(events: list[Mapping[str, Any]], keys: KeyRing) -> list[dict[str, Any]]:
    """Read ``events`` in order, each against the stored event before it.

    Parameters
    ----------
    events : list[Mapping[str, Any]]
        One item's log, oldest first. Several items may be interleaved.
    keys : KeyRing
        Public keys addressed by ``key_id``.

    Returns
    -------
    list[dict[str, Any]]
        Each event at schema version 1.

    Raises
    ------
    PlanningEventError
        If ``events`` is not a list, or an event fails to read against the one
        before it.
    """
    if not isinstance(events, list):
        raise PlanningEventError("chain must be a list")
    previous: Mapping[str, Any] | None = None
    read: list[dict[str, Any]] = []
    for event in events:
        read.append(read_event(event, previous=previous, keys=keys))
        previous = event
    return read


def rebuild_index(events: Sequence[Mapping[str, Any]]) -> bytes:
    """Return the canonical item index of ``events``.

    Parameters
    ----------
    events : Sequence[Mapping[str, Any]]
        Events already read, oldest first.

    Returns
    -------
    bytes
        Canonical JSON. The same log rebuilds the same bytes.
    """
    index: dict[str, dict[str, Any]] = {}
    for event in events:
        index[str(event["item"])] = {
            "id": event["id"],
            "kind": event["kind"],
            "at_ms": event["at_ms"],
        }
    return canonical_json(index)


def _accept_waist(event: Mapping[str, Any]) -> None:
    try:
        read_waist_document(event, _SPEC)
    except WaistCompatibilityError as exc:
        raise PlanningEventError(str(exc)) from None


def _require_shape(event: Mapping[str, Any]) -> None:
    if not isinstance(event.get("id"), str) or _ULID.fullmatch(event["id"]) is None:
        raise PlanningEventError("id must be a ULID")
    if not isinstance(event.get("item"), str) or _ITEM.fullmatch(event["item"]) is None:
        raise PlanningEventError("item must be group:repo:kind-seq")
    if not isinstance(event.get("author"), str) or _AUTHOR.fullmatch(event["author"]) is None:
        raise PlanningEventError("author must be a principal")
    at_ms = event.get("at_ms")
    if isinstance(at_ms, bool) or not isinstance(at_ms, int) or not 0 <= at_ms <= IJSON_MAX_INTEGER:
        raise PlanningEventError("at_ms must be UTC epoch milliseconds")
    refs = event.get("refs")
    if not isinstance(refs, list) or any(not isinstance(item, str) or not item for item in refs):
        raise PlanningEventError("refs must be a list of text")


def _checked_body(body: object) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise PlanningEventError("body must be an object")
    if _AUTHORITY & set(body):
        raise PlanningEventError("planning fields carry no authority")
    return body


def _has_derivation(body: Mapping[str, Any]) -> bool:
    derivation = body.get("derivation")
    if not isinstance(derivation, dict):
        return False
    source = derivation.get("source")
    digests = derivation.get("digests")
    if source not in DERIVATION_SOURCES or not isinstance(digests, list) or not digests:
        return False
    return all(isinstance(item, str) and _HEX64.fullmatch(item) for item in digests)


def _require_signature(event: Mapping[str, Any], keys: KeyRing) -> None:
    raw = event.get("signature")
    if not isinstance(raw, Mapping):
        raise PlanningEventError("unsigned event")
    suite, key_id, signature = raw.get("suite"), raw.get("key_id"), raw.get("signature")
    if not isinstance(suite, str) or not isinstance(key_id, str) or not isinstance(signature, str):
        raise PlanningEventError("unsigned event")
    found = keys.get(key_id)
    if found is None or found[0] != suite:
        raise PlanningEventError("unknown author key")
    try:
        signature_bytes = unb64(signature, "signature")
    except SignatureSuiteError:
        raise PlanningEventError("unsigned event") from None
    message = signed_message(event)
    if not verify(suite, found[1], DOMAIN, message, signature_bytes):
        raise PlanningEventError("signature does not verify")


def _prev_holds(event: Mapping[str, Any], previous: Mapping[str, Any] | None) -> bool:
    kind = event.get("kind")
    prev = event.get("prev")
    if kind == "created":
        return prev is None
    if previous is None or previous.get("item") != event.get("item"):
        return False
    return prev == hashlib.sha256(canonical_json(dict(previous))).hexdigest()
