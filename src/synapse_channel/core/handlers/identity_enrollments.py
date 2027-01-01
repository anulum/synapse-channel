# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — handle the governed identity-key enrolment verbs
"""Handle ``identity_enroll`` and ``identity_revoke`` under a proven operator.

The order of gates and the pure policy live in
:mod:`synapse_channel.core.identity_enrollments`. These handlers collect the
observations the policy needs from the hub, write the durable audit before the
store changes, persist the hub-owned enrolment store, hand the new key set to
the hub (which swaps the effective trust bundle into the identity gate), and
answer the operator privately.

- An enrolled key is usable at the next registration, with no restart.
- Rotating or revoking another name's key detaches that name's live socket,
  which proved the superseded key. The same holds for a new key after the former
  one expired. An operator acting on its own key stays connected.
- The release connection of the name goes with the key in every case.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from synapse_channel.core.acl import IDENTITY_ENROLL, WOULD_ALLOW, Target, evaluate_access
from synapse_channel.core.finite_numbers import finite_float
from synapse_channel.core.handlers.requester_proof import requester_key_id
from synapse_channel.core.identity_enrollments import (
    ENROLLER_ROLE,
    EnrollmentRequest,
    authority_denial,
    decode_public_key,
    enrollment_denial,
    has_lapsed_key,
    revocation_denial,
    write_enrolled_keys,
)
from synapse_channel.core.identity_namespace import project_of
from synapse_channel.core.journal import EventKind, record_identity_enrollment
from synapse_channel.core.message_auth import EventSignatureKey
from synapse_channel.core.name_departure import Ending
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.verb_access import field_access
from synapse_channel.core.verb_registry import VerbSpec

if TYPE_CHECKING:
    from synapse_channel.core.handlers.identity_contexts import (
        IdentityEnrollmentsContext as IdentityEnrollmentsContext,
    )


logger = logging.getLogger("synapse.hub")

KEY_ROTATED_CLOSE_CODE = 4018
"""Close code sent to a live socket whose identity key an operator rotated or revoked."""

KEY_ENDED = Ending(KEY_ROTATED_CLOSE_CODE, "identity key rotated or revoked")
"""How the connections end that had proved a key which was rotated or revoked."""


@dataclass(frozen=True)
class _Authority:
    """What the hub observed about a requester before any request field is read."""

    enabled: bool
    requester_bound: bool
    acl_allowed: bool
    role_granted: bool
    namespace_allowed: bool
    rate_allowed: bool
    operator_key_id: str
    moment: float

    @property
    def authorised(self) -> bool:
        """Whether the requester passed every gate that proves who it is."""
        return self.enabled and self.requester_bound and self.acl_allowed and self.role_granted

    def denial(self) -> str:
        """Return the first failed authority gate, or ``""``."""
        return authority_denial(
            enabled=self.enabled,
            requester_bound=self.requester_bound,
            acl_allowed=self.acl_allowed,
            role_granted=self.role_granted,
            namespace_allowed=self.namespace_allowed,
            rate_allowed=self.rate_allowed,
        )


def _authority(
    hub: IdentityEnrollmentsContext, websocket: Any, sender: str, name: str
) -> _Authority:
    proven_key_id = requester_key_id(hub, websocket, sender)
    moment = hub.clock()
    return _Authority(
        enabled=(
            hub.identity_enrollment_path is not None
            and hub.journal is not None
            and hub.static_identity_trust is not None
        ),
        requester_bound=proven_key_id is not None,
        acl_allowed=_acl_allows(hub, sender, name),
        role_granted=hub.role_grants is not None
        and hub.role_grants.may_claim(sender, f"{project_of(sender)}/{ENROLLER_ROLE}"),
        namespace_allowed=project_of(name) in hub.identity_enrollment_namespaces,
        rate_allowed=hub.enrollment_rate.allows(sender, now=moment),
        operator_key_id=proven_key_id or "",
        moment=moment,
    )


def _follows_a_former_key(hub: IdentityEnrollmentsContext, request: EnrollmentRequest) -> bool:
    """Return whether the new key replaces one that the request names, or one that expired."""
    return bool(request.expected_key_id) or has_lapsed_key(
        hub.enrolled_identity_keys, request.name, now=time.time()
    )


async def handle_identity_enroll(
    hub: IdentityEnrollmentsContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Enrol, or rotate, one identity key after every governance gate passes."""
    expires_at = data.get("expires_at")
    request = EnrollmentRequest(
        requester=sender,
        name=str(data.get("name") or "").strip(),
        key_id=str(data.get("key_id") or "").strip(),
        public_key=decode_public_key(data.get("public_key")),
        reason=str(data.get("reason") or ""),
        expected_key_id=str(data.get("expected_key_id") or "").strip(),
        expires_at=expires_at,
    )
    authority = _authority(hub, websocket, sender, request.name)
    static = hub.static_identity_trust
    denial = enrollment_denial(
        request,
        enabled=authority.enabled,
        requester_bound=authority.requester_bound,
        acl_allowed=authority.acl_allowed,
        role_granted=authority.role_granted,
        namespace_allowed=authority.namespace_allowed,
        rate_allowed=authority.rate_allowed,
        static=static.keys if static is not None else {},
        enrolled=hub.enrolled_identity_keys,
        now=time.time(),
    )
    provenance: dict[str, Any] = {
        "action": "rotate" if request.expected_key_id else "enroll",
        "operator": sender,
        "operator_key_id": authority.operator_key_id,
        "name": request.name,
        "key_id": request.key_id,
        "public_key_sha256": (
            hashlib.sha256(request.public_key).hexdigest() if request.public_key else ""
        ),
        "expected_key_id": request.expected_key_id,
        "reason": request.reason.strip(),
    }
    result = _Result(MessageType.IDENTITY_ENROLL_RESULT, request.name, request.key_id)
    if denial:
        await _refuse(hub, websocket, sender, authority, provenance, result, denial)
        return
    updated = dict(hub.enrolled_identity_keys)
    if request.expected_key_id:
        updated[request.expected_key_id] = replace(updated[request.expected_key_id], revoked=True)
    updated[request.key_id] = EventSignatureKey(
        key_id=request.key_id,
        public_key=cast(bytes, request.public_key),  # validated by the policy
        senders=frozenset({request.name}),
        expires_at=finite_float(expires_at),
    )
    detail = (
        f"identity key for {request.name!r} rotated to {request.key_id!r}"
        if request.expected_key_id
        else f"identity key {request.key_id!r} enrolled for {request.name!r}"
    )
    await _apply(
        hub,
        websocket,
        sender,
        authority,
        provenance,
        result,
        updated,
        evict=_follows_a_former_key(hub, request),
        detail=detail,
    )


