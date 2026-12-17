# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — an atomic claim set, granted whole or refused whole
"""Grant a set of claims in one step, or refuse the set before any lease is written.

The set is bounded to 64 members. An empty set, a repeated task, two members
whose paths overlap, and members that resolve to different owning hubs are
refused with nothing held. A granted set is one journal row. Replay restores
every member from that row.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from synapse_channel.core.identity_namespace import project_of
from synapse_channel.core.journal import EventKind
from synapse_channel.core.namespace_ownership import NamespaceOwnership
from synapse_channel.core.path_identity import claim_scopes_conflict
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.refusal_receipt_fields import ClaimSetRefusalCode, claim_set_digests
from synapse_channel.core.scoping import DEFAULT_WORKTREE, normalize_paths
from synapse_channel.core.state import SynapseState
from synapse_channel.core.state_scopes import find_scope_conflict

CLAIM_SET_LIMIT = 64
"""Most members one claim set may name."""

_ATTEMPT = re.compile(r"^[0-9a-f]{32}$")
_GUARD = threading.Lock()
_LOCKS: dict[int, threading.Lock] = {}


@dataclass(frozen=True)
class ClaimSetMember:
    """One member of a claim set, after its paths are normalised.

    Attributes
    ----------
    task_id : str
        Task the member leases.
    paths : tuple[str, ...]
        Normalised declared paths. Empty covers the worktree.
    worktree : str
        Worktree label. Different worktrees do not contend.
    note : str
        Note stored on the lease.
    namespace : str
        Namespace used to resolve the owning hub.
    ttl_seconds : float | None
        Requested lease duration. ``None`` uses the state's default.
    """

    task_id: str
    paths: tuple[str, ...]
    worktree: str
    note: str
    namespace: str
    ttl_seconds: float | None


@dataclass(frozen=True)
class ClaimSetDecision:
    """The whole-set outcome of one ``grant_claim_set`` call.

    Attributes
    ----------
    granted : bool
        Whether every member is now held.
    reason : str
        Empty when granted, otherwise the refusal.
    task_ids : tuple[str, ...]
        The task ids the request named, in order.
    """

    granted: bool
    reason: str
    task_ids: tuple[str, ...]


@dataclass(frozen=True)
class _Refusal:
    """The stable audit code and existing caller-facing claim-set refusal."""

    code: ClaimSetRefusalCode
    message: str


def grant_claim_set(
    state: SynapseState,
    claimant: str,
    members: object,
    *,
    attempt_id: str,
    ownership: NamespaceOwnership | None = None,
    journal: EventStore | None = None,
    now: float | None = None,
) -> ClaimSetDecision:
    """Grant every member or refuse the set before any lease is written.

    Parameters
    ----------
    state : SynapseState
        Lease registry the set mutates only after every check has passed.
    claimant : str
        Agent the leases are granted under.
    members : object
        The requested member objects. Anything other than a list is refused.
    attempt_id : str
        32 lower-case hexadecimal characters naming this attempt.
    ownership : NamespaceOwnership | None, default=None
        When set, every member must resolve to the same owning hub, and that
        hub must be the local one.
    journal : EventStore | None, default=None
        When set, one ``claim_set_granted`` or ``claim_set_denied`` row is
        appended. A refusal writes no claim row.
    now : float | None, default=None
        Clock used for expiry, in seconds.

    Returns
    -------
    ClaimSetDecision
        The whole-set outcome.
    """
    with _lock(state):
        parsed, reason = _prepare(state, claimant, members, attempt_id, ownership, now)
        task_ids = tuple(member.task_id for member in parsed)
        if reason is not None:
            _journal_denial(journal, claimant, attempt_id, parsed, reason)
            return ClaimSetDecision(False, reason.message, task_ids)
        granted = _apply(state, claimant, parsed, now)
        if granted is not None:
            _journal_denial(
                journal,
                claimant,
                attempt_id,
                parsed,
                _Refusal(ClaimSetRefusalCode.CLAIM_REFUSED, granted),
            )
            return ClaimSetDecision(False, granted, task_ids)
        _journal_grant(journal, state, claimant, attempt_id, parsed)
        return ClaimSetDecision(True, "", task_ids)


def _lock(state: SynapseState) -> threading.Lock:
    """Return the lock that serialises claim sets on one registry."""
    with _GUARD:
        lock = _LOCKS.get(id(state))
        if lock is None:
            lock = threading.Lock()
            _LOCKS[id(state)] = lock
        return lock


def _prepare(
    state: SynapseState,
    claimant: str,
    members: object,
    attempt_id: str,
    ownership: NamespaceOwnership | None,
    now: float | None,
) -> tuple[tuple[ClaimSetMember, ...], _Refusal | None]:
    """Return the parsed set, or a refusal that has not touched ``state``."""
    if not isinstance(attempt_id, str) or _ATTEMPT.fullmatch(attempt_id) is None:
        return (), _Refusal(
            ClaimSetRefusalCode.INVALID_ATTEMPT, "attempt_id must be 32 hexadecimal characters"
        )
    parsed, shape = _shape(state, claimant, members)
    if shape is not None:
        return parsed, _Refusal(ClaimSetRefusalCode.INVALID_MEMBERS, shape)
    owners = _owners(claimant, parsed, ownership)
    if owners is not None:
        return parsed, owners
    inside = _inside(parsed)
    if inside is not None:
        return parsed, inside
    ts = time.time() if now is None else float(now)
    state.heartbeat(claimant, ts)
    return parsed, _against_state(state, claimant, parsed, ts)


def _shape(
    state: SynapseState, claimant: str, members: object
) -> tuple[tuple[ClaimSetMember, ...], str | None]:
    """Parse the member list. A bad shape names no leases."""
    if not isinstance(members, list):
        return (), "claim set must be a list"
    if not members:
        return (), "empty claim set"
    if len(members) > CLAIM_SET_LIMIT:
        return (), "claim set exceeds 64 members"
    parsed: list[ClaimSetMember] = []
    for raw in members:
        member, reason = _member(state, claimant, raw)
        if reason is not None or member is None:
            return tuple(parsed), reason or "claim set member must be an object"
        parsed.append(member)
    return tuple(parsed), None


def _member(
    state: SynapseState, claimant: str, raw: object
) -> tuple[ClaimSetMember | None, str | None]:
    """Parse one member object."""
    if not isinstance(raw, dict):
        return None, "claim set member must be an object"
    task_id = str(raw.get("task_id") or "").strip()
    if not task_id:
        return None, "Task ID is required."
    raw_paths = raw.get("paths")
    paths = [str(path) for path in raw_paths] if isinstance(raw_paths, list) else []
    namespace = str(raw.get("namespace") or project_of(task_id) or project_of(claimant))
    ttl = raw.get("ttl_seconds")
    ttl_seconds: float | None = None
    if isinstance(ttl, int | float) and not isinstance(ttl, bool):
        ttl_seconds = float(ttl)
    return (
        ClaimSetMember(
            task_id=task_id,
            paths=normalize_paths(paths, state.max_paths_per_claim),
            worktree=str(raw.get("worktree") or DEFAULT_WORKTREE),
            note=str(raw.get("note") or ""),
            namespace=namespace,
            ttl_seconds=ttl_seconds,
        ),
        None,
    )


def _owners(
    claimant: str, members: Sequence[ClaimSetMember], ownership: NamespaceOwnership | None
) -> _Refusal | None:
    """Refuse a set that does not resolve to this hub alone."""
    if ownership is None:
        return None
    keys: set[str] = set()
    local = True
    for member in members:
        namespace = member.namespace or project_of(claimant)
        decision = ownership.resolve(namespace)
        keys.add(decision.owner_hub_id or decision.outcome.value)
        local = local and decision.grants_locally
    if len(keys) != 1:
        return _Refusal(ClaimSetRefusalCode.MIXED_OWNERS, "mixed_owner_claim_set")
    if not local:
        return _Refusal(ClaimSetRefusalCode.REMOTE_OWNER, "this hub does not own the claim set")
    return None


def _inside(members: Sequence[ClaimSetMember]) -> _Refusal | None:
    """Refuse a repeated task or two members whose paths overlap."""
    seen: set[str] = set()
    for index, member in enumerate(members):
        if member.task_id in seen:
            return _Refusal(ClaimSetRefusalCode.DUPLICATE_TASK, "duplicate task_id")
        seen.add(member.task_id)
        if _overlaps_earlier(member, members[:index]):
            return _Refusal(ClaimSetRefusalCode.OVERLAPPING_PATHS, "overlapping paths")
    return None


def _overlaps_earlier(member: ClaimSetMember, earlier: Sequence[ClaimSetMember]) -> bool:
    """Return whether ``member`` contends with a member already accepted."""
    for other in earlier:
        if claim_scopes_conflict(
            member.worktree, member.paths, None, other.worktree, other.paths, None
        ):
            return True
    return False


def _against_state(
    state: SynapseState, claimant: str, members: Sequence[ClaimSetMember], now: float
) -> _Refusal | None:
    """Refuse a set that today's single-claim rules would not grant whole."""
    live = {
        claim.task_id
        for claim in state.claims.values()
        if claim.owner == claimant and claim.lease_expires_at > now
    }
    added = sum(1 for member in members if member.task_id not in live)
    if len(live) + added > state.max_claims_per_agent:
        return _Refusal(
            ClaimSetRefusalCode.CLAIM_QUOTA,
            f"Agent {claimant} principal claim quota holds the maximum "
            f"{state.max_claims_per_agent} claims.",
        )
    for member in members:
        held = state.claims.get(member.task_id)
        if held is not None and held.owner != claimant and held.lease_expires_at > now:
            return _Refusal(
                ClaimSetRefusalCode.TASK_HELD,
                f"Task '{member.task_id}' is already claimed by {held.owner}.",
            )
        conflict = find_scope_conflict(
            state.claims,
            task=member.task_id,
            agent=claimant,
            worktree=member.worktree,
            paths=member.paths,
        )
        if conflict is not None:
            other_id, other_owner = conflict
            return _Refusal(
                ClaimSetRefusalCode.SCOPE_CONFLICT,
                f"Task '{member.task_id}' file scope conflicts with "
                f"'{other_id}' held by {other_owner}.",
            )
    return None


