# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — signed approval envelopes (synapse.approval.v1) and policy generations
"""Sign and verify ``synapse.approval.v1`` and ``synapse.policy-generation.v1`` envelopes.

Every signed approval binds a hub-rendered ``subject_digest`` (SHA-256 hex), a
``decision`` (``approve`` or ``reject``), a 128-bit ``nonce``, integer UTC
millisecond ``issued_at`` and ``expires_at``, the declared signature ``suite``,
and an identity reference (``approver.subject`` + ``approver.key_id``). The
signature covers the restricted RFC 8785 canonical JSON of every field except
``signature`` under signature domain ``synapse.approval.v1`` using canonical
padded URL-safe base64.

M-of-N approval sets count only **distinct keys held by distinct identities**:
two approver names signed by one key count as one approval, and one identity
signing with two keys counts as one approval. Single-use consumption tracks
``(subject_digest, key_id, nonce)`` triples so a replayed approval is refused
even before ``expires_at``.

``synapse.policy-generation.v1`` carries signed monotonic rule-generation
announcements from a policy plane. Strictly newer generations advance the
governing state (including multi-step jumps), older generations are ignored
idempotently, equal generations with the same digest are idempotent, and equal
generations with a conflicting digest are refused as a fork alarm.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, TypeGuard

from synapse_channel.core.aef_canonical import (
    IJSON_MAX_INTEGER,
    AefCanonicalizationError,
    canonical_json,
)
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.message_auth import EventSignatureTrustBundle
from synapse_channel.core.signature_suite import (
    SUITE_ED25519,
    SUITE_HYBRID,
    SignatureSuiteError,
    SuiteKey,
    TrustedKey,
    b64,
    unb64,
    verify,
)
from synapse_channel.core.waist_compatibility import (
    EnumPolicy,
    WaistCompatibilityError,
    WaistReaderSpec,
    read_waist_document,
)

APPROVAL_CONTRACT: Final[str] = "synapse.approval.v1"
"""Contract identifier for signed approval envelopes."""

APPROVAL_DOMAIN: Final[str] = "synapse.approval.v1"
"""Signature-suite domain for ``synapse.approval.v1`` envelopes."""

WEBAUTHN_CHALLENGE_PREFIX: Final[bytes] = b"synapse.approval.webauthn-challenge.v1\x00"
"""Domain prefix separating WebAuthn approval challenges from every other digest."""

POLICY_GENERATION_CONTRACT: Final[str] = "synapse.policy-generation.v1"
"""Contract identifier for signed policy-generation announcements."""

POLICY_GENERATION_DOMAIN: Final[str] = "synapse.policy-generation.v1"
"""Signature-suite domain for ``synapse.policy-generation.v1`` announcements."""

DECISION_APPROVE: Final[str] = "approve"
"""Approval decision value granting authorisation."""

DECISION_REJECT: Final[str] = "reject"
"""Approval decision value refusing authorisation."""

APPROVAL_DECISIONS: Final[frozenset[str]] = frozenset({DECISION_APPROVE, DECISION_REJECT})
"""Allowed values of ``decision`` on ``synapse.approval.v1``."""

SUPPORTED_SUITES: Final[frozenset[str]] = frozenset({SUITE_ED25519, SUITE_HYBRID})
"""Signature suites recognised by approval and policy-generation verifiers."""

_HEX64_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")
_HEX32_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{32}$")

_APPROVAL_SPEC: Final[WaistReaderSpec] = WaistReaderSpec(
    contract_name="synapse.approval",
    major=1,
    known_fields=frozenset(
        {
            "approver",
            "subject_digest",
            "decision",
            "nonce",
            "issued_at",
            "expires_at",
            "suite",
            "signature",
        }
    ),
    required_fields=frozenset(
        {
            "approver",
            "subject_digest",
            "decision",
            "nonce",
            "issued_at",
            "expires_at",
            "suite",
            "signature",
        }
    ),
    enum_policies={
        "decision": EnumPolicy(allowed=APPROVAL_DECISIONS),
        "suite": EnumPolicy(allowed=SUPPORTED_SUITES),
    },
)

_POLICY_GENERATION_SPEC: Final[WaistReaderSpec] = WaistReaderSpec(
    contract_name="synapse.policy-generation",
    major=1,
    known_fields=frozenset(
        {
            "rule_generation",
            "rule_set_digest",
            "issued_at",
            "suite",
            "key_id",
            "signature",
        }
    ),
    required_fields=frozenset(
        {
            "rule_generation",
            "rule_set_digest",
            "issued_at",
            "suite",
            "key_id",
            "signature",
        }
    ),
    enum_policies={"suite": EnumPolicy(allowed=SUPPORTED_SUITES)},
)

ApprovalTriple = tuple[str, str, str]
"""Single-use consumption triple ``(subject_digest, approver_key_id, nonce)``."""

PolicyGenerationStatus = Literal[
    "accepted",
    "ignored_older",
    "idempotent_same",
    "fork_refused",
]

__all__ = [
    "APPROVAL_CONTRACT",
    "APPROVAL_DECISIONS",
    "APPROVAL_DOMAIN",
    "DECISION_APPROVE",
    "DECISION_REJECT",
    "POLICY_GENERATION_CONTRACT",
    "POLICY_GENERATION_DOMAIN",
    "SUPPORTED_SUITES",
    "WEBAUTHN_CHALLENGE_PREFIX",
    "ApprovalEnvelope",
    "ApprovalEnvelopeError",
    "ApprovalReplayLedger",
    "ApprovalTriple",
    "ApprovalTrustBundle",
    "ApprovalTrustKey",
    "ApproverRef",
    "PolicyGenerationEvent",
    "PolicyGenerationForkAlarm",
    "PolicyGenerationOutcome",
    "PolicyGenerationStatus",
    "PolicyGenerationTracker",
    "VerifiedApproval",
    "generate_approval_nonce",
    "parse_approval_envelope",
    "parse_policy_generation",
    "sign_approval",
    "sign_policy_generation",
    "subject_digest_bytes",
    "verify_approval",
    "verify_approval_set",
    "verify_policy_generation",
    "verify_webauthn_approval_challenge",
    "webauthn_approval_challenge",
]


class ApprovalEnvelopeError(SynapseError, ValueError):
    """Raised when an approval or policy-generation envelope fails validation or verification.

    The constructor binds a stable machine-readable refusal ``reason`` and
    human ``message``.
    """

    code = "approval_envelope"

    def __init__(self, reason: str, message: str) -> None:
        self.reason = reason
        super().__init__(f"{reason}: {message}")


@dataclass(frozen=True)
class ApproverRef:
    """Identity reference identifying the approving subject and signing key."""

    subject: str
    key_id: str

    def to_dict(self) -> dict[str, str]:
        """Serialise the identity reference to its canonical JSON mapping."""
        return {"subject": self.subject, "key_id": self.key_id}


@dataclass(frozen=True)
class ApprovalEnvelope:
    """Parsed ``synapse.approval.v1`` envelope prior to cryptographic verification."""

    contract: str
    approver: ApproverRef
    subject_digest: str
    decision: str
    nonce: str
    issued_at: int
    expires_at: int
    suite: str
    signature: str
    signature_bytes: bytes
    signed_bytes: bytes
    ignored_unknown: tuple[str, ...] = ()

    @property
    def triple(self) -> ApprovalTriple:
        """Return the single-use consumption triple ``(subject_digest, key_id, nonce)``."""
        return (self.subject_digest, self.approver.key_id, self.nonce)


@dataclass(frozen=True)
class ApprovalTrustKey:
    """Pinned signing key authorised to verify ``synapse.approval.v1`` envelopes."""

    key_id: str
    suite: str
    public_key: bytes
    subjects: frozenset[str] = frozenset()
    revoked: bool = False
    not_before_ms: int | None = None
    not_after_ms: int | None = None


@dataclass(frozen=True)
class ApprovalTrustBundle:
    """Collection of pinned approval verification keys indexed by ``key_id``."""

    keys: Mapping[str, ApprovalTrustKey]

    @classmethod
    def from_event_signature_bundle(cls, bundle: EventSignatureTrustBundle) -> ApprovalTrustBundle:
        """Adapt Core's ``EventSignatureTrustBundle`` into an Ed25519 approval trust bundle."""
        adapted: dict[str, ApprovalTrustKey] = {}
        for key_id, key in bundle.keys.items():
            not_after_ms = None if key.expires_at is None else int(key.expires_at * 1000)
            adapted[key_id] = ApprovalTrustKey(
                key_id=key_id,
                suite=SUITE_ED25519,
                public_key=key.public_key,
                subjects=key.senders,
                revoked=key.revoked,
                not_before_ms=None,
                not_after_ms=not_after_ms,
            )
        return cls(keys=adapted)


