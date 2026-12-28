# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — signed forensic evidence bundles (synapse.evidence-bundle.v1)
"""Export and offline-verify signed forensic evidence bundles from an event store.

Implements the ``forensic`` profile of ``synapse.evidence-bundle.v1``:

* A contiguous sequence range ``[from_seq, to_seq]`` with zero gaps.
* Two disclosure levels: ``authoritative`` (authoritative claim/release events
  disclosed, all other kinds carried as withheld stubs holding their RFC 6962
  ``leaf_hash``) and ``full`` (every event disclosed, requiring authenticated
  operator authorisation and journalling ``bundle_disclosed`` only on success).
* RFC 6962 inclusion proofs for every disclosed event and withheld stub bound
  to one checkpoint Merkle root.
* Restricted RFC 8785 canonical JSON preimage excluding ``signature`` and
  optional ``anchor_refs``, signed under :mod:`synapse_channel.core.signature_suite`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TypeGuard

from synapse_channel.core.acl import EVIDENCE, WOULD_ALLOW, AclPolicy, Target, evaluate_access
from synapse_channel.core.aef_canonical import AefCanonicalizationError, canonical_json
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.identity_namespace import project_of
from synapse_channel.core.journal import EventKind
from synapse_channel.core.merkle import (
    LEAF_PREFIX,
    InclusionProof,
    ProofTree,
    verify_inclusion,
)
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.protocol import JSONDepthError, loads_document
from synapse_channel.core.reproduce import AUTHORITATIVE_KINDS
from synapse_channel.core.signature_suite import (
    SignatureSuiteError,
    SuiteKey,
    TrustedKey,
    b64,
    require_available,
    unb64,
    verify,
)
from synapse_channel.core.waist_compatibility import (
    EnumPolicy,
    WaistCompatibilityError,
    WaistReaderSpec,
    read_waist_document,
)

CONTRACT_NAME = "synapse.evidence-bundle"
CONTRACT_MAJOR = 1
CONTRACT_ID = f"{CONTRACT_NAME}.v{CONTRACT_MAJOR}"
PROFILE_FORENSIC = "forensic"
SIGNATURE_DOMAIN = CONTRACT_ID

LEVEL_AUTHORITATIVE = "authoritative"
LEVEL_FULL = "full"
DISCLOSURE_LEVELS = frozenset({LEVEL_AUTHORITATIVE, LEVEL_FULL})

FULL_DISCLOSURE_TARGET = Target("evidence", "forensic-bundle-full")

FORBIDDEN_SECRET_KEYS = frozenset(
    {
        "ed25519_seed",
        "ml_dsa_seed",
        "row_mac_key",
        "dek",
        "escrow_share",
        "private_key",
        "signing_key",
        "key_material",
    }
)
"""Payload keys that indicate secret key material and must never enter a bundle."""

_HEX64 = re.compile(r"[0-9a-f]{64}")

_FORENSIC_SPEC = WaistReaderSpec(
    contract_name=CONTRACT_NAME,
    major=CONTRACT_MAJOR,
    known_fields=frozenset(
        {
            "profile",
            "scope",
            "level",
            "from_seq",
            "to_seq",
            "tree_size",
            "merkle_root",
            "entries",
            "signature",
            "anchor_refs",
            "cell_id",
        }
    ),
    required_fields=frozenset(
        {
            "profile",
            "scope",
            "level",
            "from_seq",
            "to_seq",
            "tree_size",
            "merkle_root",
            "entries",
            "signature",
        }
    ),
    enum_policies={"level": EnumPolicy(allowed=DISCLOSURE_LEVELS)},
)


class ForensicBundleError(SynapseError, ValueError):
    """Raised when forensic bundle export or verification fails closed."""

    code = "forensic_bundle"

    def __init__(self, message: str, *, reason: str = "invalid_bundle") -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class AnchorRef:
    """One opaque external time-anchor reference stored outside the signed preimage."""

    adapter: str
    version: str
    token: str

    def as_dict(self) -> dict[str, str]:
        """Return the JSON representation of this anchor reference."""
        return {"adapter": self.adapter, "version": self.version, "token": self.token}


@dataclass(frozen=True)
class VerifiedForensicBundle:
    """Verified summary returned after offline forensic bundle checks succeed."""

    scope: str
    level: str
    from_seq: int
    to_seq: int
    merkle_root: str
    tree_size: int
    entry_count: int
    disclosed_count: int
    stub_count: int
    bundle_digest: str
    key_id: str
    suite: str
    anchor_count: int


def _canonical_event_json(event: StoredEvent) -> str:
    """Return the exact JSON string that :mod:`core.merkle` hashes as a leaf."""
    canonical = {"seq": event.seq, "ts": event.ts, "kind": event.kind, "payload": event.payload}
    return json.dumps(canonical, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _event_leaf_hex(event_json: str) -> str:
    """Return the 64-hex RFC 6962 leaf hash of a canonical event JSON string."""
    return hashlib.sha256(LEAF_PREFIX + event_json.encode("utf-8")).hexdigest()


def _contains_secret_key(value: object) -> bool:
    """Return whether ``value`` contains any forbidden secret-key material key."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, Mapping):
            if any(isinstance(key, str) and key.lower() in FORBIDDEN_SECRET_KEYS for key in item):
                return True
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