def _apply(
    state: SynapseState, claimant: str, members: Sequence[ClaimSetMember], now: float | None
) -> str | None:
    """Write every member. On an unexpected refusal, drop only the new leases."""
    before = set(state.claims)
    for member in members:
        ok, message = state.claim(
            claimant,
            member.task_id,
            note=member.note,
            ttl_seconds=member.ttl_seconds,
            now=now,
            worktree=member.worktree,
            paths=member.paths,
        )
        if not ok:
            _drop_new(state, claimant, before, members)
            return message
    return None


def _drop_new(
    state: SynapseState,
    claimant: str,
    before: set[str],
    members: Sequence[ClaimSetMember],
) -> None:
    """Release leases this set added, leaving leases that already existed."""
    for member in members:
        if member.task_id not in before and member.task_id in state.claims:
            state.release(claimant, member.task_id)


def _journal_denial(
    journal: EventStore | None,
    claimant: str,
    attempt_id: str,
    members: Sequence[ClaimSetMember],
    reason: _Refusal,
) -> None:
    """Journal the parsed members and their content-minimised receipt fields."""
    if journal is None:
        return
    requested = [_requested(member) for member in members]
    member_digests, scope = claim_set_digests(requested)
    journal.append(
        EventKind.CLAIM_SET_DENIED,
        {
            "attempt_id": attempt_id,
            "claimant": claimant,
            "reason": reason.message,
            "members": requested,
            "member_sha256s": member_digests,
            "scope_sha256": scope,
            "reason_code": reason.code.value,
        },
        durable=True,
    )


def _journal_grant(
    journal: EventStore | None,
    state: SynapseState,
    claimant: str,
    attempt_id: str,
    members: Sequence[ClaimSetMember],
) -> None:
    """Append one grant row whose members are full claim snapshots."""
    if journal is None:
        return
    snapshots: list[dict[str, Any]] = []
    for member in members:
        claim = state.claims[member.task_id]
        snapshots.append(claim.as_persisted_dict())
    journal.append(
        EventKind.CLAIM_SET_GRANTED,
        {"attempt_id": attempt_id, "claimant": claimant, "members": snapshots},
        durable=True,
    )


def _requested(member: ClaimSetMember) -> dict[str, Any]:
    """Return the fields a denial names for one member."""
    return {
        "task_id": member.task_id,
        "paths": list(member.paths),
        "worktree": member.worktree,
        "namespace": member.namespace,
    }
