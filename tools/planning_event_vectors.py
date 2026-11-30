#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — planning-event v1 golden vectors
"""Write and check the frozen ``synapse.planning-event.v1`` vectors.

The seed is fixed, so the public key and the signatures do not move.
TypeScript checks the same frozen bytes.
"""

from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from synapse_channel.contracts.planning_event import (
    event_digest,
    read_chain,
    rebuild_index,
    signed_message,
)
from synapse_channel.core.aef_canonical import canonical_json
from synapse_channel.core.signature_suite import SUITE_ED25519, SuiteKey, b64, preimage

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "waist" / "planning_event_v1_vectors.json"
SEED = bytes(range(1, 33))
ITEM = "ACAACS:SYNAPSE-CHANNEL:PLAN-0001"
CREATED_ID = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
DERIVED_ID = "01ARZ3NDEKTSV4RRFFQ69G5FAW"
DIGEST = "ab" * 32


def _sign(key: SuiteKey, document: dict[str, Any]) -> dict[str, Any]:
    signature = key.sign("synapse.planning-event.v1", signed_message(document))
    signed = dict(document)
    signed["signature"] = {
        "suite": key.suite,
        "key_id": key.key_id(),
        "signature": b64(signature),
    }
    return signed


def _entry(document: dict[str, Any]) -> dict[str, str | dict[str, Any]]:
    message = signed_message(document)
    full = canonical_json(document)
    return {
        "document": document,
        "canonical_signed_hex": message.hex(),
        "preimage_hex": preimage(SUITE_ED25519, "synapse.planning-event.v1", message).hex(),
        "canonical_full_hex": full.hex(),
        "digest": event_digest(document),
    }


def _created(key: SuiteKey) -> dict[str, Any]:
    return _sign(
        key,
        {
            "contract": "synapse.planning-event.v1",
            "id": CREATED_ID,
            "item": ITEM,
            "kind": "created",
            "schema_version": 1,
            "prev": None,
            "author": "H/operator",
            "at_ms": 1_700_000_000_000,
            "body": {"title": "spine"},
            "refs": ["task:T-1"],
        },
    )


def _derived(key: SuiteKey, previous: dict[str, Any]) -> dict[str, Any]:
    return _sign(
        key,
        {
            "contract": "synapse.planning-event.v1",
            "id": DERIVED_ID,
            "item": ITEM,
            "kind": "state_derived",
            "schema_version": 1,
            "prev": event_digest(previous),
            "author": "H/operator",
            "at_ms": 1_700_000_000_001,
            "body": {"derivation": {"source": "core", "digests": [DIGEST]}},
            "refs": ["task:T-1"],
        },
    )


def build() -> dict[str, Any]:
    """Return the frozen vector document."""
    key = SuiteKey(SUITE_ED25519, SEED)
    created = _created(key)
    derived = _derived(key, created)
    broken = copy.deepcopy(derived)
    broken["prev"] = "00" * 32
    broken = _sign(
        key, {key_name: value for key_name, value in broken.items() if key_name != "signature"}
    )
    underived = _sign(
        key,
        {
            "contract": "synapse.planning-event.v1",
            "id": DERIVED_ID,
            "item": ITEM,
            "kind": "state_derived",
            "schema_version": 1,
            "prev": event_digest(created),
            "author": "H/operator",
            "at_ms": 1_700_000_000_002,
            "body": {"title": "typed in"},
            "refs": [],
        },
    )
    unsigned = {key_name: value for key_name, value in created.items() if key_name != "signature"}
    chain = read_chain([created, derived], {key.key_id(): (key.suite, key.public_bytes())})
    index = rebuild_index(chain)
    return {
        "contract": "synapse.planning-event.v1",
        "suite": key.suite,
        "key_id": key.key_id(),
        "public_key_b64": base64.standard_b64encode(key.public_bytes()).decode("ascii"),
        "events": [_entry(created), _entry(derived)],
        "index_sha256": hashlib.sha256(index).hexdigest(),
        "negatives": [
            {"name": "unsigned", "document": unsigned},
            {"name": "broken_prev", "document": broken, "previous_digest": event_digest(created)},
            {"name": "underived", "document": underived},
        ],
    }


def check(document: dict[str, Any]) -> None:
    """Raise if ``document`` is not the vector this seed produces."""
    fresh = build()
    if document != fresh:
        raise SystemExit("planning-event vectors drifted")


def main() -> None:
    """Write or check the fixture."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.write:
        FIXTURE.write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
        print(f"wrote {FIXTURE}")
        return
    if args.check:
        check(json.loads(FIXTURE.read_text(encoding="utf-8")))
        print(f"planning-event vectors OK: {FIXTURE}")
        return
    raise SystemExit("pass --write or --check")


if __name__ == "__main__":
    main()