async def handle_identity_revoke(
    hub: IdentityEnrollmentsContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Revoke one enrolled identity key, without a replacement, after every gate passes."""
    name = str(data.get("name") or "").strip()
    key_id = str(data.get("key_id") or "").strip()
    reason = str(data.get("reason") or "")
    authority = _authority(hub, websocket, sender, name)
    static = hub.static_identity_trust
    denial = authority.denial() or revocation_denial(
        name=name,
        key_id=key_id,
        reason=reason,
        static=static.keys if static is not None else {},
        enrolled=hub.enrolled_identity_keys,
    )
    provenance: dict[str, Any] = {
        "action": "revoke",
        "operator": sender,
        "operator_key_id": authority.operator_key_id,
        "name": name,
        "key_id": key_id,
        "reason": reason.strip(),
    }
    result = _Result(MessageType.IDENTITY_REVOKE_RESULT, name, key_id)
    if denial:
        await _refuse(hub, websocket, sender, authority, provenance, result, denial)
        return
    updated = dict(hub.enrolled_identity_keys)
    updated[key_id] = replace(updated[key_id], revoked=True)
    await _apply(
        hub,
        websocket,
        sender,
        authority,
        provenance,
        result,
        updated,
        evict=True,
        detail=f"identity key {key_id!r} for {name!r} revoked",
    )


@dataclass(frozen=True)
class _Result:
    """The private verdict frame a request is answered with."""

    msg_type: str
    name: str
    key_id: str


async def _refuse(
    hub: IdentityEnrollmentsContext,
    websocket: Any,
    sender: str,
    authority: _Authority,
    provenance: dict[str, Any],
    result: _Result,
    denial: str,
) -> None:
    logger.warning(
        "identity %s denied operator=%s name=%s key_id=%s detail=%s",
        provenance["action"],
        sender,
        result.name,
        result.key_id,
        denial,
    )
    audit_seq = None
    if authority.authorised:
        # Only an authorised operator's refusals are journalled, so an unproven
        # socket cannot fill the durable audit trail.
        audit_seq = record_identity_enrollment(
            cast(EventStore, hub.journal),
            {**provenance, "status": "denied", "applied": False, "detail": denial},
        )
    await _send_result(hub, websocket, sender, result, False, denial, audit_seq)


async def _apply(
    hub: IdentityEnrollmentsContext,
    websocket: Any,
    sender: str,
    authority: _Authority,
    provenance: dict[str, Any],
    result: _Result,
    updated: dict[str, EventSignatureKey],
    *,
    evict: bool,
    detail: str,
) -> None:
    """Apply an approved change, keeping storage diagnostics out of verdicts and audits."""
    journal = cast(EventStore, hub.journal)  # availability is part of the authority
    approved_seq = record_identity_enrollment(
        journal, {**provenance, "status": "approved", "applied": False}
    )
    try:
        write_enrolled_keys(cast(Path, hub.identity_enrollment_path), updated)
    except OSError:
        logger.exception("Identity enrolment persistence failed")
        failure = "could not persist the enrolment store"
        record_identity_enrollment(
            journal,
            {
                **provenance,
                "status": "not_applied",
                "applied": False,
                "approved_seq": approved_seq,
                "detail": failure,
            },
        )
        await _send_result(hub, websocket, sender, result, False, failure, approved_seq)
        return
    hub.replace_enrolled_identity_keys(updated)
    hub.enrollment_rate.record(sender, now=authority.moment)
    # An operator acting on its own key keeps its own connection.
    evicted = (
        hub.clients.revoke_seat(result.name, keep=result.name == sender, ending=KEY_ENDED)
        if evict
        else ()
    )
    try:
        applied_seq = record_identity_enrollment(
            journal,
            {
                **provenance,
                "status": "applied",
                "applied": True,
                "approved_seq": approved_seq,
                "evicted_live_socket": bool(evicted),
            },
        )
    finally:
        # The hub drops its frames from now on, so it ends even when the row was refused.
        for connection in evicted:
            await hub.clients.close_socket(connection, code=KEY_ENDED.code, reason=KEY_ENDED.reason)
    logger.warning(
        "identity %s applied operator=%s name=%s key_id=%s audit_seq=%d",
        provenance["action"],
        sender,
        result.name,
        result.key_id,
        applied_seq,
    )
    await _send_result(hub, websocket, sender, result, True, detail, applied_seq)
    await _settle_applied(hub, sender, provenance, result, applied_seq)


async def _settle_applied(
    hub: IdentityEnrollmentsContext,
    sender: str,
    provenance: dict[str, Any],
    result: _Result,
    applied_seq: int,
) -> None:
    """Close connections whose key the applied change retired, then announce it.

    Runs after the requester has its result, so a requester that rotated or
    revoked its own key learns the outcome before its connection is closed.
    """
    await hub.recheck_frame_signers()
    await hub.broadcast(
        hub.system(
            f"Identity key change ({provenance['action']}) for {result.name!r} by operator "
            f"{sender!r}.",
            msg_type=MessageType.SYSTEM,
            event_kind=EventKind.IDENTITY_ENROLLMENT,
            action=provenance["action"],
            operator=sender,
            name=result.name,
            key_id=result.key_id,
            audit_seq=applied_seq,
        )
    )


def _acl_allows(hub: IdentityEnrollmentsContext, sender: str, name: str) -> bool:
    """Return whether the always-on enrolment grant authorises this exact name."""
    if hub.acl_policy is None:
        return False
    decision = evaluate_access(
        subject=sender,
        project=project_of(sender),
        permission=IDENTITY_ENROLL,
        target=Target("agent", name),
        policy=hub.acl_policy,
    )
    return decision.decision == WOULD_ALLOW


async def _send_result(
    hub: IdentityEnrollmentsContext,
    websocket: Any,
    sender: str,
    result: _Result,
    applied: bool,
    detail: str,
    audit_seq: int | None,
) -> None:
    """Send one private typed verdict to the requesting operator."""
    await hub.send_json(
        websocket,
        hub.system(
            detail,
            msg_type=result.msg_type,
            target=sender,
            name=result.name,
            key_id=result.key_id,
            applied=applied,
            audit_seq=audit_seq,
        ),
    )


VERB_SPECS = (
    VerbSpec(
        request_types=(MessageType.IDENTITY_ENROLL,),
        handler=handle_identity_enroll,
        reply_types=(
            MessageType.IDENTITY_ENROLL_RESULT,
            MessageType.SYSTEM,
        ),
        mutates=True,
        replay_protected=False,
        mutation_guarded=True,
        accesses=field_access(IDENTITY_ENROLL, "agent", "name"),
        event_kinds=(EventKind.IDENTITY_ENROLLMENT,),
        minimum_wire_version=1,
        commands=(),
    ),
    VerbSpec(
        request_types=(MessageType.IDENTITY_REVOKE,),
        handler=handle_identity_revoke,
        reply_types=(
            MessageType.IDENTITY_REVOKE_RESULT,
            MessageType.SYSTEM,
        ),
        mutates=True,
        replay_protected=False,
        mutation_guarded=True,
        accesses=field_access(IDENTITY_ENROLL, "agent", "name"),
        event_kinds=(EventKind.IDENTITY_ENROLLMENT,),
        minimum_wire_version=1,
        commands=(),
    ),
)