def _is_non_empty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_exact_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_anchor_refs(raw: object) -> int:
    """Validate optional ``anchor_refs`` without feeding them into the signed preimage."""
    if raw is None:
        return 0
    if not isinstance(raw, list):
        raise ForensicBundleError("anchor_refs must be a list", reason="invalid_anchor_refs")
    for item in raw:
        if not isinstance(item, Mapping):
            raise ForensicBundleError("anchor_ref must be an object", reason="invalid_anchor_refs")
        if not all(_is_non_empty_str(item.get(k)) for k in ("adapter", "version", "token")):
            raise ForensicBundleError(
                "anchor_ref requires non-empty adapter, version, and token",
                reason="invalid_anchor_refs",
            )
    return len(raw)


def bundle_canonical_preimage(document: Mapping[str, object]) -> bytes:
    """Return restricted RFC 8785 bytes excluding ``signature`` and ``anchor_refs``."""
    unsigned = {k: v for k, v in document.items() if k not in ("signature", "anchor_refs")}
    try:
        return canonical_json(unsigned)
    except AefCanonicalizationError as exc:
        raise ForensicBundleError(
            f"bundle is not canonical AEF JSON: {exc}", reason="invalid_json"
        ) from exc


def bundle_digest(document: Mapping[str, object]) -> str:
    """Return the SHA-256 hex digest of the bundle's unsigned canonical preimage."""
    return hashlib.sha256(bundle_canonical_preimage(document)).hexdigest()


def _check_full_access(
    *,
    operator: str | None,
    acl_policy: AclPolicy | None,
    authenticated: bool,
) -> str:
    """Require an authenticated operator holding ``evidence`` on ``forensic-bundle-full``."""
    if not authenticated or not isinstance(operator, str) or not operator.strip():
        raise ForensicBundleError(
            "full forensic disclosure requires an authenticated operator",
            reason="not_authorised",
        )
    if acl_policy is None:
        raise ForensicBundleError(
            "full forensic disclosure requires an ACL policy", reason="not_authorised"
        )
    decision = evaluate_access(
        subject=operator,
        project=project_of(operator),
        permission=EVIDENCE,
        target=FULL_DISCLOSURE_TARGET,
        policy=acl_policy,
    )
    if decision.decision != WOULD_ALLOW:
        raise ForensicBundleError(
            "operator lacks full forensic disclosure grant", reason="not_authorised"
        )
    return operator


