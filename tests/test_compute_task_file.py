# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — exact task files for compute approvals
"""Check both compute commands against real owner-only JSON documents."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

from synapse_channel.cli import main


def _candidate(task_id: str) -> dict[str, object]:
    """Build a complete candidate with a stable cost and board revision."""
    return {
        "task_id": task_id,
        "project": "P",
        "resource_kind": "gpu_time",
        "capability": "cuda",
        "data_class": "internal",
        "unit": "gpu_seconds",
        "required_amount": "30",
        "estimated_total_cost": "2",
        "max_total_cost": "3",
        "cost_currency": "USD",
        "price_revision": "r1",
        "priority": 1,
        "board_version": 1,
        "authorisation_expires_at": "2030-09-24T00:00:00Z",
    }


def test_subjects_keep_distinct_ids_and_canonical_digests(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A shared suffix must not collapse a bare and a project-qualified task."""
    tasks = [_candidate("P/fit"), _candidate("fit")]
    tasks.extend(_candidate(f"P/job-{i}") for i in range(126))
    source = tmp_path / "tasks.json"
    source.write_text(json.dumps({"tasks": tasks}, indent=2), encoding="utf-8")
    source.chmod(0o600)

    assert main(["entitlements", "compute-subjects", "--file", str(source)]) == 0
    expected = {}
    for task in tasks:
        canonical = json.dumps(task, sort_keys=True, separators=(",", ":")).encode()
        expected[str(task["task_id"])] = "compute-credit:" + hashlib.sha256(canonical).hexdigest()
    assert json.loads(capsys.readouterr().out) == {"subjects": expected}


_TASK = _candidate("P/fit")
_DOCUMENT = json.dumps({"tasks": [_TASK]})


@pytest.mark.parametrize("command", ["compute-subjects", "suggest-compute"])
@pytest.mark.parametrize(
    ("document", "reason"),
    [
        (json.dumps({"tasks": [_TASK, _TASK]}), "duplicate task id"),
        (
            json.dumps(
                {"tasks": [_TASK, _candidate("P/check"), {**_TASK, "max_total_cost": "10"}]}
            ),
            "duplicate task id",
        ),
        ('{"tasks": [], "tasks": []}', "duplicate JSON field"),
        (
            _DOCUMENT.replace('"priority": 1', r'"prior\u0069ty": 5, "priority": 1'),
            "duplicate JSON field",
        ),
        (
            json.dumps({"tasks": [_TASK, {**_candidate("P/check"), "unit": None}]}),
            "unit must be a bounded identifier",
        ),
        (
            json.dumps({"tasks": [{**_TASK, "price_revision": "x" * 129}]}),
            "price_revision must be a bounded identifier",
        ),
        (
            _DOCUMENT.replace('"priority": 1', '"priority": ' + "9" * 5000),
            "within decoder limits"
            if 0 < sys.get_int_max_str_digits() < 5000
            else "priority must be an integer",
        ),
        (
            _DOCUMENT.replace("2030-09-24T00:00:00Z", "0001-01-01T00:00:00+01:00"),
            "outside the supported UTC range",
        ),
        (
            _DOCUMENT.replace("2030-09-24T00:00:00Z", "9999-12-31T23:59:59-01:00"),
            "outside the supported UTC range",
        ),
    ],
    ids=[
        "repeat",
        "revised-cost",
        "two-lists",
        "escaped-field",
        "null-unit",
        "long-revision",
        "integer-limit",
        "early-utc",
        "late-utc",
    ],
)
def test_invalid_candidates_stop_before_output_or_store_access(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str, document: str, reason: str
) -> None:
    """Both commands reject the whole file before attempting to open a hub."""
    source = tmp_path / "tasks.json"
    source.write_bytes(document.encode())
    source.chmod(0o600)
    args = ["entitlements", command, "--file", str(source)]
    if command == "suggest-compute":
        args.extend(
            [
                "--hub-db",
                str(tmp_path / "missing.db"),
                "--reviewer",
                "P/reviewer",
                "--store",
                str(tmp_path / "ledger.db"),
            ]
        )

    code = main(args)
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert reason in captured.err
    assert "P/fit" not in captured.err
    assert source.read_bytes() == document.encode()
    assert list(tmp_path.iterdir()) == [source]