@dataclass(frozen=True)
class VerifiedApproval:
    """Cryptographically verified ``synapse.approval.v1`` approval."""

    envelope: ApprovalEnvelope
    subject: str
    key_id: str
    triple: ApprovalTriple


class ApprovalReplayLedger:
    """Single-use replay tracker for consumed ``(subject_digest, key_id, nonce)`` triples.

    The constructor initialises the ledger with any previously journalled
    triples.
    """

    def __init__(self, consumed: Iterable[ApprovalTriple] = ()) -> None:
        self._consumed: set[ApprovalTriple] = set(consumed)

    def is_consumed(self, triple: ApprovalTriple) -> bool:
        """Return whether ``triple`` has already authorised an action."""
        return triple in self._consumed

    def consume(self, triples: Sequence[ApprovalTriple]) -> None:
        """Atomically verify no triple is replayed or duplicated, then record every triple."""
        seen: set[ApprovalTriple] = set()
        for triple in triples:
            if triple in self._consumed or triple in seen:
                raise ApprovalEnvelopeError(
                    "approval_replayed",
                    f"approval triple for key {triple[1]!r} and nonce {triple[2]!r} already used",
                )
            seen.add(triple)
        self._consumed.update(seen)

    def snapshot(self) -> tuple[ApprovalTriple, ...]:
        """Return all consumed triples in deterministic sorted order."""
        return tuple(sorted(self._consumed))