@dataclass
class _RangeReading:
    """The entries of one range, collected while the whole log passes into the tree.

    Attributes
    ----------
    from_seq : int | None
        First sequence of the range; ``None`` starts with the log.
    level : str
        Disclosure level of the bundle.
    entries : list[dict[str, object]], default=field(default_factory=list)
        Disclosed events and withheld stubs in log order, still without their proofs.
    holds_secret : bool, default=False
        Whether an event to disclose carries secret key material.
    """

    from_seq: int | None
    level: str
    entries: list[dict[str, object]] = field(default_factory=list)
    holds_secret: bool = False

    def passing(self, events: Iterable[StoredEvent]) -> Iterator[StoredEvent]:
        """Yield every event, and keep what the bundle carries of those in the range."""
        for event in events:
            if self.from_seq is None or event.seq >= self.from_seq:
                self._keep(event)
            yield event

    def _keep(self, event: StoredEvent) -> None:
        """Add the entry of one event; the text of a withheld event is not kept."""
        disclose = self.level == LEVEL_FULL or event.kind in AUTHORITATIVE_KINDS
        entry: dict[str, object] = {
            "seq": event.seq,
            "ts_ms": round(event.ts * 1000),
            "kind": event.kind,
            "stub": not disclose,
        }
        if disclose and _contains_secret_key(event.payload):
            self.holds_secret = True
        elif disclose:
            entry["event_json"] = _canonical_event_json(event)
        self.entries.append(entry)


def _check_requested_range(from_seq: int | None, to_seq: int | None) -> None:
    """Refuse a range that no log can hold, before the log is read."""
    given = [seq for seq in (from_seq, to_seq) if seq is not None]
    if any(not _is_exact_int(seq) or seq < 1 for seq in given) or given != sorted(given):
        raise ForensicBundleError("invalid sequence range", reason="invalid_range")


def _committed_range(
    tree: ProofTree, from_seq: int | None, to_seq: int | None, count: int
) -> tuple[int, int]:
    """Return the first and last sequence of the bundle, whose ``count`` events leave no gap."""
    if not tree.tree_size:
        raise ForensicBundleError("no events available to export", reason="empty_range")
    first, last = tree.bounds
    start = first if from_seq is None else from_seq
    end = last if to_seq is None else to_seq
    if end < start:
        raise ForensicBundleError("invalid sequence range", reason="invalid_range")
    if count != end - start + 1:
        raise ForensicBundleError("event range contains sequence gaps", reason="range_gap")
    return start, end


def _prove_entry(entry: dict[str, object], proof: InclusionProof) -> dict[str, object]:
    """Return ``entry`` with its leaf hash and its RFC 6962 audit path."""
    return {
        **entry,
        "leaf_hash": proof.leaf,
        "proof": {
            "index": proof.index,
            "tree_size": proof.tree_size,
            "path": list(proof.path),
        },
    }


def _read_range(
    store: EventStore, *, from_seq: int | None, to_seq: int | None, level: str
) -> tuple[ProofTree, int, int, list[dict[str, object]]]:
    """Read the log once; return its tree, both ends of the range and the proven entries."""
    _check_requested_range(from_seq, to_seq)
    reading = _RangeReading(from_seq=from_seq, level=level)
    events = store.iter_events(through_seq=to_seq, apply_row_quarantine=False)
    tree = ProofTree(reading.passing(events))
    start, end = _committed_range(tree, from_seq, to_seq, len(reading.entries))
    if reading.holds_secret:
        raise ForensicBundleError(
            "refusing to export secret key material in forensic bundle",
            reason="secret_material_present",
        )
    # The range ends where the tree ends, so its entries belong to the last leaves.
    offset = tree.tree_size - len(reading.entries)
    proven = [
        _prove_entry(entry, tree.proof_at(offset + place))
        for place, entry in enumerate(reading.entries)
    ]
    return tree, start, end, proven


