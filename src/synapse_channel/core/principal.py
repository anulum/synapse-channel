# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — stateless principal composition envelope (synapse.principal.v1)
"""Stateless ``synapse.principal.v1`` composition envelope and Core trust verifier.

``synapse.principal.v1`` composes references to Core's authenticated identity
trust bundle without introducing any new database table or second identity store.
An envelope is strictly a **claim**, never a bearer credential: it authorizes
nothing on its own and is accepted only when carried inside a container signed
by its subject (or final delegate) or received on a transport connection Core
has bound to that subject, optionally pinned to one ``(operation_id, attempt_id)``.

Identity-only Wave 1 uses (``capability_refs=()``, ``delegation_chain=()``) and
structural/cryptographic verification of signed ``delegation_chain`` links work
directly against Core's :class:`~synapse_channel.core.message_auth.EventSignatureTrustBundle`
and :mod:`~synapse_channel.core.signature_suite`. ``actor_kind`` in the envelope
is informative only until Core's trust bundle carries an operator-attested
attribute; human-gated checks require membership in a separate operator-attested
human trust bundle.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal, TypeGuard

from synapse_channel.core.aef_canonical import (
    IJSON_MAX_INTEGER,
    AefCanonicalizationError,
    canonical_json,
    canonicalize_json,
)
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.message_auth import EventSignatureKey, EventSignatureTrustBundle
from synapse_channel.core.signature_suite import (
    SUITE_ED25519,
    SUITE_HYBRID,
    SignatureSuiteError,
    SuiteKey,
    b64,
    unb64,
    verify,
)

PRINCIPAL_CONTRACT: Final[Literal["synapse.principal.v1"]] = "synapse.principal.v1"
"""Fixed contract identifier for stateless principal composition envelopes."""

DELEGATION_DOMAIN: Final[str] = "synapse.principal.delegation.v1"
"""Signature domain separating delegation link attestations from all other domains."""

ActorKind = Literal["human_operator", "agent_seat", "service_component"]
CnfKind = Literal["x5t#S256", "tls-exporter"]
PrincipalSuite = Literal["ed25519", "ed25519+ml-dsa-65/v1"]

ACTOR_KINDS: frozenset[str] = frozenset({"human_operator", "agent_seat", "service_component"})
CNF_KINDS: frozenset[str] = frozenset({"x5t#S256", "tls-exporter"})

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_KNOWN_ENVELOPE_FIELDS: frozenset[str] = frozenset(
    {
        "contract",
        "critical",
        "actor_kind",
        "subject",
        "tenant_id",
        "suite",
        "key_id",
        "public_key_sha256",
        "cnf",
        "capability_refs",
        "policy_generation",
        "intent_sha256",
        "issued_at_ms",
        "expires_at_ms",
        "delegation_chain",
        "adapter_ref",
    }
)

__all__ = [
    "ACTOR_KINDS",
    "CNF_KINDS",
    "DELEGATION_DOMAIN",
    "PRINCIPAL_CONTRACT",
    "ActorKind",
    "AttemptBinding",
    "CapabilityRef",
    "CnfKind",
    "DelegationLink",
    "PrincipalEnvelope",
    "PrincipalError",
    "PrincipalSuite",
    "SenderConstraint",
    "VerifiedPrincipal",
    "parse_principal_envelope",
    "public_key_digest",
    "sign_delegation_link",
    "verify_principal_claim",
]


class PrincipalError(SynapseError, ValueError):
    """Raised when a ``synapse.principal.v1`` envelope is malformed or refused."""

    code = "principal"

    def __init__(self, reason: str, message: str) -> None:
        """Bind a stable machine-readable refusal ``reason`` and human ``message``."""
        self.reason = reason
        super().__init__(f"{reason}: {message}")


def _is_ijson_nonneg_int(value: object) -> TypeGuard[int]:
    return type(value) is int and 0 <= value <= IJSON_MAX_INTEGER


def _require_non_empty_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise PrincipalError(
            "invalid_principal_envelope",
            f"field {field!r} must be a non-empty string without NUL bytes",
        )
    return value


def _require_hex64(value: object, field: str) -> str:
    if not isinstance(value, str) or not _HEX64_RE.fullmatch(value):
        raise PrincipalError(
            "invalid_principal_envelope",
            f"field {field!r} must be a 64-character lowercase hexadecimal digest",
        )
    return value


def _require_actor_kind(value: object) -> ActorKind:
    if value == "human_operator":
        return "human_operator"
    if value == "agent_seat":
        return "agent_seat"
    if value == "service_component":
        return "service_component"
    raise PrincipalError(
        "invalid_principal_envelope",
        f"unsupported actor_kind {value!r}",
    )


def _require_suite(value: object) -> PrincipalSuite:
    if value == SUITE_ED25519:
        return "ed25519"
    if value == SUITE_HYBRID:
        return "ed25519+ml-dsa-65/v1"
    raise PrincipalError(
        "invalid_principal_envelope",
        f"unsupported signature suite {value!r}",
    )


def _require_cnf_kind(value: object) -> CnfKind:
    if value == "x5t#S256":
        return "x5t#S256"
    if value == "tls-exporter":
        return "tls-exporter"
    raise PrincipalError(
        "unsupported_cnf_kind",
        f"unsupported sender constraint kind {value!r}",
    )


def public_key_digest(raw_public_key: bytes) -> str:
    """Return the lowercase SHA-256 hex digest of raw public key bytes."""
    return hashlib.sha256(raw_public_key).hexdigest()


@dataclass(frozen=True)
class SenderConstraint:
    """Typed sender-constraint binding carried in ``synapse.principal.v1``."""

    kind: CnfKind
    value: str

    def __post_init__(self) -> None:
        """Validate constraint kind and 64-hex digest value."""
        _require_cnf_kind(self.kind)
        _require_hex64(self.value, "cnf.value")

    def to_dict(self) -> dict[str, str]:
        """Serialise into canonical wire representation."""
        return {"kind": self.kind, "value": self.value}


@dataclass(frozen=True)
class CapabilityRef:
    """Content-addressed reference to an external capability grant record."""

    grant_id: str
    record_sha256: str

    def __post_init__(self) -> None:
        """Validate non-empty grant identifier and SHA-256 digest."""
        _require_non_empty_text(self.grant_id, "capability_refs[].grant_id")
        _require_hex64(self.record_sha256, "capability_refs[].record_sha256")

    def to_dict(self) -> dict[str, str]:
        """Serialise into canonical wire representation."""
        return {"grant_id": self.grant_id, "record_sha256": self.record_sha256}


@dataclass(frozen=True)
class DelegationLink:
    """One signed hop inside ``PrincipalEnvelope.delegation_chain``."""

    delegator_subject: str
    delegator_suite: PrincipalSuite
    delegator_key_id: str
    delegator_public_key_sha256: str
    delegate_subject: str
    delegate_key_id: str
    capability_refs: tuple[CapabilityRef, ...]
    intent_sha256: str | None
    max_remaining_hops: int
    issued_at_ms: int
    expires_at_ms: int
    signature: str

    def __post_init__(self) -> None:
        """Validate all delegation hop fields and bounds."""
        _require_non_empty_text(self.delegator_subject, "delegator_subject")
        _require_suite(self.delegator_suite)
        _require_non_empty_text(self.delegator_key_id, "delegator_key_id")
        _require_hex64(self.delegator_public_key_sha256, "delegator_public_key_sha256")
        _require_non_empty_text(self.delegate_subject, "delegate_subject")
        _require_non_empty_text(self.delegate_key_id, "delegate_key_id")
        if self.intent_sha256 is not None:
            _require_hex64(self.intent_sha256, "delegation_chain[].intent_sha256")
        if not _is_ijson_nonneg_int(self.max_remaining_hops):
            raise PrincipalError(
                "invalid_principal_envelope",
                "delegation max_remaining_hops must be a non-negative integer",
            )
        if not _is_ijson_nonneg_int(self.issued_at_ms) or not _is_ijson_nonneg_int(
            self.expires_at_ms
        ):
            raise PrincipalError(
                "invalid_principal_envelope",
                "delegation timestamps must be non-negative I-JSON integers",
            )
        if self.expires_at_ms != 0 and self.expires_at_ms < self.issued_at_ms:
            raise PrincipalError(
                "invalid_principal_envelope",
                "delegation expires_at_ms must be >= issued_at_ms",
            )
        _require_non_empty_text(self.signature, "delegation_chain[].signature")

    def signing_body(self) -> dict[str, object]:
        """Return the unsigned canonical payload signed by ``delegator_key_id``."""
        return {
            "delegator_subject": self.delegator_subject,
            "delegator_suite": self.delegator_suite,
            "delegator_key_id": self.delegator_key_id,
            "delegator_public_key_sha256": self.delegator_public_key_sha256,
            "delegate_subject": self.delegate_subject,
            "delegate_key_id": self.delegate_key_id,
            "capability_refs": [ref.to_dict() for ref in self.capability_refs],
            "intent_sha256": self.intent_sha256,
            "max_remaining_hops": self.max_remaining_hops,
            "issued_at_ms": self.issued_at_ms,
            "expires_at_ms": self.expires_at_ms,
        }

    def signing_bytes(self) -> bytes:
        """Return AEF canonical JSON bytes covered by ``signature``."""
        return canonical_json(self.signing_body())

    def to_dict(self) -> dict[str, object]:
        """Serialise into canonical wire representation."""
        body = self.signing_body()
        body["signature"] = self.signature
        return body


def sign_delegation_link(
    key: SuiteKey,
    *,
    delegator_subject: str,
    delegator_key_id: str,
    delegate_subject: str,
    delegate_key_id: str,
    issued_at_ms: int,
    expires_at_ms: int,
    max_remaining_hops: int = 0,
    capability_refs: tuple[CapabilityRef, ...] = (),
    intent_sha256: str | None = None,
) -> DelegationLink:
    """Create and sign one :class:`DelegationLink` under ``DELEGATION_DOMAIN``."""
    suite = _require_suite(key.suite)
    pub_sha256 = public_key_digest(key.public_bytes())
    unsigned = DelegationLink(
        delegator_subject=delegator_subject,
        delegator_suite=suite,
        delegator_key_id=delegator_key_id,
        delegator_public_key_sha256=pub_sha256,
        delegate_subject=delegate_subject,
        delegate_key_id=delegate_key_id,
        capability_refs=capability_refs,
        intent_sha256=intent_sha256,
        max_remaining_hops=max_remaining_hops,
        issued_at_ms=issued_at_ms,
        expires_at_ms=expires_at_ms,
        signature="pending",
    )
    signature = b64(key.sign(DELEGATION_DOMAIN, unsigned.signing_bytes()))
    return DelegationLink(
        delegator_subject=unsigned.delegator_subject,
        delegator_suite=unsigned.delegator_suite,
        delegator_key_id=unsigned.delegator_key_id,
        delegator_public_key_sha256=unsigned.delegator_public_key_sha256,
        delegate_subject=unsigned.delegate_subject,
        delegate_key_id=unsigned.delegate_key_id,
        capability_refs=unsigned.capability_refs,
        intent_sha256=unsigned.intent_sha256,
        max_remaining_hops=unsigned.max_remaining_hops,
        issued_at_ms=unsigned.issued_at_ms,
        expires_at_ms=unsigned.expires_at_ms,
        signature=signature,
    )


@dataclass(frozen=True)
class AttemptBinding:
    """Operation and attempt coordinates binding a principal claim to one use."""

    operation_id: str
    attempt_id: str

    def __post_init__(self) -> None:
        """Validate non-empty operation and attempt identifiers."""
        _require_non_empty_text(self.operation_id, "operation_id")
        _require_non_empty_text(self.attempt_id, "attempt_id")


@dataclass(frozen=True)
class PrincipalEnvelope:
    """Stateless ``synapse.principal.v1`` reference object."""

    actor_kind: ActorKind
    subject: str
    tenant_id: str
    suite: PrincipalSuite
    key_id: str
    public_key_sha256: str
    issued_at_ms: int
    expires_at_ms: int
    cnf: SenderConstraint | None = None
    capability_refs: tuple[CapabilityRef, ...] = ()
    policy_generation: int | None = None
    intent_sha256: str | None = None
    delegation_chain: tuple[DelegationLink, ...] = ()
    adapter_ref: str | None = None
    critical: tuple[str, ...] = ()
    contract: Literal["synapse.principal.v1"] = PRINCIPAL_CONTRACT

    def __post_init__(self) -> None:
        """Validate every wire field and structural bound fail-closed."""
        if self.contract != PRINCIPAL_CONTRACT:
            raise PrincipalError(
                "invalid_principal_envelope",
                f"expected contract {PRINCIPAL_CONTRACT!r}, got {self.contract!r}",
            )
        _require_actor_kind(self.actor_kind)
        _require_non_empty_text(self.subject, "subject")
        if not isinstance(self.tenant_id, str) or "\x00" in self.tenant_id:
            raise PrincipalError(
                "invalid_principal_envelope",
                "tenant_id must be a string without NUL bytes",
            )
        _require_suite(self.suite)
        _require_non_empty_text(self.key_id, "key_id")
        _require_hex64(self.public_key_sha256, "public_key_sha256")
        if not _is_ijson_nonneg_int(self.issued_at_ms) or not _is_ijson_nonneg_int(
            self.expires_at_ms
        ):
            raise PrincipalError(
                "invalid_principal_envelope",
                "issued_at_ms and expires_at_ms must be non-negative I-JSON integers",
            )
        if self.expires_at_ms != 0 and self.expires_at_ms < self.issued_at_ms:
            raise PrincipalError(
                "invalid_principal_envelope",
                "expires_at_ms must be >= issued_at_ms",
            )
        if self.policy_generation is not None and (
            not _is_ijson_nonneg_int(self.policy_generation) or self.policy_generation < 1
        ):
            raise PrincipalError(
                "invalid_principal_envelope",
                "policy_generation must be an integer >= 1",
            )
        if self.intent_sha256 is not None:
            _require_hex64(self.intent_sha256, "intent_sha256")
        if self.adapter_ref is not None:
            _require_non_empty_text(self.adapter_ref, "adapter_ref")
        for item in self.critical:
            _require_non_empty_text(item, "critical[]")

    def to_dict(self) -> dict[str, object]:
        """Serialise into canonical ``synapse.principal.v1`` mapping form."""
        doc: dict[str, object] = {
            "contract": self.contract,
            "actor_kind": self.actor_kind,
            "subject": self.subject,
            "tenant_id": self.tenant_id,
            "suite": self.suite,
            "key_id": self.key_id,
            "public_key_sha256": self.public_key_sha256,
            "cnf": None if self.cnf is None else self.cnf.to_dict(),
            "capability_refs": [ref.to_dict() for ref in self.capability_refs],
            "policy_generation": self.policy_generation,
            "intent_sha256": self.intent_sha256,
            "issued_at_ms": self.issued_at_ms,
            "expires_at_ms": self.expires_at_ms,
            "delegation_chain": [link.to_dict() for link in self.delegation_chain],
            "adapter_ref": self.adapter_ref,
        }
        if self.critical:
            doc["critical"] = list(self.critical)
        return doc

    def canonical_bytes(self) -> bytes:
        """Return restricted RFC 8785 AEF canonical JSON bytes."""
        return canonical_json(self.to_dict())


@dataclass(frozen=True)
class VerifiedPrincipal:
    """Outcome of verifying a ``synapse.principal.v1`` claim against Core trust."""

    envelope: PrincipalEnvelope
    key: EventSignatureKey
    human_attested: bool
    effective_expires_at_ms: int


def _decode_raw_object(raw: Mapping[str, object] | str | bytes) -> Mapping[str, object]:
    if isinstance(raw, Mapping):
        try:
            canonical = canonical_json(dict(raw))
        except AefCanonicalizationError as exc:
            raise PrincipalError("invalid_principal_envelope", str(exc)) from exc
        parsed: Any = json.loads(canonical.decode("utf-8"))
    elif isinstance(raw, (str, bytes)):
        try:
            canonical = canonicalize_json(raw)
        except AefCanonicalizationError as exc:
            raise PrincipalError("invalid_principal_envelope", str(exc)) from exc
        parsed = json.loads(canonical.decode("utf-8"))
    else:
        raise PrincipalError(
            "invalid_principal_envelope",
            "envelope must be a mapping, str, or bytes",
        )
    if not isinstance(parsed, dict):
        raise PrincipalError("invalid_principal_envelope", "envelope must be a JSON object")
    return parsed


def _parse_critical(raw: object, known_critical: frozenset[str]) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise PrincipalError("invalid_principal_envelope", "critical must be an array of strings")
    items: list[str] = []
    for entry in raw:
        name = _require_non_empty_text(entry, "critical[]")
        if name not in known_critical:
            raise PrincipalError("unknown_critical_field", f"unsupported critical field {name!r}")
        items.append(name)
    return tuple(items)


def _parse_cnf(raw: object) -> SenderConstraint | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise PrincipalError("invalid_principal_envelope", "cnf must be an object or null")
    kind = _require_cnf_kind(raw.get("kind"))
    value = _require_hex64(raw.get("value"), "cnf.value")
    return SenderConstraint(kind=kind, value=value)


def _parse_capability_refs(raw: object) -> tuple[CapabilityRef, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise PrincipalError("invalid_principal_envelope", "capability_refs must be a list")
    refs: list[CapabilityRef] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise PrincipalError("invalid_principal_envelope", "capability_ref must be an object")
        grant_id = _require_non_empty_text(item.get("grant_id"), "capability_refs[].grant_id")
        record_sha256 = _require_hex64(item.get("record_sha256"), "capability_refs[].record_sha256")
        refs.append(CapabilityRef(grant_id=grant_id, record_sha256=record_sha256))
    return tuple(refs)


def _parse_delegation_link(raw: object) -> DelegationLink:
    if not isinstance(raw, Mapping):
        raise PrincipalError("invalid_principal_envelope", "delegation link must be an object")
    intent_raw = raw.get("intent_sha256")
    intent_val = None if intent_raw is None else _require_hex64(intent_raw, "intent_sha256")
    hops = raw.get("max_remaining_hops")
    issued = raw.get("issued_at_ms")
    expires = raw.get("expires_at_ms")
    if (
        not _is_ijson_nonneg_int(hops)
        or not _is_ijson_nonneg_int(issued)
        or not _is_ijson_nonneg_int(expires)
    ):
        raise PrincipalError(
            "invalid_principal_envelope",
            "delegation link integer fields must be non-negative I-JSON integers",
        )
    delegator_subject = _require_non_empty_text(raw.get("delegator_subject"), "delegator_subject")
    delegator_key_id = _require_non_empty_text(raw.get("delegator_key_id"), "delegator_key_id")
    return DelegationLink(
        delegator_subject=delegator_subject,
        delegator_suite=_require_suite(raw.get("delegator_suite")),
        delegator_key_id=delegator_key_id,
        delegator_public_key_sha256=_require_hex64(
            raw.get("delegator_public_key_sha256"), "delegator_public_key_sha256"
        ),
        delegate_subject=_require_non_empty_text(raw.get("delegate_subject"), "delegate_subject"),
        delegate_key_id=_require_non_empty_text(raw.get("delegate_key_id"), "delegate_key_id"),
        capability_refs=_parse_capability_refs(raw.get("capability_refs")),
        intent_sha256=intent_val,
        max_remaining_hops=hops,
        issued_at_ms=issued,
        expires_at_ms=expires,
        signature=_require_non_empty_text(raw.get("signature"), "signature"),
    )


def _parse_delegation_chain(raw: object) -> tuple[DelegationLink, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise PrincipalError("invalid_principal_envelope", "delegation_chain must be a list")
    return tuple(_parse_delegation_link(item) for item in raw)


def parse_principal_envelope(
    raw: Mapping[str, object] | str | bytes,
    *,
    known_critical: frozenset[str] = _KNOWN_ENVELOPE_FIELDS,
) -> PrincipalEnvelope:
    """Strictly parse a ``synapse.principal.v1`` object under AEF canonical rules."""
    obj = _decode_raw_object(raw)
    if obj.get("contract") != PRINCIPAL_CONTRACT:
        raise PrincipalError(
            "invalid_principal_envelope",
            f"expected contract {PRINCIPAL_CONTRACT!r}",
        )
    critical = _parse_critical(obj.get("critical"), known_critical)
    issued = obj.get("issued_at_ms")
    expires = obj.get("expires_at_ms")
    if not _is_ijson_nonneg_int(issued) or not _is_ijson_nonneg_int(expires):
        raise PrincipalError(
            "invalid_principal_envelope",
            "issued_at_ms and expires_at_ms must be non-negative I-JSON integers",
        )
    pol_raw = obj.get("policy_generation")
    pol_val: int | None = None
    if pol_raw is not None:
        if not _is_ijson_nonneg_int(pol_raw) or pol_raw < 1:
            raise PrincipalError("invalid_principal_envelope", "policy_generation must be >= 1")
        pol_val = pol_raw
    intent_raw = obj.get("intent_sha256")
    intent_val = None if intent_raw is None else _require_hex64(intent_raw, "intent_sha256")
    adapter_raw = obj.get("adapter_ref")
    adapter_val = (
        None if adapter_raw is None else _require_non_empty_text(adapter_raw, "adapter_ref")
    )
    tenant_raw = obj.get("tenant_id")
    if not isinstance(tenant_raw, str):
        raise PrincipalError("invalid_principal_envelope", "tenant_id must be a string")
    return PrincipalEnvelope(
        actor_kind=_require_actor_kind(obj.get("actor_kind")),
        subject=_require_non_empty_text(obj.get("subject"), "subject"),
        tenant_id=tenant_raw,
        suite=_require_suite(obj.get("suite")),
        key_id=_require_non_empty_text(obj.get("key_id"), "key_id"),
        public_key_sha256=_require_hex64(obj.get("public_key_sha256"), "public_key_sha256"),
        cnf=_parse_cnf(obj.get("cnf")),
        capability_refs=_parse_capability_refs(obj.get("capability_refs")),
        policy_generation=pol_val,
        intent_sha256=intent_val,
        issued_at_ms=issued,
        expires_at_ms=expires,
        delegation_chain=_parse_delegation_chain(obj.get("delegation_chain")),
        adapter_ref=adapter_val,
        critical=critical,
    )


def _verify_trust_key(
    bundle: EventSignatureTrustBundle,
    *,
    subject: str,
    key_id: str,
    expected_pub_sha256: str,
    project: str | None,
    now_ms: int,
) -> EventSignatureKey:
    key = bundle.keys.get(key_id)
    if key is None:
        raise PrincipalError("unknown_key_id", f"key_id {key_id!r} not in Core trust bundle")
    if not hmac.compare_digest(public_key_digest(key.public_key), expected_pub_sha256):
        raise PrincipalError(
            "public_key_mismatch",
            f"public_key_sha256 does not match trust bundle entry {key_id!r}",
        )
    if subject not in key.senders:
        raise PrincipalError(
            "subject_not_bound_to_key",
            f"subject {subject!r} is not permitted for key_id {key_id!r}",
        )
    if project is not None and project not in key.projects:
        raise PrincipalError(
            "project_not_bound_to_key",
            f"project {project!r} is not permitted for key_id {key_id!r}",
        )
    if key.revoked:
        raise PrincipalError("key_revoked", f"key_id {key_id!r} is revoked")
    if key.expires_at is not None and now_ms >= int(key.expires_at * 1000):
        raise PrincipalError("key_expired", f"key_id {key_id!r} has expired")
    return key


def _verify_possession_and_attempt(
    envelope: PrincipalEnvelope,
    *,
    authenticated_signer: tuple[str, str] | None,
    bound_transport_subject: str | None,
    envelope_attempt: AttemptBinding | None,
    expected_attempt: AttemptBinding | None,
) -> None:
    if authenticated_signer is None and bound_transport_subject is None:
        raise PrincipalError(
            "principal_signer_mismatch",
            "synapse.principal.v1 is a claim, not a bearer credential; supply container signer "
            "or Core-bound transport subject",
        )
    if authenticated_signer is not None:
        signer_subject, signer_key_id = authenticated_signer
        if signer_subject != envelope.subject or signer_key_id != envelope.key_id:
            raise PrincipalError(
                "principal_signer_mismatch",
                "enclosing container signer does not match principal subject and key_id",
            )
    if bound_transport_subject is not None and bound_transport_subject != envelope.subject:
        raise PrincipalError(
            "principal_signer_mismatch",
            "Core-bound transport subject does not match principal subject",
        )
    if expected_attempt is not None and envelope_attempt != expected_attempt:
        raise PrincipalError(
            "attempt_mismatch",
            "principal claim is not bound to the expected (operation_id, attempt_id)",
        )


def _verify_tenant_and_window(
    envelope: PrincipalEnvelope,
    *,
    now_ms: int,
    expected_tenant_id: str | None,
    multi_tenant: bool,
    production_mode: bool,
    max_clock_skew_ms: int,
) -> None:
    if max_clock_skew_ms < 0:
        raise PrincipalError("invalid_verification_policy", "max_clock_skew_ms must be >= 0")
    if multi_tenant and envelope.tenant_id == "":
        raise PrincipalError(
            "empty_tenant_id_refused",
            "multi-tenant verification refuses empty tenant_id",
        )
    if expected_tenant_id is not None and envelope.tenant_id != expected_tenant_id:
        raise PrincipalError(
            "tenant_mismatch",
            f"envelope tenant_id {envelope.tenant_id!r} does not match expected "
            f"{expected_tenant_id!r}",
        )
    if production_mode and envelope.expires_at_ms == 0:
        raise PrincipalError(
            "immortal_principal_refused",
            "expires_at_ms=0 is forbidden in production_mode",
        )
    if envelope.issued_at_ms > now_ms + max_clock_skew_ms:
        raise PrincipalError("principal_not_yet_valid", "envelope issued_at_ms is in the future")
    if envelope.expires_at_ms != 0 and now_ms >= envelope.expires_at_ms:
        raise PrincipalError("principal_expired", "envelope has expired")


def _verify_sender_constraint(
    envelope: PrincipalEnvelope,
    *,
    transport_binding: tuple[CnfKind, str] | None,
) -> None:
    if envelope.cnf is None:
        return
    if transport_binding is None or transport_binding[0] != envelope.cnf.kind:
        raise PrincipalError(
            "cnf_binding_mismatch",
            f"active transport lacks required {envelope.cnf.kind!r} binding",
        )
    if not hmac.compare_digest(transport_binding[1], envelope.cnf.value):
        raise PrincipalError(
            "cnf_binding_mismatch",
            "active transport binding digest does not match envelope cnf",
        )


def _verify_delegation_transition(prev: DelegationLink, link: DelegationLink) -> None:
    if (
        link.delegator_subject != prev.delegate_subject
        or link.delegator_key_id != prev.delegate_key_id
    ):
        raise PrincipalError(
            "delegation_chain_discontinuity",
            "delegation link delegator does not match previous link delegate",
        )
    if link.max_remaining_hops >= prev.max_remaining_hops:
        raise PrincipalError(
            "delegation_widening_refused",
            "max_remaining_hops must strictly decrease across delegation hops",
        )
    if prev.expires_at_ms != 0 and (
        link.expires_at_ms == 0 or link.expires_at_ms > prev.expires_at_ms
    ):
        raise PrincipalError(
            "delegation_expiry_widening",
            "delegation link expires_at_ms exceeds parent expiry",
        )
    if prev.intent_sha256 is not None and link.intent_sha256 != prev.intent_sha256:
        raise PrincipalError(
            "delegation_widening_refused",
            "delegation link cannot clear or alter parent intent_sha256",
        )


def _verify_delegation_tail(envelope: PrincipalEnvelope, last_link: DelegationLink) -> None:
    if (
        last_link.delegate_subject != envelope.subject
        or last_link.delegate_key_id != envelope.key_id
    ):
        raise PrincipalError(
            "delegation_chain_discontinuity",
            "final delegation link delegate does not match principal subject and key_id",
        )
    if last_link.expires_at_ms != 0 and (
        envelope.expires_at_ms == 0 or envelope.expires_at_ms > last_link.expires_at_ms
    ):
        raise PrincipalError(
            "delegation_expiry_widening",
            "principal expires_at_ms exceeds final delegation link expiry",
        )
    if last_link.intent_sha256 is not None and envelope.intent_sha256 != last_link.intent_sha256:
        raise PrincipalError(
            "delegation_widening_refused",
            "principal cannot clear or alter final delegation link intent_sha256",
        )


def _verify_delegation_signature(
    link: DelegationLink,
    trust_bundle: EventSignatureTrustBundle,
    *,
    project: str | None,
    now_ms: int,
) -> None:
    delegator_key = _verify_trust_key(
        trust_bundle,
        subject=link.delegator_subject,
        key_id=link.delegator_key_id,
        expected_pub_sha256=link.delegator_public_key_sha256,
        project=project,
        now_ms=now_ms,
    )
    try:
        sig_bytes = unb64(link.signature, "delegation_chain[].signature")
        ok = verify(
            link.delegator_suite,
            delegator_key.public_key,
            DELEGATION_DOMAIN,
            link.signing_bytes(),
            sig_bytes,
        )
    except SignatureSuiteError as exc:
        raise PrincipalError("delegation_signature_invalid", str(exc)) from exc
    if not ok:
        raise PrincipalError(
            "delegation_signature_invalid",
            f"invalid delegation signature for delegator {link.delegator_key_id!r}",
        )


def _verify_delegation_chain(
    envelope: PrincipalEnvelope,
    trust_bundle: EventSignatureTrustBundle,
    *,
    project: str | None,
    now_ms: int,
    max_hops: int,
    production_mode: bool,
) -> int:
    if max_hops < 0:
        raise PrincipalError("invalid_verification_policy", "max_hops must be >= 0")
    chain = envelope.delegation_chain
    if len(chain) > max_hops:
        raise PrincipalError(
            "delegation_hop_limit_exceeded",
            f"delegation_chain length {len(chain)} exceeds max_hops {max_hops}",
        )
    effective_expiry = envelope.expires_at_ms
    prev: DelegationLink | None = None
    for link in chain:
        if production_mode and link.expires_at_ms == 0:
            raise PrincipalError(
                "immortal_principal_refused",
                "delegation link expires_at_ms=0 is forbidden in production_mode",
            )
        if link.expires_at_ms != 0 and now_ms >= link.expires_at_ms:
            raise PrincipalError("principal_expired", "delegation link has expired")
        if prev is not None:
            _verify_delegation_transition(prev, link)
        _verify_delegation_signature(link, trust_bundle, project=project, now_ms=now_ms)
        if link.expires_at_ms != 0 and (
            effective_expiry == 0 or link.expires_at_ms < effective_expiry
        ):
            effective_expiry = link.expires_at_ms
        prev = link
    if prev is not None:
        _verify_delegation_tail(envelope, prev)
    return effective_expiry


def _check_human_attestation(
    envelope: PrincipalEnvelope,
    *,
    human_trust_bundle: EventSignatureTrustBundle | None,
    require_human_operator: bool,
    project: str | None,
    now_ms: int,
) -> bool:
    human_attested = False
    if human_trust_bundle is not None:
        try:
            _verify_trust_key(
                human_trust_bundle,
                subject=envelope.subject,
                key_id=envelope.key_id,
                expected_pub_sha256=envelope.public_key_sha256,
                project=project,
                now_ms=now_ms,
            )
        except PrincipalError:
            human_attested = False
        else:
            human_attested = True
    if require_human_operator and not human_attested:
        raise PrincipalError(
            "unattested_human_actor",
            "human-gated action requires a key in the operator-attested human trust bundle; "
            "self-asserted actor_kind is not trusted",
        )
    return human_attested


def verify_principal_claim(
    envelope: PrincipalEnvelope,
    trust_bundle: EventSignatureTrustBundle,
    *,
    now_ms: int,
    authenticated_signer: tuple[str, str] | None = None,
    bound_transport_subject: str | None = None,
    envelope_attempt: AttemptBinding | None = None,
    expected_attempt: AttemptBinding | None = None,
    project: str | None = None,
    expected_tenant_id: str | None = None,
    multi_tenant: bool = False,
    production_mode: bool = True,
    max_clock_skew_ms: int = 30_000,
    max_hops: int = 4,
    transport_binding: tuple[CnfKind, str] | None = None,
    human_trust_bundle: EventSignatureTrustBundle | None = None,
    require_human_operator: bool = False,
) -> VerifiedPrincipal:
    """Verify a ``synapse.principal.v1`` claim fail-closed against Core trust.

    Enforces proof of possession, Core trust-bundle key and digest binding,
    attested human-operator separation, tenant isolation, non-immortal
    production expiry bounds, typed ``cnf`` sender constraints, and
    cryptographic delegation-chain continuity.
    """
    _verify_possession_and_attempt(
        envelope,
        authenticated_signer=authenticated_signer,
        bound_transport_subject=bound_transport_subject,
        envelope_attempt=envelope_attempt,
        expected_attempt=expected_attempt,
    )
    _verify_tenant_and_window(
        envelope,
        now_ms=now_ms,
        expected_tenant_id=expected_tenant_id,
        multi_tenant=multi_tenant,
        production_mode=production_mode,
        max_clock_skew_ms=max_clock_skew_ms,
    )
    _verify_sender_constraint(envelope, transport_binding=transport_binding)
    key = _verify_trust_key(
        trust_bundle,
        subject=envelope.subject,
        key_id=envelope.key_id,
        expected_pub_sha256=envelope.public_key_sha256,
        project=project,
        now_ms=now_ms,
    )
    effective_expiry = _verify_delegation_chain(
        envelope,
        trust_bundle,
        project=project,
        now_ms=now_ms,
        max_hops=max_hops,
        production_mode=production_mode,
    )
    human_attested = _check_human_attestation(
        envelope,
        human_trust_bundle=human_trust_bundle,
        require_human_operator=require_human_operator,
        project=project,
        now_ms=now_ms,
    )
    return VerifiedPrincipal(
        envelope=envelope,
        key=key,
        human_attested=human_attested,
        effective_expires_at_ms=effective_expiry,
    )
