# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — read-back of Git attempt markers
"""Check the marker bytes and the two readers against fixed Git objects."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from synapse_channel.core.attempt_markers import AttemptMarker
from synapse_channel.core.operation_seals import decode_seal, seal_mismatch
from synapse_channel.core.operation_stop_readbacks import decode_stop_readback, readback_mismatch

FIXTURE = Path(__file__).parent / "fixtures" / "attempt_markers.json"
SHA256 = "ab379c782f202a3181beabfa9ec4b626a9e33df049b82c53ca513589f4cbe67e"


@pytest.mark.parametrize("index", range(4))
def test_attempt_marker_objects_and_readings(index: int) -> None:
    raw = FIXTURE.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SHA256
    data = json.loads(raw)
    case = data["objects"][index]
    kind = case["kind"]
    operation = data["operation_id"]
    intent = data["intent_sha256"]
    marker = AttemptMarker(operation, data["attempt_id"], intent)
    assert marker.ref == data["marker_ref"]
    assert marker.blob(kind) == data["blobs"][kind].encode("ascii")
    objects = marker.objects(case["format"])
    applied, sealed = objects.applied, objects.sealed
    ids = (applied, sealed) if kind == "applied" else (sealed, applied)
    assert ids == (case["expect"], case["refuse"])

    for choice in ("expect", "refuse"):
        fields = {
            "attempt_id": data["attempt_id"],
            "marker_ref": data["marker_ref"],
            "object_format": case["format"],
            "marker_object": case[choice],
        }
        seal = decode_seal({**fields, "observation": "landed"})
        refusal = seal_mismatch(seal, operation_id=operation, intent_sha256=intent)
        assert refusal == (None if case[choice] == sealed else "seal_not_observed")

        readback = decode_stop_readback({**fields, "stop_seq": 4, "result": kind})
        refusal = readback_mismatch(
            readback,
            operation_id=operation,
            intent_sha256=intent,
            marked=True,
            attempt_open=kind != "sealed",
        )
        assert refusal == (None if choice == "expect" else "readback_mismatch")
        if kind == "sealed" and choice == "expect":
            # A matching object cannot end the attempt before its seal is recorded.
            assert (
                readback_mismatch(
                    readback,
                    operation_id=operation,
                    intent_sha256=intent,
                    marked=True,
                    attempt_open=True,
                )
                == "attempt_open"
            )