def export_forensic_bundle(
    store: EventStore,
    *,
    scope: str,
    level: str,
    signing_key: SuiteKey,
    from_seq: int | None = None,
    to_seq: int | None = None,
    operator: str | None = None,
    acl_policy: AclPolicy | None = None,
    authenticated: bool = True,
    anchor_refs: Sequence[AnchorRef] = (),
    cell_id: str = "unassigned",
) -> dict[str, object]:
    """Export a signed ``synapse.evidence-bundle.v1`` (profile ``forensic``) from ``store``."""
    if not _is_non_empty_str(scope) or not _is_non_empty_str(cell_id):
        raise ForensicBundleError(
            "scope and cell_id must be non-empty text", reason="invalid_request"
        )
    if level not in DISCLOSURE_LEVELS:
        raise ForensicBundleError(f"unknown disclosure level {level!r}", reason="invalid_request")
    authorized_operator = ""
    if level == LEVEL_FULL:
        authorized_operator = _check_full_access(
            operator=operator, acl_policy=acl_policy, authenticated=authenticated
        )
    tree, start, end, entries = _read_range(store, from_seq=from_seq, to_seq=to_seq, level=level)
    document: dict[str, object] = {
        "contract": CONTRACT_ID,
        "profile": PROFILE_FORENSIC,
        "scope": scope,
        "level": level,
        "cell_id": cell_id,
        "from_seq": start,
        "to_seq": end,
        "tree_size": tree.tree_size,
        "merkle_root": tree.root,
        "entries": entries,
    }
    preimage = bundle_canonical_preimage(document)
    digest = hashlib.sha256(preimage).hexdigest()
    sig_bytes = signing_key.sign(SIGNATURE_DOMAIN, preimage)
    document["signature"] = {
        "suite": signing_key.suite,
        "key_id": signing_key.key_id(),
        "value": b64(sig_bytes),
    }
    if anchor_refs:
        encoded_anchors = [ref.as_dict() for ref in anchor_refs]
        _validate_anchor_refs(encoded_anchors)
        document["anchor_refs"] = encoded_anchors
    if level == LEVEL_FULL:
        store.append(
            EventKind.BUNDLE_DISCLOSED,
            {
                "scope": scope,
                "level": level,
                "from_seq": start,
                "to_seq": end,
                "operator": authorized_operator,
                "bundle_digest": digest,
            },
            durable=True,
        )
    return document


def _check_entry_proof(
    raw_proof: object,
    *,
    seq: int,
    tree_size: int,
    leaf_hex: str,
    merkle_root: str,
) -> None:
    """Verify an entry's RFC 6962 inclusion proof against the signed ``merkle_root``."""
    if not isinstance(raw_proof, Mapping):
        raise ForensicBundleError("entry proof must be an object", reason="invalid_inclusion_proof")
    index = raw_proof.get("index")
    proof_size = raw_proof.get("tree_size")
    raw_path = raw_proof.get("path")
    if (
        not _is_exact_int(index)
        or not _is_exact_int(proof_size)
        or proof_size != tree_size
        or not isinstance(raw_path, list)
        or not all(isinstance(node, str) for node in raw_path)
    ):
        raise ForensicBundleError(
            "malformed entry inclusion proof", reason="invalid_inclusion_proof"
        )
    proof = InclusionProof(
        seq=seq,
        index=int(index),
        tree_size=int(proof_size),
        leaf=leaf_hex,
        path=tuple(str(node) for node in raw_path),
        root=merkle_root,
    )
    if not verify_inclusion(proof):
        raise ForensicBundleError("entry inclusion proof failed", reason="invalid_inclusion_proof")


