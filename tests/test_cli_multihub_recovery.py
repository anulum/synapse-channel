# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — durable multihub recovery via the CLI
"""Exercise journal open failures and peer-scoped recovery across CLI restarts."""

from __future__ import annotations

import hashlib
from pathlib import Path

from cli_e2e_helpers import CliResult, run_cli
from synapse_channel.core.journal import EventKind, record_multihub_equivocation
from synapse_channel.core.journal_replay import restore_active_multihub_quarantines
from synapse_channel.core.multihub_equivocation import FederationQuarantine
from synapse_channel.core.persistence import EventStore

_REASON = "verified replacement checkpoint Δ"


def _recover(path: Path) -> CliResult:
    """Invoke the operator command afresh for the east peer only."""
    return run_cli(
        "multihub",
        "recover",
        "--journal",
        str(path),
        "--peer-id",
        "east",
        "--operator",
        "reviewer",
        "--reason",
        _REASON,
        "--new-log-generation",
        "east-g2",
    )


def test_unreadable_journal_never_reports_a_completed_recovery(tmp_path: Path) -> None:
    """A file that SQLite cannot open must survive the refused command intact."""
    path = tmp_path / "hub.db"
    missing = _recover(path)
    assert missing.returncode == 2 and "hub journal not found" in missing.stderr
    assert not missing.stdout and not path.exists()
    original = b"unreadable journal" * 400
    path.write_bytes(original)
    path.chmod(0o600)
    result = _recover(path)
    assert result.returncode == 2, result.output
    assert "could not recover peer quarantine" in result.stderr
    assert not result.stdout and _REASON not in result.stderr
    assert path.read_bytes() == original


def test_recovery_only_changes_the_named_peer_and_cannot_repeat(tmp_path: Path) -> None:
    """A fresh process sees exactly one durable recovery and the other peer still held."""
    path = tmp_path / "hub.db"
    with EventStore(path) as store:
        for peer in ("east", "west"):
            record_multihub_equivocation(
                store,
                FederationQuarantine(
                    peer_id=peer,
                    seq=7,
                    accepted_fingerprint="a" * 64,
                    conflicting_fingerprint="b" * 64,
                    detected_at=50.0,
                    observer_id="local",
                ),
            )
        before = restore_active_multihub_quarantines(store)
        assert set(before) == {"east", "west"}
    first = _recover(path)
    assert first.returncode == 0, first.output
    assert "recorded recovery for peer 'east' with log generation 'east-g2'" in first.stdout
    repeated = _recover(path)
    assert repeated.returncode == 2 and not repeated.stdout
    assert "is not quarantined" in repeated.stderr
    with EventStore(path) as reopened:
        assert restore_active_multihub_quarantines(reopened) == {"west": before["west"]}
        (event,) = reopened.iter_events(kinds=[EventKind.MULTIHUB_EQUIVOCATION_RECOVERY])
        assert event.payload["peer_id"] == "east"
        assert event.payload["new_log_generation"] == "east-g2"
        assert event.payload["recovered_by"] == "reviewer"
        assert event.payload["reason_sha256"] == hashlib.sha256(_REASON.encode()).hexdigest()
        assert _REASON not in str(event.payload)
