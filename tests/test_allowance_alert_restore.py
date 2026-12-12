# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — allowance delivery after local receipt storage returns
"""Check recovery from an unavailable receipt directory through the CLI."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from cli_e2e_helpers import CliResult, run_cli
from hub_e2e_helpers import running_hub
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from test_allowance_alerts import _LEAD, _MANAGER, _config, _recent_reset


async def test_restore_original_receipts_and_dispatch_only_new_recipients(tmp_path: Path) -> None:
    """Preserve queued sequences across storage loss, recipient expansion and a cold retry."""
    ledger = tmp_path / "allowances" / "ledger.db"
    _recent_reset(ledger, datetime.now(UTC).replace(microsecond=0))
    original = ledger.read_bytes()
    config = tmp_path / "alerts.json"
    config.write_text(json.dumps({**_config(), "recipients": [_MANAGER]}), encoding="utf-8")
    config.chmod(0o600)
    directory = tmp_path / "receipts"
    receipts = directory / "attempts.db"
    journal = EventStore(tmp_path / "hub.db")

    async def notify(uri: str, *options: str) -> CliResult:
        """Run each operator command in a new process against the same private files."""
        return await asyncio.to_thread(
            run_cli,
            "entitlements",
            "notify-allowances",
            "--file",
            str(config),
            "--store",
            str(ledger),
            "--receipts",
            str(receipts),
            *options,
            uri=uri,
        )

    async with running_hub(SynapseHub(journal=journal, private_directed_messages=True)) as (_, uri):
        first = await notify(uri, "--send")
        assert first.returncode == 0, first.output
        prior = json.loads(first.stdout)["alerts"]
        assert len(prior) == 2
        assert {row["status"] for row in prior} == {"queued"}
        recorded = receipts.read_bytes()
        saved = directory.rename(tmp_path / "saved")
        directory.write_bytes(b"occupied")
        config.write_text(json.dumps(_config()), encoding="utf-8")

        preview = await notify(uri)
        assert preview.returncode == 0, preview.output
        planned = json.loads(preview.stdout)["alerts"]
        assert len(planned) == 4 and {row["status"] for row in planned} == {"planned"}
        blocked = await notify(uri, "--send")
        assert blocked.returncode == 2 and not blocked.stdout
        assert "cannot open private allowance alert receipts" in blocked.stderr
        assert directory.read_bytes() == b"occupied"
        assert (saved / receipts.name).read_bytes() == recorded
        assert [e.payload["target"] for e in journal.iter_events(kinds=[EventKind.CHAT])] == [
            _MANAGER,
            _MANAGER,
        ]

        directory.rename(tmp_path / "preserved")
        saved.rename(directory)
        resumed = await notify(uri, "--send")
        assert resumed.returncode == 0, resumed.output
        rows = json.loads(resumed.stdout)["alerts"]
        assert len(rows) == 4 and {row["status"] for row in rows} == {"queued"}
        assert [row for row in rows if row["recipient"] == _MANAGER] == prior
        assert {row["client_msg_id"] for row in rows} == {row["client_msg_id"] for row in planned}
        chats = list(journal.iter_events(kinds=[EventKind.CHAT]))
        assert [event.payload["target"] for event in chats] == [_MANAGER, _MANAGER, _LEAD, _LEAD]
        assert {event.seq for event in chats} == {row["message_seq"] for row in rows}

    retry = await notify(uri, "--send")
    assert retry.returncode == 0, retry.output
    assert json.loads(retry.stdout)["alerts"] == rows
    assert ledger.read_bytes() == original