@dataclass(frozen=True)
class PolicyGenerationEvent:
    """Parsed ``synapse.policy-generation.v1`` announcement."""

    contract: str
    rule_generation: int
    rule_set_digest: str
    issued_at: int
    suite: str
    key_id: str
    signature: str
    signature_bytes: bytes
    signed_bytes: bytes
    ignored_unknown: tuple[str, ...] = ()


@dataclass(frozen=True)
class PolicyGenerationForkAlarm:
    """Alarm emitted when two signed events bind the same generation to different digests."""

    rule_generation: int
    governing_digest: str
    conflicting_digest: str
    key_id: str
    issued_at: int


@dataclass(frozen=True)
class PolicyGenerationOutcome:
    """Result of applying one verified ``synapse.policy-generation.v1`` event."""

    status: PolicyGenerationStatus
    governing_generation: int | None
    governing_digest: str | None
    alarm: PolicyGenerationForkAlarm | None = None


class PolicyGenerationTracker:
    """Track the highest verified policy generation and refuse forks or stale permits.

    The constructor initialises the tracker with no generation or a restored
    governing pair.
    """

    def __init__(
        self,
        *,
        governing_generation: int | None = None,
        governing_digest: str | None = None,
    ) -> None:
        if (governing_generation is None) != (governing_digest is None):
            raise ApprovalEnvelopeError(
                "invalid_policy_generation_state",
                "governing_generation and governing_digest must both be set or both be None",
            )
        self._generation = governing_generation
        self._digest = governing_digest
        self._alarms: list[PolicyGenerationForkAlarm] = []

    @property
    def governing_generation(self) -> int | None:
        """Return the highest verified rule generation, or ``None`` when none is stored."""
        return self._generation

    @property
    def governing_digest(self) -> str | None:
        """Return the digest of the governing rule generation, or ``None`` when unknown."""
        return self._digest

    @property
    def alarms(self) -> tuple[PolicyGenerationForkAlarm, ...]:
        """Return all recorded fork alarms in observation order."""
        return tuple(self._alarms)

    def apply(
        self,
        document: object,
        *,
        trust_keys: Mapping[str, TrustedKey],
        allowed_suites: frozenset[str] = SUPPORTED_SUITES,
    ) -> PolicyGenerationOutcome:
        """Verify ``document`` and apply the monotonic/idempotent/fork-refusal rule."""
        event = verify_policy_generation(
            document, trust_keys=trust_keys, allowed_suites=allowed_suites
        )
        if self._generation is None or event.rule_generation > self._generation:
            self._generation = event.rule_generation
            self._digest = event.rule_set_digest
            return PolicyGenerationOutcome("accepted", self._generation, self._digest)
        if event.rule_generation < self._generation:
            return PolicyGenerationOutcome("ignored_older", self._generation, self._digest)
        assert self._digest is not None
        if hmac.compare_digest(event.rule_set_digest, self._digest):
            return PolicyGenerationOutcome("idempotent_same", self._generation, self._digest)
        alarm = PolicyGenerationForkAlarm(
            rule_generation=event.rule_generation,
            governing_digest=self._digest,
            conflicting_digest=event.rule_set_digest,
            key_id=event.key_id,
            issued_at=event.issued_at,
        )
        self._alarms.append(alarm)
        return PolicyGenerationOutcome("fork_refused", self._generation, self._digest, alarm=alarm)

    def check_permit_generation(self, permit_generation: int) -> None:
        """Refuse a permit when no governing generation is known or the permit is stale."""
        if not _is_positive_ijson_int(permit_generation):
            raise ApprovalEnvelopeError(
                "invalid_policy_generation",
                "permit rule_generation must be a positive integer",
            )
        if self._generation is None:
            raise ApprovalEnvelopeError(
                "policy_generation_unknown",
                "no verified policy generation has been recorded",
            )
        if permit_generation < self._generation:
            raise ApprovalEnvelopeError(
                "policy_stale",
                f"permit rule_generation {permit_generation} is older than {self._generation}",
            )