def _check_disclosed_event(event_json: object, *, seq: int, kind: str, leaf_hex: str) -> None:
    """Recompute and verify a disclosed entry's canonical event JSON and leaf hash."""
    if not isinstance(event_json, str) or not event_json:
        raise ForensicBundleError("disclosed entry missing event_json", reason="invalid_entry")
    try:
        parsed = loads_document(event_json)
    except JSONDepthError as exc:
        raise ForensicBundleError(
            "disclosed event_json exceeds the JSON depth limit", reason="invalid_entry"
        ) from exc
    except json.JSONDecodeError as exc:
        raise ForensicBundleError(
            "disclosed event_json is not JSON", reason="invalid_entry"
        ) from exc
    if (
        not isinstance(parsed, dict)
        or parsed.get("seq") != seq
        or parsed.get("kind") != kind
        or not isinstance(parsed.get("payload"), dict)
    ):
        raise ForensicBundleError("disclosed event metadata mismatch", reason="invalid_entry")
    if _contains_secret_key(parsed["payload"]):
        raise ForensicBundleError(
            "bundle contains secret key material", reason="secret_material_present"
        )
    recomputed = _event_leaf_hex(event_json)
    if not hmac.compare_digest(recomputed, leaf_hex):
        raise ForensicBundleError("disclosed event leaf hash mismatch", reason="leaf_hash_mismatch")


def _validate_one_entry(
    raw_entry: object,
    *,
    expected_seq: int,
    level: str,
    tree_size: int,
    merkle_root: str,
) -> bool:
    """Validate one bundle entry and return ``True`` when it is a withheld stub."""
    if not isinstance(raw_entry, Mapping):
        raise ForensicBundleError("bundle entry must be an object", reason="invalid_entry")
    seq = raw_entry.get("seq")
    if not _is_exact_int(seq) or seq != expected_seq:
        raise ForensicBundleError("bundle range has a sequence gap", reason="range_gap")
    kind = raw_entry.get("kind")
    ts_ms = raw_entry.get("ts_ms")
    stub = raw_entry.get("stub")
    leaf_hex = raw_entry.get("leaf_hash")
    if (
        not isinstance(kind, str)
        or not kind.strip()
        or not _is_exact_int(ts_ms)
        or not isinstance(stub, bool)
        or not isinstance(leaf_hex, str)
        or not _HEX64.fullmatch(leaf_hex)
    ):
        raise ForensicBundleError("malformed bundle entry metadata", reason="invalid_entry")
    if stub:
        if level == LEVEL_FULL or kind in AUTHORITATIVE_KINDS:
            raise ForensicBundleError(
                f"withheld stub not permitted for kind {kind!r} at level {level!r}",
                reason="forbidden_stub",
            )
        if "event_json" in raw_entry:
            raise ForensicBundleError(
                "stub entry must not carry event_json", reason="invalid_entry"
            )
    else:
        _check_disclosed_event(
            raw_entry.get("event_json"), seq=expected_seq, kind=kind, leaf_hex=leaf_hex
        )
    _check_entry_proof(
        raw_entry.get("proof"),
        seq=expected_seq,
        tree_size=tree_size,
        leaf_hex=leaf_hex,
        merkle_root=merkle_root,
    )
    return stub


def _validate_entries(
    raw_entries: object,
    *,
    from_seq: int,
    to_seq: int,
    level: str,
    tree_size: int,
    merkle_root: str,
) -> tuple[int, int]:
    """Verify contiguity, stub rules, leaf hashes, and inclusion proofs across all entries."""
    if not isinstance(raw_entries, list) or not raw_entries:
        raise ForensicBundleError("bundle entries must be a non-empty list", reason="range_gap")
    expected_count = to_seq - from_seq + 1
    if len(raw_entries) != expected_count:
        raise ForensicBundleError(
            "bundle entries do not span [from_seq, to_seq]", reason="range_gap"
        )
    disclosed = 0
    stubs = 0
    for offset, raw_entry in enumerate(raw_entries):
        is_stub = _validate_one_entry(
            raw_entry,
            expected_seq=from_seq + offset,
            level=level,
            tree_size=tree_size,
            merkle_root=merkle_root,
        )
        if is_stub:
            stubs += 1
        else:
            disclosed += 1
    return disclosed, stubs


