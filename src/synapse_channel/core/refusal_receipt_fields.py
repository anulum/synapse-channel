# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — content-minimised refusal receipt fields
"""Derive fixed digests and closed reasons from durable refusal events."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import cast

from synapse_channel.core.member_text import MemberText
from synapse_channel.core.owned_work import is_digest

UNCLASSIFIED = "unclassified"
_MEMBER_FIELDS = {"task_id", "paths", "worktree", "namespace"}


class ClaimSetRefusalCode(MemberText, StrEnum):
    """Closed reason codes supplied by the claim-set writer."""

    INVALID_ATTEMPT = "invalid_attempt"
    INVALID_MEMBERS = "invalid_members"
    MIXED_OWNERS = "mixed_owners"
    REMOTE_OWNER = "remote_owner"
    DUPLICATE_TASK = "duplicate_task"
    OVERLAPPING_PATHS = "overlapping_paths"
    CLAIM_QUOTA = "claim_quota"
    TASK_HELD = "task_held"
    SCOPE_CONFLICT = "scope_conflict"
    CLAIM_REFUSED = "claim_refused"


def _canonical_digest(value: object) -> str:
    """Hash compact, key-sorted JSON with ASCII escaping."""
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def claim_set_digests(members: Sequence[Mapping[str, object]]) -> tuple[list[str], str]:
    """Hash each member and hash the sorted list, retaining duplicate digests.

    Parameters
    ----------
    members : Sequence[Mapping[str, object]]
        Normalised task, paths, worktree and namespace fields per parsed member.

    Returns
    -------
    tuple[list[str], str]
        The sorted member digests and an order-independent scope digest.
    """
    digests = sorted(_canonical_digest(member) for member in members)
    return digests, _canonical_digest(digests)


def allow_reason(value: object, choices: frozenset[str]) -> str:
    """Return a canonical reason code or the fixed unclassified value.

    Parameters
    ----------
    value : object
        Candidate code from a durable event.
    choices : frozenset[str]
        Closed code vocabulary specific to this event kind.

    Returns
    -------
    str
        A known code or the fixed fallback.
    """
    return value if isinstance(value, str) and value in choices else UNCLASSIFIED


def _legacy_member(value: object) -> bool:
    """Check the journal shape written before claim-set digests were recorded."""
    return (
        isinstance(value, dict)
        and value.keys() == _MEMBER_FIELDS
        and all(isinstance(value[key], str) for key in ("task_id", "worktree", "namespace"))
        and isinstance(value["paths"], list)
        and all(isinstance(path, str) for path in value["paths"])
    )


def _claim_digests(payload: Mapping[str, object]) -> tuple[list[str], str] | None:
    """Validate explicit digests, or derive them from historical parsed members."""
    if "member_sha256s" in payload or "scope_sha256" in payload:
        raw, scope = payload.get("member_sha256s"), payload.get("scope_sha256")
        if (
            not isinstance(raw, list)
            or not all(is_digest(member) for member in raw)
            or raw != sorted(raw)
            or scope != (digest := _canonical_digest(raw))
        ):
            return None
        return cast("list[str]", raw), digest
    members = payload.get("members")
    if not isinstance(members, list) or not all(_legacy_member(member) for member in members):
        return None
    return claim_set_digests(members)


_CLAIM_REASONS = frozenset(code.value for code in ClaimSetRefusalCode)


def claim_set_receipt_fields(payload: Mapping[str, object]) -> dict[str, object]:
    """Return only a claim-set receipt's fixed code and available digests.

    Parameters
    ----------
    payload : Mapping[str, object]
        Current or historical durable claim-set denial.

    Returns
    -------
    dict[str, object]
        The allowlisted fields, with no caller-facing refusal text.
    """
    result: dict[str, object] = {
        "reason_code": allow_reason(payload.get("reason_code"), _CLAIM_REASONS)
    }
    digests = _claim_digests(payload)
    if digests is not None:
        result["member_sha256s"], result["scope_sha256"] = digests
    return result


def refusal_identifier_digest(value: object) -> str:
    """Return the SHA-256 of a non-empty UTF-8 identifier, or an empty string.

    Parameters
    ----------
    value : object
        Identifier read from a durable event.

    Returns
    -------
    str
        Digest of valid UTF-8 input. An absent or unencodable identifier has no digest.
    """
    if not isinstance(value, str) or not value:
        return ""
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        return ""
    return hashlib.sha256(encoded).hexdigest()
