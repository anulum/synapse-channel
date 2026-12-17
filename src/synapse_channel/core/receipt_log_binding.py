# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — release-receipt content digest and coordination-log binding
"""Bind release receipts into the durable coordination log and verify inclusion.

Even when a release receipt carries a hub signature over its whole body, an
off-log signature alone does not prove the hub ever recorded that receipt in its
append-only journal. This module closes that gap with a two-layer acyclic binding:

1. :func:`receipt_content_digest` hashes the receipt's canonical content bytes
   (excluding only the four post-journaling verification attachments:
   ``merkle``, ``merkle_signature``, ``body_signature``, and ``log_binding``)
   under :data:`RECEIPT_CONTENT_DOMAIN`. Every other field — including
   ``evidence``, commands, artefacts, Git state, and unknown fields — stays
   covered.
2. The hub journals a digest-only ``release_receipt_binding`` row at monotonic
   sequence ``seq``, computes the RFC 6962 Merkle commitment through ``seq``
   and an inclusion proof for ``seq``, and the receipt carries both in
   ``verification.merkle`` and ``verification.log_binding``.

:func:`check_receipt_log_binding` verifies the content digest, prefix bounds,
and RFC 6962 inclusion proof (offline and online), and when given a coordination
event store confirms the committed journal row matches the receipt's digest,
task id, owner, and leaf hash.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, TypeGuard

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.identity_namespace import project_of
from synapse_channel.core.journal import EventKind, record_release_receipt_binding
from synapse_channel.core.merkle import (
    InclusionProof,
    MerkleRoot,
    RunningRoot,
    build_proof,
    leaf_hash,
    proof_from_json,
    proof_to_json,
    root_to_json,
    verify_inclusion,
    verify_root,
)
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.persistence_reader import EventLogReader, ReadableEventLog
from synapse_channel.core.receipt_signing import ReceiptSigningError

RECEIPT_CONTENT_DOMAIN = b"synapse-channel:release-receipt-content:v1\n"
"""Domain-separation prefix hashed with canonical receipt content bytes."""

RECEIPT_CONTENT_PROFILE = "synapse.release-receipt.content.v1"
"""Profile identifier recorded in journal rows and ``verification.log_binding``."""

RECEIPT_LOG_BINDING_VERSION = 1
"""Schema version of ``verification.log_binding`` and journal binding rows."""

UNBOUND_REASON = (
    "receipt is not bound into the coordination log; re-create it with "
    "`synapse verify-release --uri` or `--merkle-db --bind-log`"
)
"""Reason given when a receipt checked against a log carries no log binding."""

_POST_BINDING_VERIFICATION_KEYS = frozenset(
    {"merkle", "merkle_signature", "body_signature", "log_binding"}
)
_HEX_64 = re.compile(r"[0-9a-f]{64}")
_GIT_HEX = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_MAX_ID_CHARS = 256


class ReceiptLogBindingError(SynapseError, ValueError):
    """A release-receipt log-binding request or local binding failed validation."""

    code = "receipt_log_binding"


class ReceiptLogBindingCheck(NamedTuple):
    """Outcome of verifying a release receipt's coordination-log binding.

    Attributes
    ----------
    status : str
        ``"pass"`` when the content digest, prefix bounds, RFC 6962 inclusion
        proof, and (when a store is given) journal row all match; ``"fail"`` on
        any mismatch or malformed envelope; ``"unbound"`` when checked against a
        store and ``verification.log_binding`` is absent; ``"not_applicable"``
        when checked offline without a binding envelope.
    reason : str
        One-line explanation of the verdict.
    seq : int, default=0
        Journal sequence from ``verification.log_binding``, or ``0`` if absent.
    receipt_digest : str, default=""
        Recomputed or recorded content digest when available; empty otherwise.
    """

    status: str
    reason: str
    seq: int = 0
    receipt_digest: str = ""


def _is_strict_int(value: object) -> TypeGuard[int]:
    return type(value) is int


def _is_hex_64(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and _HEX_64.fullmatch(value) is not None


def _is_valid_git_ref(value: object) -> bool:
    if not isinstance(value, str):
        return False
    return value == "" or _GIT_HEX.fullmatch(value) is not None


def _valid_bounded_id(value: object, *, field: str) -> str:
    if not isinstance(value, str):
        raise ReceiptLogBindingError(f"{field} must be a non-empty string")
    cleaned = value.strip()
    if not cleaned or cleaned != value or len(cleaned) > _MAX_ID_CHARS:
        raise ReceiptLogBindingError(
            f"{field} must be a trimmed non-empty string of at most {_MAX_ID_CHARS} characters"
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ReceiptLogBindingError(f"{field} must not contain control characters")
    return cleaned


def canonical_receipt_content_bytes(receipt: Mapping[str, object]) -> bytes:
    """Return the domain-separated canonical JSON bytes hashed for log binding.

    Only the four post-journaling verification keys (``merkle``,
    ``merkle_signature``, ``body_signature``, and ``log_binding``) are removed
    from ``verification``. Every other field, including ``evidence`` and any
    unknown fields, remains covered.

    Parameters
    ----------
    receipt : Mapping[str, object]
        Receipt whose content is canonicalised; it is not modified.

    Returns
    -------
    bytes
        The domain label followed by the canonical content.

    Raises
    ------
    ReceiptSigningError
        When the receipt holds NaN, Infinity, non-JSON values, or lone surrogates.
    """
    content = copy.deepcopy(dict(receipt))
    verification = content.get("verification")
    if isinstance(verification, Mapping):
        stripped = {
            key: value
            for key, value in verification.items()
            if key not in _POST_BINDING_VERIFICATION_KEYS
        }
        content["verification"] = stripped
    try:
        encoded = json.dumps(
            content,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ReceiptSigningError(f"receipt content cannot be canonicalised: {exc}") from exc
    return RECEIPT_CONTENT_DOMAIN + encoded


def receipt_content_digest(receipt: Mapping[str, object]) -> str:
    """Return the 64-char lowercase hex SHA-256 content digest of ``receipt``."""
    return hashlib.sha256(canonical_receipt_content_bytes(receipt)).hexdigest()


def build_log_binding_envelope(
    *,
    seq: int,
    receipt_digest: str,
    inclusion_proof: InclusionProof,
) -> dict[str, object]:
    """Build the validated ``verification.log_binding`` JSON mapping."""
    if not _is_strict_int(seq) or seq <= 0:
        raise ReceiptLogBindingError("log binding seq must be a positive integer")
    if not _is_hex_64(receipt_digest):
        raise ReceiptLogBindingError("receipt_digest must be 64 lowercase hex characters")
    return {
        "version": RECEIPT_LOG_BINDING_VERSION,
        "event_kind": EventKind.RELEASE_RECEIPT_BINDING,
        "digest_profile": RECEIPT_CONTENT_PROFILE,
        "receipt_digest": receipt_digest,
        "seq": seq,
        "inclusion_proof": proof_to_json(inclusion_proof),
    }


def build_root_from_log(log: ReadableEventLog, *, through_seq: int) -> MerkleRoot:
    """Compute the RFC 6962 Merkle root of ``log`` through ``through_seq``."""
    running = RunningRoot()
    for event in log.iter_events(through_seq=through_seq):
        running.add(event)
    return running.commit(through_seq=through_seq)


def build_proof_from_log(
    log: ReadableEventLog, seq: int, *, through_seq: int
) -> InclusionProof | None:
    """Build an RFC 6962 inclusion proof for ``seq`` within ``log`` through ``through_seq``."""
    events = tuple(log.iter_events(through_seq=through_seq))
    return build_proof(events, seq, through_seq=through_seq)


def parse_release_receipt_record_request(
    data: Mapping[str, Any], *, sender: str
) -> dict[str, object]:
    """Validate a hub ``release_receipt_record`` frame and return its journal payload.

    Enforces strict digest formatting, bounded identifiers, owner-matches-sender
    provenance, and project-namespace agreement on namespaced task ids.
    """
    profile = data.get("digest_profile")
    if profile != RECEIPT_CONTENT_PROFILE:
        raise ReceiptLogBindingError(f"unsupported receipt digest_profile: {profile!r}")
    receipt_digest = data.get("receipt_digest")
    if not _is_hex_64(receipt_digest):
        raise ReceiptLogBindingError("receipt_digest must be 64 lowercase hex characters")
    task_id = _valid_bounded_id(data.get("task_id"), field="task_id")
    owner = _valid_bounded_id(data.get("owner"), field="owner")
    if owner != sender:
        raise ReceiptLogBindingError("release receipt owner must match authenticated sender")
    task_project = project_of(task_id)
    if task_project and project_of(sender) != task_project:
        raise ReceiptLogBindingError(
            f"sender {sender!r} may not bind a receipt in foreign project {task_project!r}"
        )
    git_head = data.get("git_head", "")
    git_tree = data.get("git_tree", "")
    if not _is_valid_git_ref(git_head) or not _is_valid_git_ref(git_tree):
        raise ReceiptLogBindingError("git_head and git_tree must be empty or lowercase hex hashes")
    return {
        "version": RECEIPT_LOG_BINDING_VERSION,
        "digest_profile": RECEIPT_CONTENT_PROFILE,
        "receipt_digest": receipt_digest,
        "task_id": task_id,
        "owner": owner,
        "git_head": git_head,
        "git_tree": git_tree,
    }


def bind_receipt_to_local_store(
    receipt: Mapping[str, object],
    db_path: str | Path,
    *,
    recorder: str,
    key_file: str | Path | None = None,
) -> tuple[dict[str, object], dict[str, object]]:
    """Journal ``receipt`` into a stopped local event store and return binding artifacts.

    Parameters
    ----------
    receipt : Mapping[str, object]
        Base verified release receipt without post-journaling verification fields.
    db_path : str | Path
        Existing local SQLite event store.
    recorder : str
        Identity recorded as the local binder.
    key_file : str | Path | None, default=None
        Optional SQLCipher key file for an encrypted event store.

    Returns
    -------
    tuple[dict[str, object], dict[str, object]]
        ``(merkle_json, log_binding_json)`` ready to attach to ``receipt["verification"]``.

    Raises
    ------
    ValueError
        If the event store does not exist.
    ReceiptLogBindingError
        If no inclusion proof can be built for the journalled receipt.
    """
    path = Path(db_path)
    if not path.exists():
        raise ValueError(f"missing event store: {path}")
    digest = receipt_content_digest(receipt)
    verification = receipt.get("verification")
    git_head = verification.get("git_head", "") if isinstance(verification, Mapping) else ""
    git_tree = verification.get("git_tree", "") if isinstance(verification, Mapping) else ""
    sender = _valid_bounded_id(recorder, field="recorder")
    payload = parse_release_receipt_record_request(
        {
            "digest_profile": RECEIPT_CONTENT_PROFILE,
            "receipt_digest": digest,
            "task_id": receipt.get("task_id"),
            "owner": receipt.get("owner"),
            "git_head": git_head,
            "git_tree": git_tree,
        },
        sender=sender,
    )
    payload["recorder"] = sender
    payload["recorder_sha256"] = hashlib.sha256(sender.encode("utf-8")).hexdigest()
    payload["credential_principal_sha256"] = hashlib.sha256(
        f"local-store:{sender}".encode()
    ).hexdigest()
    store = EventStore(path, key_file=key_file)
    try:
        seq = record_release_receipt_binding(store, payload)
        merkle = build_root_from_log(store, through_seq=seq)
        proof = build_proof_from_log(store, seq, through_seq=seq)
        if proof is None:
            raise ReceiptLogBindingError(f"could not build inclusion proof for seq {seq}")
    finally:
        store.close()
    return (
        root_to_json(merkle),
        build_log_binding_envelope(seq=seq, receipt_digest=digest, inclusion_proof=proof),
    )


def _extract_merkle_bounds(
    verification: Mapping[str, object],
) -> tuple[str, int, int, int] | ReceiptLogBindingCheck:
    merkle = verification.get("merkle")
    if not isinstance(merkle, Mapping):
        return ReceiptLogBindingCheck(
            status="fail",
            reason="log binding requires a valid verification.merkle commitment",
        )
    root = merkle.get("root")
    first_seq = merkle.get("first_seq")
    last_seq = merkle.get("last_seq")
    tree_size = merkle.get("tree_size")
    if (
        not _is_hex_64(root)
        or not _is_strict_int(first_seq)
        or not _is_strict_int(last_seq)
        or not _is_strict_int(tree_size)
        or tree_size <= 0
    ):
        return ReceiptLogBindingCheck(
            status="fail",
            reason="verification.merkle is malformed for log-binding verification",
        )
    return root, first_seq, last_seq, tree_size


def _validate_binding_envelope(
    receipt: Mapping[str, object],
    envelope: object,
    verification: Mapping[str, object],
) -> tuple[int, str, InclusionProof] | ReceiptLogBindingCheck:
    if not isinstance(envelope, Mapping):
        return ReceiptLogBindingCheck(status="fail", reason="log_binding is not an object")
    if (
        envelope.get("version") != RECEIPT_LOG_BINDING_VERSION
        or envelope.get("event_kind") != EventKind.RELEASE_RECEIPT_BINDING
        or envelope.get("digest_profile") != RECEIPT_CONTENT_PROFILE
    ):
        return ReceiptLogBindingCheck(
            status="fail",
            reason="log_binding has an unsupported version, event_kind, or digest_profile",
        )
    seq = envelope.get("seq")
    if not _is_strict_int(seq) or seq <= 0:
        return ReceiptLogBindingCheck(
            status="fail", reason="log_binding seq must be a positive integer"
        )
    recorded_digest = envelope.get("receipt_digest")
    if not _is_hex_64(recorded_digest):
        return ReceiptLogBindingCheck(
            status="fail", reason="log_binding receipt_digest is malformed", seq=seq
        )
    try:
        expected_digest = receipt_content_digest(receipt)
    except ReceiptSigningError as exc:
        return ReceiptLogBindingCheck(
            status="fail", reason=f"receipt content cannot be canonicalised: {exc}", seq=seq
        )
    if not hmac.compare_digest(recorded_digest, expected_digest):
        return ReceiptLogBindingCheck(
            status="fail",
            reason="receipt content digest does not match log_binding.receipt_digest",
            seq=seq,
            receipt_digest=expected_digest,
        )
    bounds = _extract_merkle_bounds(verification)
    if isinstance(bounds, ReceiptLogBindingCheck):
        return bounds
    merkle_root, first_seq, last_seq, tree_size = bounds
    if seq < first_seq or seq > last_seq:
        return ReceiptLogBindingCheck(
            status="fail",
            reason=(f"log_binding seq {seq} lies outside committed prefix {first_seq}..{last_seq}"),
            seq=seq,
            receipt_digest=expected_digest,
        )
    return _validate_inclusion_proof(
        envelope.get("inclusion_proof"),
        seq=seq,
        tree_size=tree_size,
        merkle_root=merkle_root,
        receipt_digest=expected_digest,
    )


def _validate_inclusion_proof(
    raw_proof: object,
    *,
    seq: int,
    tree_size: int,
    merkle_root: str,
    receipt_digest: str,
) -> tuple[int, str, InclusionProof] | ReceiptLogBindingCheck:
    if not isinstance(raw_proof, Mapping):
        return ReceiptLogBindingCheck(
            status="fail",
            reason="log_binding is missing an inclusion_proof object",
            seq=seq,
            receipt_digest=receipt_digest,
        )
    try:
        proof = proof_from_json(dict(raw_proof))
    except ValueError as exc:
        return ReceiptLogBindingCheck(
            status="fail",
            reason=f"log_binding inclusion_proof is malformed: {exc}",
            seq=seq,
            receipt_digest=receipt_digest,
        )
    if (
        proof.seq != seq
        or proof.tree_size != tree_size
        or not verify_root(proof.root, merkle_root)
        or not verify_inclusion(proof)
    ):
        return ReceiptLogBindingCheck(
            status="fail",
            reason="log_binding inclusion proof does not verify against the committed root",
            seq=seq,
            receipt_digest=receipt_digest,
        )
    return seq, receipt_digest, proof


def _read_event_at_seq(
    db_path: str | Path, seq: int, *, key_file: str | Path | None = None
) -> StoredEvent | None:
    path = Path(db_path)
    if not path.exists():
        raise ValueError(f"missing event store: {path}")
    reader = EventLogReader(path, key_file=key_file)
    try:
        return next(iter(reader.iter_events(after_seq=seq - 1, through_seq=seq)), None)
    finally:
        reader.close()


def _verify_stored_binding_row(
    event: StoredEvent | None,
    *,
    receipt: Mapping[str, object],
    seq: int,
    expected_digest: str,
    proof: InclusionProof,
) -> ReceiptLogBindingCheck:
    if event is None:
        return ReceiptLogBindingCheck(
            status="fail",
            reason=f"coordination log contains no event at seq {seq}",
            seq=seq,
            receipt_digest=expected_digest,
        )
    if event.kind != EventKind.RELEASE_RECEIPT_BINDING:
        return ReceiptLogBindingCheck(
            status="fail",
            reason=(
                f"event at seq {seq} is {event.kind!r}, not {EventKind.RELEASE_RECEIPT_BINDING!r}"
            ),
            seq=seq,
            receipt_digest=expected_digest,
        )
    payload = event.payload
    stored_digest = payload.get("receipt_digest")
    if (
        payload.get("version") != RECEIPT_LOG_BINDING_VERSION
        or payload.get("digest_profile") != RECEIPT_CONTENT_PROFILE
        or not _is_hex_64(stored_digest)
        or not hmac.compare_digest(str(stored_digest), expected_digest)
    ):
        return ReceiptLogBindingCheck(
            status="fail",
            reason=f"journaled binding at seq {seq} does not match this receipt's content digest",
            seq=seq,
            receipt_digest=expected_digest,
        )
    if payload.get("task_id") != receipt.get("task_id") or payload.get("owner") != receipt.get(
        "owner"
    ):
        return ReceiptLogBindingCheck(
            status="fail",
            reason=f"journaled binding at seq {seq} does not match receipt task_id or owner",
            seq=seq,
            receipt_digest=expected_digest,
        )
    if not hmac.compare_digest(leaf_hash(event).hex(), proof.leaf):
        return ReceiptLogBindingCheck(
            status="fail",
            reason=f"journaled row leaf hash at seq {seq} does not match inclusion proof",
            seq=seq,
            receipt_digest=expected_digest,
        )
    return ReceiptLogBindingCheck(
        status="pass",
        reason=(
            f"receipt digest bound into coordination log at seq {seq} "
            "and proven in committed prefix"
        ),
        seq=seq,
        receipt_digest=expected_digest,
    )


def check_receipt_log_binding(
    receipt: Mapping[str, object],
    db_path: str | Path | None = None,
    *,
    key_file: str | Path | None = None,
) -> ReceiptLogBindingCheck:
    """Verify a release receipt's coordination-log binding online or offline.

    When ``db_path`` is supplied, an absent ``verification.log_binding`` returns
    ``status="unbound"`` (whether or not ``verification.merkle`` is present),
    and a present binding is verified against both its RFC 6962 inclusion proof
    and the persisted journal row at ``seq``. When ``db_path`` is ``None``, an
    absent binding returns ``status="not_applicable"``, while any present
    binding is verified offline against its content digest, prefix bounds, and
    RFC 6962 inclusion proof.
    """
    raw_verification = receipt.get("verification")
    verification: Mapping[str, object] = (
        raw_verification if isinstance(raw_verification, Mapping) else {}
    )
    envelope = verification.get("log_binding")
    if envelope is None:
        if db_path is not None:
            return ReceiptLogBindingCheck(status="unbound", reason=UNBOUND_REASON)
        return ReceiptLogBindingCheck(
            status="not_applicable", reason="receipt carries no coordination-log binding"
        )
    validated = _validate_binding_envelope(receipt, envelope, verification)
    if isinstance(validated, ReceiptLogBindingCheck):
        return validated
    seq, expected_digest, proof = validated
    if db_path is None:
        return ReceiptLogBindingCheck(
            status="pass",
            reason=(
                f"receipt content digest and RFC 6962 inclusion proof at seq {seq} "
                "verify against the recorded Merkle root"
            ),
            seq=seq,
            receipt_digest=expected_digest,
        )
    event = _read_event_at_seq(db_path, seq, key_file=key_file)
    return _verify_stored_binding_row(
        event,
        receipt=receipt,
        seq=seq,
        expected_digest=expected_digest,
        proof=proof,
    )
