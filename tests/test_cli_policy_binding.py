# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — policy reporting for offline and journal-backed release checks
"""Compare policy reports for the same CLI-generated receipt with and without a journal."""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

import pytest

from cli_e2e_helpers import run_cli
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore


@pytest.mark.parametrize("bind", [False, True], ids=["commitment-only", "bound"])
def test_binding_decision_tracks_available_evidence(tmp_path: Path, bind: bool) -> None:
    """Keep a read-only check distinct from recording a release in the journal."""
    db = tmp_path / "hub.db"
    policy = tmp_path / "policy.json"
    policy.write_text('{"version":1,"mode":"enforcement","rules":{}}', encoding="utf-8")
    receipt = tmp_path / "receipt.json"
    with EventStore(db) as store:
        store.append(
            EventKind.CHAT,
            {"sender": "LAB/agent", "target": "all", "payload": "ready"},
            durable=True,
        )
    journal = ("--merkle-db", str(db))
    verified = run_cli(
        "verify-release",
        "LAB/BUILD",
        "--name",
        "LAB/agent",
        "--run",
        shlex.join([sys.executable, "-m", "json.tool", policy.name]),
        *journal,
        *(("--bind-log",) if bind else ()),
        "--output",
        str(receipt),
        cwd=tmp_path,
    )
    assert verified.returncode == 0, verified.output
    original = receipt.read_bytes()
    args = (
        "policy-check",
        "LAB/BUILD",
        "--policy",
        str(policy),
        "--receipt-json",
        str(receipt),
        "--json",
    )
    offline = run_cli(*args, "--enforce", cwd=tmp_path)
    assert offline.returncode == 0, offline.output
    local = json.loads(offline.stdout)
    assert [row["rule"] for row in local["decisions"]] == (["receipt_log_binding"] if bind else [])
    if bind:
        assert local["receipt_log_binding"] == local["decisions"][0]["status"] == "pass"
    else:
        assert "receipt_log_binding" not in local

    for enforce in (False, True):
        checked = run_cli(*args, *journal, *(("--enforce",) if enforce else ()), cwd=tmp_path)
        assert checked.returncode == int(enforce and not bind), checked.output
        report = json.loads(checked.stdout)
        assert report["blocked"] == (enforce and not bind)
        assert report["receipt_log_binding"] == ("pass" if bind else "unbound")
        commitment, binding = report["decisions"]
        assert commitment["rule"] == "merkle_commitment" and commitment["status"] == "pass"
        assert binding["rule"] == "receipt_log_binding"
        assert binding["status"] == ("pass" if bind else "fail" if enforce else "warn")
        if bind:
            assert binding["evidence"] == local["decisions"][0]["evidence"]

    assert receipt.read_bytes() == original
    with EventStore(db) as reopened:
        assert reopened.max_seq() == 1 + int(bind)