def _is_nonneg_ijson_int(value: object) -> TypeGuard[int]:
    return type(value) is int and 0 <= value <= IJSON_MAX_INTEGER


def _is_positive_ijson_int(value: object) -> TypeGuard[int]:
    return type(value) is int and 1 <= value <= IJSON_MAX_INTEGER


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip() or "\x00" in value:
        raise ApprovalEnvelopeError(
            "invalid_approval_envelope",
            f"field {field!r} must be a non-empty trimmed string without NUL bytes",
        )
    return value


def _require_hex64(value: object, field: str) -> str:
    if not isinstance(value, str) or not _HEX64_RE.fullmatch(value):
        raise ApprovalEnvelopeError(
            "invalid_approval_envelope",
            f"field {field!r} must be a 64-character lowercase SHA-256 hex digest",
        )
    return value


def _require_nonce(value: object) -> str:
    if not isinstance(value, str) or not _HEX32_RE.fullmatch(value):
        raise ApprovalEnvelopeError(
            "invalid_approval_envelope",
            "field 'nonce' must be a 32-character lowercase hex string (128 bits)",
        )
    return value


def _require_approver(value: object) -> ApproverRef:
    if not isinstance(value, Mapping):
        raise ApprovalEnvelopeError("invalid_approval_envelope", "approver must be an object")
    subject = _require_text(value.get("subject"), "approver.subject")
    key_id = _require_text(value.get("key_id"), "approver.key_id")
    return ApproverRef(subject=subject, key_id=key_id)


def _canonical_unsigned(document: Mapping[str, object]) -> bytes:
    unsigned = {key: val for key, val in document.items() if key != "signature"}
    try:
        return canonical_json(unsigned)
    except AefCanonicalizationError as exc:
        raise ApprovalEnvelopeError("invalid_canonical_json", str(exc)) from exc


def _decode_signature(raw_signature: object) -> tuple[str, bytes]:
    if not isinstance(raw_signature, str) or not raw_signature:
        raise ApprovalEnvelopeError("invalid_signature", "signature must be a non-empty string")
    try:
        sig_bytes = unb64(raw_signature, "signature")
    except SignatureSuiteError as exc:
        raise ApprovalEnvelopeError("invalid_signature", str(exc)) from exc
    return raw_signature, sig_bytes


def generate_approval_nonce() -> str:
    """Return a fresh 128-bit lowercase hexadecimal CSPRNG nonce."""
    return secrets.token_hex(16)


def subject_digest_bytes(canonical_subject_bytes: bytes) -> str:
    """Return the lowercase SHA-256 hex digest of hub-rendered canonical subject bytes."""
    return hashlib.sha256(canonical_subject_bytes).hexdigest()


def webauthn_approval_challenge(
    subject_digest: str,
    decision: str,
    nonce: str,
    expires_at: int,
) -> bytes:
    """Return the 32-byte WebAuthn challenge bound to the approval's core fields."""
    digest = _require_hex64(subject_digest, "subject_digest")
    if decision not in APPROVAL_DECISIONS:
        raise ApprovalEnvelopeError(
            "invalid_approval_envelope", f"unsupported decision {decision!r}"
        )
    checked_nonce = _require_nonce(nonce)
    if not _is_positive_ijson_int(expires_at):
        raise ApprovalEnvelopeError(
            "invalid_approval_envelope", "expires_at must be a positive integer millisecond time"
        )
    payload = canonical_json(
        {
            "subject_digest": digest,
            "decision": decision,
            "nonce": checked_nonce,
            "expires_at": expires_at,
        }
    )
    return hashlib.sha256(WEBAUTHN_CHALLENGE_PREFIX + payload).digest()