def _verify_bundle_signature(
    raw_sig: object,
    *,
    preimage: bytes,
    trusted_keys: Mapping[str, TrustedKey],
) -> tuple[str, str]:
    """Verify the bundle's signature-suite envelope against ``trusted_keys``."""
    if not isinstance(raw_sig, Mapping):
        raise ForensicBundleError("bundle signature must be an object", reason="invalid_signature")
    suite = raw_sig.get("suite")
    key_id = raw_sig.get("key_id")
    value = raw_sig.get("value")
    if not isinstance(suite, str) or not suite or not isinstance(key_id, str) or not key_id:
        raise ForensicBundleError("malformed bundle signature fields", reason="invalid_signature")
    try:
        require_available(suite)
    except SignatureSuiteError as exc:
        raise ForensicBundleError(str(exc), reason="unknown_signature_suite") from exc
    trusted = trusted_keys.get(key_id)
    if trusted is None or trusted.suite != suite:
        raise ForensicBundleError(
            f"untrusted bundle signing key {key_id!r}", reason="untrusted_key"
        )
    try:
        sig_bytes = unb64(value, "signature.value")
        ok = verify(suite, trusted.public, SIGNATURE_DOMAIN, preimage, sig_bytes)
    except SignatureSuiteError as exc:
        raise ForensicBundleError(str(exc), reason="invalid_signature") from exc
    if not ok:
        raise ForensicBundleError(
            "bundle signature verification failed", reason="invalid_signature"
        )
    return suite, key_id


def verify_forensic_bundle(
    document: object,
    trusted_keys: Mapping[str, TrustedKey],
) -> VerifiedForensicBundle:
    """Verify a ``synapse.evidence-bundle.v1`` forensic bundle completely offline."""
    if not isinstance(document, Mapping):
        raise ForensicBundleError("bundle must be an object", reason="invalid_bundle")
    try:
        waist = read_waist_document(document, _FORENSIC_SPEC)
    except WaistCompatibilityError as exc:
        raise ForensicBundleError(str(exc), reason="waist_compatibility") from exc
    known = waist.known
    if known.get("profile") != PROFILE_FORENSIC:
        raise ForensicBundleError(
            f"unsupported evidence-bundle profile {known.get('profile')!r}",
            reason="unsupported_profile",
        )
    scope = known.get("scope")
    level = waist.enum_resolutions["level"]
    from_seq = known.get("from_seq")
    to_seq = known.get("to_seq")
    tree_size = known.get("tree_size")
    merkle_root = known.get("merkle_root")
    if (
        not isinstance(scope, str)
        or not scope.strip()
        or not _is_exact_int(from_seq)
        or not _is_exact_int(to_seq)
        or not _is_exact_int(tree_size)
        or from_seq < 1
        or to_seq < from_seq
        or tree_size < to_seq - from_seq + 1
        or not isinstance(merkle_root, str)
        or not _HEX64.fullmatch(merkle_root)
    ):
        raise ForensicBundleError("malformed forensic bundle header", reason="invalid_header")

    anchor_count = _validate_anchor_refs(known.get("anchor_refs"))
    disclosed, stubs = _validate_entries(
        known.get("entries"),
        from_seq=from_seq,
        to_seq=to_seq,
        level=level,
        tree_size=tree_size,
        merkle_root=merkle_root,
    )
    preimage = bundle_canonical_preimage(document)
    suite, key_id = _verify_bundle_signature(
        known.get("signature"), preimage=preimage, trusted_keys=trusted_keys
    )
    return VerifiedForensicBundle(
        scope=scope,
        level=level,
        from_seq=int(from_seq),
        to_seq=int(to_seq),
        merkle_root=merkle_root,
        tree_size=int(tree_size),
        entry_count=disclosed + stubs,
        disclosed_count=disclosed,
        stub_count=stubs,
        bundle_digest=hashlib.sha256(preimage).hexdigest(),
        key_id=key_id,
        suite=suite,
        anchor_count=anchor_count,
    )
