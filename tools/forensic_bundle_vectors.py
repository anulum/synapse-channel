#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — cross-language golden vectors for forensic evidence bundles
"""Generate and verify ``tests/fixtures/waist/forensic_bundle_v1_vectors.json``."""

from __future__ import annotations

import argparse
import copy
import json
import tempfile
from pathlib import Path
from typing import Any

from synapse_channel.core.acl import EVIDENCE, AclPolicy, AclRule
from synapse_channel.core.forensic_bundle import (
    LEVEL_AUTHORITATIVE,
    LEVEL_FULL,
    AnchorRef,
    ForensicBundleError,
    bundle_digest,
    export_forensic_bundle,
    verify_forensic_bundle,
)
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.signature_suite import SUITE_ED25519, SuiteKey, TrustedKey

FIXTURE = (
    Path(__file__).resolve().parent.parent
    / "tests"
    / "fixtures"
    / "waist"
    / "forensic_bundle_v1_vectors.json"
)
_SEED = bytes([0x41 + (i % 16) for i in range(32)])


def _seed_store(db_path: Path) -> EventStore:
    """Populate a deterministic three-event store mixing authoritative and chat kinds."""
    store = EventStore(db_path)
    store.append(
        EventKind.CLAIM,
        {"task_id": "T-1", "owner": "PROJ/alice"},
        ts=1700000001.0,
        durable=True,
    )
    store.append(
        EventKind.CHAT,
        {"sender": "PROJ/alice", "target": "all", "payload": "hi"},
        ts=1700000002.0,
        durable=True,
    )
    store.append(EventKind.RELEASE, {"task_id": "T-1"}, ts=1700000003.0, durable=True)
    return store


def _case(
    name: str, expected_ok: bool, expected_reason: str, bundle: dict[str, Any], digest: str = ""
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": name,
        "expected_ok": expected_ok,
        "expected_reason": expected_reason,
        "bundle": bundle,
    }
    if digest:
        out["expected_digest"] = digest
    return out


def _negative_cases(
    auth_bundle: dict[str, Any], full_bundle: dict[str, Any]
) -> list[dict[str, Any]]:
    """Build deterministic negative cases covering every forensic bundle invariant."""
    tampered = copy.deepcopy(auth_bundle)
    tampered["entries"][0]["event_json"] = tampered["entries"][0]["event_json"].replace(
        "PROJ/alice", "PROJ/mallory"
    )
    gapped = copy.deepcopy(auth_bundle)
    gapped["entries"] = [gapped["entries"][0], gapped["entries"][2]]
    stub_full = copy.deepcopy(full_bundle)
    stub_full["entries"][1]["stub"] = True
    stub_full["entries"][1].pop("event_json", None)
    bad_leaf = copy.deepcopy(auth_bundle)
    old = str(bad_leaf["entries"][1]["leaf_hash"])
    bad_leaf["entries"][1]["leaf_hash"] = ("0" if old[0] != "0" else "1") + old[1:]
    bad_suite = copy.deepcopy(auth_bundle)
    bad_suite["signature"]["suite"] = "sphincs-future-v9"
    bad_crit = copy.deepcopy(auth_bundle)
    bad_crit["critical"] = ["future_required_extension"]
    return [
        _case("tampered_disclosed_event", False, "leaf_hash_mismatch", tampered),
        _case("gap_in_sequence_range", False, "range_gap", gapped),
        _case("stub_inside_full_level", False, "forbidden_stub", stub_full),
        _case("mutated_stub_leaf_hash", False, "invalid_inclusion_proof", bad_leaf),
        _case("unknown_signature_suite", False, "unknown_signature_suite", bad_suite),
        _case("unknown_critical_extension", False, "waist_compatibility", bad_crit),
    ]


def _export_positive_bundles(
    key: SuiteKey,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    policy = AclPolicy(rules=[AclRule(EVIDENCE, "evidence", "forensic-bundle-full", "OPS", "op")])
    with tempfile.TemporaryDirectory() as tmp:
        store = _seed_store(Path(tmp) / "vec.db")
        try:
            auth_plain = export_forensic_bundle(
                store,
                scope="task:T-1",
                level=LEVEL_AUTHORITATIVE,
                signing_key=key,
                from_seq=1,
                to_seq=3,
            )
            auth_anchored = export_forensic_bundle(
                store,
                scope="task:T-1",
                level=LEVEL_AUTHORITATIVE,
                signing_key=key,
                from_seq=1,
                to_seq=3,
                anchor_refs=(AnchorRef("rfc3161", "1", "opaque-tsa-token"),),
            )
            full_bundle = export_forensic_bundle(
                store,
                scope="task:T-1",
                level=LEVEL_FULL,
                signing_key=key,
                from_seq=1,
                to_seq=3,
                operator="OPS/auditor",
                acl_policy=policy,
            )
        finally:
            store.close()
    return auth_plain, auth_anchored, full_bundle


def build_fixture() -> dict[str, Any]:
    """Generate the complete deterministic forensic-bundle golden vector fixture."""
    key = SuiteKey(SUITE_ED25519, _SEED)
    auth_plain, auth_anchored, full_bundle = _export_positive_bundles(key)
    auth_digest = bundle_digest(auth_plain)
    full_digest = bundle_digest(full_bundle)
    cases = [
        _case("authoritative_valid_no_anchors", True, "verified", auth_plain, auth_digest),
        _case("authoritative_valid_with_anchors", True, "verified", auth_anchored, auth_digest),
        _case("full_valid", True, "verified", full_bundle, full_digest),
        *_negative_cases(auth_plain, full_bundle),
    ]
    return {
        "schema": "synapse.forensic-bundle-vectors.v1",
        "keys": [
            {
                "key_id": key.key_id(),
                "suite": key.suite,
                "public_key_hex": key.public_bytes().hex(),
            }
        ],
        "cases": cases,
    }


def check_fixture() -> bool:
    """Verify the checked-in golden fixture matches deterministic generation and Python checks."""
    expected = build_fixture()
    actual = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if actual != expected:
        return False
    trusted = {
        str(k["key_id"]): TrustedKey(str(k["suite"]), bytes.fromhex(str(k["public_key_hex"])))
        for k in actual["keys"]
    }
    for tc in actual["cases"]:
        if tc["expected_ok"]:
            res = verify_forensic_bundle(tc["bundle"], trusted)
            if res.bundle_digest != tc["expected_digest"]:
                return False
        else:
            try:
                verify_forensic_bundle(tc["bundle"], trusted)
                return False
            except ForensicBundleError as exc:
                if exc.reason != tc["expected_reason"]:
                    return False
    return True


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``--write`` or ``--check``."""
    parser = argparse.ArgumentParser(description="Generate or check forensic bundle vectors.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if args.write:
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(
            json.dumps(build_fixture(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return 0
    return 0 if check_fixture() else 1


if __name__ == "__main__":
    raise SystemExit(main())