def verify_webauthn_approval_challenge(
    challenge: bytes,
    *,
    rendered_subject_bytes: bytes,
    decision: str,
    nonce: str,
    expires_at: int,
) -> bool:
    """Verify a WebAuthn challenge against the hub's own rendered subject bytes."""
    expected = webauthn_approval_challenge(
        subject_digest_bytes(rendered_subject_bytes),
        decision,
        nonce,
        expires_at,
    )
    return hmac.compare_digest(challenge, expected)


def sign_approval(
    key: SuiteKey,
    *,
    subject: str,
    subject_digest: str,
    decision: str,
    issued_at: int,
    expires_at: int,
    nonce: str | None = None,
    key_id: str | None = None,
    extra_fields: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Build and sign a canonical ``synapse.approval.v1`` document."""
    resolved_nonce = generate_approval_nonce() if nonce is None else _require_nonce(nonce)
    resolved_key_id = key.key_id() if key_id is None else _require_text(key_id, "approver.key_id")
    body: dict[str, object] = {
        "contract": APPROVAL_CONTRACT,
        "approver": ApproverRef(
            subject=_require_text(subject, "approver.subject"),
            key_id=resolved_key_id,
        ).to_dict(),
        "subject_digest": _require_hex64(subject_digest, "subject_digest"),
        "decision": decision,
        "nonce": resolved_nonce,
        "issued_at": issued_at,
        "expires_at": expires_at,
        "suite": key.suite,
    }
    if extra_fields:
        for extra_key, extra_value in extra_fields.items():
            if extra_key in body or extra_key == "signature":
                raise ApprovalEnvelopeError(
                    "invalid_approval_envelope",
                    f"extra field {extra_key!r} collides with a reserved field",
                )
            body[extra_key] = extra_value
    signed_bytes = _canonical_unsigned(body)
    signature = b64(key.sign(APPROVAL_DOMAIN, signed_bytes))
    document: dict[str, object] = {**body, "signature": signature}
    parse_approval_envelope(document)
    return document


def parse_approval_envelope(document: object) -> ApprovalEnvelope:
    """Parse and structurally validate a ``synapse.approval.v1`` document."""
    try:
        read = read_waist_document(document, _APPROVAL_SPEC)
    except WaistCompatibilityError as exc:
        raise ApprovalEnvelopeError("invalid_approval_envelope", str(exc)) from exc
    assert isinstance(document, Mapping)
    approver = _require_approver(read.known["approver"])
    subject_digest = _require_hex64(read.known["subject_digest"], "subject_digest")
    nonce = _require_nonce(read.known["nonce"])
    issued_at = read.known["issued_at"]
    expires_at = read.known["expires_at"]
    if not _is_nonneg_ijson_int(issued_at) or not _is_positive_ijson_int(expires_at):
        raise ApprovalEnvelopeError(
            "invalid_approval_envelope",
            "issued_at and expires_at must be I-JSON integer UTC epoch milliseconds",
        )
    if expires_at <= issued_at:
        raise ApprovalEnvelopeError(
            "invalid_approval_envelope", "expires_at must be strictly greater than issued_at"
        )
    sig_text, sig_bytes = _decode_signature(read.known["signature"])
    signed_bytes = _canonical_unsigned(document)
    return ApprovalEnvelope(
        contract=str(document["contract"]),
        approver=approver,
        subject_digest=subject_digest,
        decision=read.enum_resolutions["decision"],
        nonce=nonce,
        issued_at=issued_at,
        expires_at=expires_at,
        suite=read.enum_resolutions["suite"],
        signature=sig_text,
        signature_bytes=sig_bytes,
        signed_bytes=signed_bytes,
        ignored_unknown=read.ignored_unknown,
    )


def _check_trust_key(
    envelope: ApprovalEnvelope,
    trust_bundle: ApprovalTrustBundle,
    *,
    now_ms: int,
    allowed_suites: frozenset[str],
) -> ApprovalTrustKey:
    if envelope.suite not in allowed_suites:
        raise ApprovalEnvelopeError(
            "suite_not_allowed", f"suite {envelope.suite!r} is not allowed by policy"
        )
    key = trust_bundle.keys.get(envelope.approver.key_id)
    if key is None:
        raise ApprovalEnvelopeError(
            "unknown_approver_key", f"approver key_id {envelope.approver.key_id!r} is not trusted"
        )
    if key.revoked:
        raise ApprovalEnvelopeError("revoked_approver_key", f"key {key.key_id!r} is revoked")
    if key.suite != envelope.suite:
        raise ApprovalEnvelopeError(
            "suite_mismatch",
            f"envelope suite {envelope.suite!r} does not match trusted key suite {key.suite!r}",
        )
    if key.subjects and envelope.approver.subject not in key.subjects:
        raise ApprovalEnvelopeError(
            "subject_not_authorised",
            f"key {key.key_id!r} is not bound to approver subject {envelope.approver.subject!r}",
        )
    if key.not_before_ms is not None and now_ms < key.not_before_ms:
        raise ApprovalEnvelopeError("key_not_yet_valid", f"key {key.key_id!r} is not yet valid")
    if key.not_after_ms is not None and now_ms >= key.not_after_ms:
        raise ApprovalEnvelopeError("key_expired", f"key {key.key_id!r} has expired")
    return key


def verify_approval(
    document: object,
    *,
    expected_subject_digest: str,
    trust_bundle: ApprovalTrustBundle,
    now_ms: int,
    required_decision: str | None = None,
    allowed_suites: frozenset[str] = SUPPORTED_SUITES,
    consumed: ApprovalReplayLedger | None = None,
) -> VerifiedApproval:
    """Verify one ``synapse.approval.v1`` envelope against trust, time, subject, and replay."""
    expected_digest = _require_hex64(expected_subject_digest, "expected_subject_digest")
    if not _is_nonneg_ijson_int(now_ms):
        raise ApprovalEnvelopeError(
            "invalid_time", "now_ms must be a non-negative integer millisecond time"
        )
    envelope = parse_approval_envelope(document)
    if not hmac.compare_digest(envelope.subject_digest, expected_digest):
        raise ApprovalEnvelopeError(
            "subject_digest_mismatch",
            "approval subject_digest does not match hub-rendered canonical bytes",
        )
    if required_decision is not None and envelope.decision != required_decision:
        raise ApprovalEnvelopeError(
            "decision_mismatch",
            f"approval decision {envelope.decision!r} does not match {required_decision!r}",
        )
    if now_ms < envelope.issued_at:
        raise ApprovalEnvelopeError("approval_not_yet_valid", "approval issued_at is in the future")
    if now_ms >= envelope.expires_at:
        raise ApprovalEnvelopeError("approval_expired", "approval has reached expires_at")
    key = _check_trust_key(envelope, trust_bundle, now_ms=now_ms, allowed_suites=allowed_suites)
    if not verify(
        envelope.suite,
        key.public_key,
        APPROVAL_DOMAIN,
        envelope.signed_bytes,
        envelope.signature_bytes,
    ):
        raise ApprovalEnvelopeError("invalid_signature", "approval signature verification failed")
    if consumed is not None and consumed.is_consumed(envelope.triple):
        raise ApprovalEnvelopeError("approval_replayed", "approval has already been consumed")
    return VerifiedApproval(
        envelope=envelope,
        subject=envelope.approver.subject,
        key_id=envelope.approver.key_id,
        triple=envelope.triple,
    )


def verify_approval_set(
    documents: Sequence[object],
    *,
    expected_subject_digest: str,
    threshold: int,
    trust_bundle: ApprovalTrustBundle,
    now_ms: int,
    required_decision: str = DECISION_APPROVE,
    allowed_suites: frozenset[str] = SUPPORTED_SUITES,
    consumed: ApprovalReplayLedger | None = None,
) -> tuple[VerifiedApproval, ...]:
    """Verify an M-of-N approval set counting only distinct keys held by distinct identities."""
    if not _is_positive_ijson_int(threshold):
        raise ApprovalEnvelopeError("invalid_threshold", "threshold must be a positive integer")
    distinct: list[VerifiedApproval] = []
    seen_keys: set[str] = set()
    seen_subjects: set[str] = set()
    for document in documents:
        verified = verify_approval(
            document,
            expected_subject_digest=expected_subject_digest,
            trust_bundle=trust_bundle,
            now_ms=now_ms,
            required_decision=required_decision,
            allowed_suites=allowed_suites,
            consumed=consumed,
        )
        if verified.key_id in seen_keys or verified.subject in seen_subjects:
            continue
        seen_keys.add(verified.key_id)
        seen_subjects.add(verified.subject)
        distinct.append(verified)
    if len(distinct) < threshold:
        raise ApprovalEnvelopeError(
            "insufficient_distinct_approvals",
            f"need {threshold} distinct key/identity approvals, observed {len(distinct)}",
        )
    if consumed is not None:
        consumed.consume([item.triple for item in distinct])
    return tuple(distinct)


def sign_policy_generation(
    key: SuiteKey,
    *,
    rule_generation: int,
    rule_set_digest: str,
    issued_at: int,
    key_id: str | None = None,
) -> dict[str, object]:
    """Build and sign a ``synapse.policy-generation.v1`` announcement."""
    resolved_key_id = key.key_id() if key_id is None else _require_text(key_id, "key_id")
    body: dict[str, object] = {
        "contract": POLICY_GENERATION_CONTRACT,
        "rule_generation": rule_generation,
        "rule_set_digest": _require_hex64(rule_set_digest, "rule_set_digest"),
        "issued_at": issued_at,
        "suite": key.suite,
        "key_id": resolved_key_id,
    }
    signed_bytes = _canonical_unsigned(body)
    document: dict[str, object] = {
        **body,
        "signature": b64(key.sign(POLICY_GENERATION_DOMAIN, signed_bytes)),
    }
    parse_policy_generation(document)
    return document


def parse_policy_generation(document: object) -> PolicyGenerationEvent:
    """Parse and structurally validate a ``synapse.policy-generation.v1`` announcement."""
    try:
        read = read_waist_document(document, _POLICY_GENERATION_SPEC)
    except WaistCompatibilityError as exc:
        raise ApprovalEnvelopeError("invalid_policy_generation", str(exc)) from exc
    assert isinstance(document, Mapping)
    rule_generation = read.known["rule_generation"]
    issued_at = read.known["issued_at"]
    if not _is_positive_ijson_int(rule_generation):
        raise ApprovalEnvelopeError(
            "invalid_policy_generation", "rule_generation must be a positive I-JSON integer"
        )
    if not _is_nonneg_ijson_int(issued_at):
        raise ApprovalEnvelopeError(
            "invalid_policy_generation", "issued_at must be a non-negative I-JSON integer"
        )
    rule_set_digest = _require_hex64(read.known["rule_set_digest"], "rule_set_digest")
    key_id = _require_text(read.known["key_id"], "key_id")
    sig_text, sig_bytes = _decode_signature(read.known["signature"])
    signed_bytes = _canonical_unsigned(document)
    return PolicyGenerationEvent(
        contract=str(document["contract"]),
        rule_generation=rule_generation,
        rule_set_digest=rule_set_digest,
        issued_at=issued_at,
        suite=read.enum_resolutions["suite"],
        key_id=key_id,
        signature=sig_text,
        signature_bytes=sig_bytes,
        signed_bytes=signed_bytes,
        ignored_unknown=read.ignored_unknown,
    )


def verify_policy_generation(
    document: object,
    *,
    trust_keys: Mapping[str, TrustedKey],
    allowed_suites: frozenset[str] = SUPPORTED_SUITES,
) -> PolicyGenerationEvent:
    """Verify one signed ``synapse.policy-generation.v1`` event against pinned trust keys."""
    event = parse_policy_generation(document)
    if event.suite not in allowed_suites:
        raise ApprovalEnvelopeError(
            "suite_not_allowed", f"suite {event.suite!r} is not allowed by policy"
        )
    trusted = trust_keys.get(event.key_id)
    if trusted is None:
        raise ApprovalEnvelopeError(
            "unknown_policy_key", f"policy key_id {event.key_id!r} is not trusted"
        )
    if trusted.suite != event.suite:
        raise ApprovalEnvelopeError(
            "suite_mismatch",
            f"event suite {event.suite!r} does not match trusted key suite {trusted.suite!r}",
        )
    if not verify(
        event.suite,
        trusted.public,
        POLICY_GENERATION_DOMAIN,
        event.signed_bytes,
        event.signature_bytes,
    ):
        raise ApprovalEnvelopeError(
            "invalid_signature", "policy-generation signature verification failed"
        )
    return event
