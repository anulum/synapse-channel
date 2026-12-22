# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — allowance alert end-to-end journeys
"""Exercise read-only planning and exact notification delivery over a live test hub."""

from __future__ import annotations

import asyncio
import json
import secrets
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.server import ServerConnection

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, free_port, running_hub
from synapse_channel import allowance_alert_delivery
from synapse_channel.cli import main
from synapse_channel.core.allowance_alert_receipts import open_alert_receipts
from synapse_channel.core.allowance_alerts import (
    AllowanceAlertError,
    parse_allowance_alert_config,
    plan_allowance_notices,
)
from synapse_channel.core.allowance_ledger import allowance_report, import_allowance
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.entitlement_store import append_event
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.participants.allowance import AllowanceIdentity, AllowanceWindow, snapshot

_SENDER = "LAB/allowance-tool"
_LEAD = "LAB/lead"
_MANAGER = "LAB/manager"
_WORK = [
    {"task_id": "LAB:REVIEW-14", "work": "review"},
    {"task_id": "LAB:RESEARCH-20", "work": "research"},
]


def _config() -> dict[str, object]:
    return {
        "sender": _SENDER,
        "recipients": [_LEAD, _MANAGER],
        "accounts": {"primary": _WORK},
    }


def _account(path: Path, at: datetime, *, status: str = "active", **binding: object) -> None:
    assert append_event(
        path,
        {
            "event_id": "account-notices",
            "kind": "account",
            "recorded_at": at.isoformat(),
            "source": "operator",
            "confidence": "operator",
            "account_id": "primary",
            "label": "Private subscription",
            "status": status,
            "allowance": {"vendor": "anthropic", "label": "demo", **binding},
        },
    )


def _reading(
    path: Path,
    *,
    observed: datetime,
    expiry: datetime | None,
    now: datetime,
    used: float,
    started: bool | None = None,
    bucket: str = "five_hour",
    duration: int = 300,
) -> dict[str, object]:
    identity = AllowanceIdentity("demo", "LAB/observer", "workstation", observed)
    window = AllowanceWindow(bucket, used, duration, expiry, started)
    payload = snapshot("claude-statusline", identity, "2.1.336", (window,))
    return import_allowance(path, "primary", json.dumps(payload).encode(), now=now)


def _recent_reset(path: Path, now: datetime) -> datetime:
    expiry = now + timedelta(minutes=20)
    _account(path, now - timedelta(minutes=20))
    _reading(path, observed=now - timedelta(minutes=10), expiry=expiry, now=now, used=95)
    _reading(path, observed=now - timedelta(minutes=5), expiry=expiry, now=now, used=30)
    return expiry


def test_effective_reset_and_lapse_have_distinct_stable_identities(tmp_path: Path) -> None:
    """Select live proofs and keep IDs stable as utilisation and clock jitter change."""
    store = tmp_path / "allowances" / "database.sqlite3"
    now = datetime(2026, 1, 2, 10, tzinfo=UTC)
    expiry = _recent_reset(store, now)
    cfg = parse_allowance_alert_config(_config())
    before = plan_allowance_notices(allowance_report(store, as_of=now), cfg, now=now)
    assert [notice.kind for notice in before] == ["allowance_reset", "allowance_lapse"]
    assert before[0].reason == "used_percent_dropped"
    assert before[0].document()["surplus_plan"] == _WORK
    _reading(store, observed=now, expiry=expiry + timedelta(seconds=1), now=now, used=40)
    after = plan_allowance_notices(allowance_report(store, as_of=now), cfg, now=now)
    assert [notice.message_id(_LEAD) for notice in before] == [
        notice.message_id(_LEAD) for notice in after
    ]
    assert after[1].message_id(_LEAD) != after[1].message_id(_MANAGER)
    assert after[0].remaining_percent == "70"
    assert after[0].resets_at == expiry.isoformat()
    assert after[1].remaining_percent == "60"


@pytest.mark.parametrize(
    ("remaining", "expiry_minutes", "started", "expected"),
    [(0, 20, None, ()), (33, -1, None, ()), (33, 65, None, ()), (100, None, False, ())],
)
def test_lapse_requires_active_future_window_with_unused_allowance(
    tmp_path: Path,
    remaining: int,
    expiry_minutes: int | None,
    started: bool | None,
    expected: tuple[str, ...],
) -> None:
    """Treat exhausted, expired, dormant and far-future buckets as ineligible."""
    store = tmp_path / "allowances" / "database.sqlite3"
    now = datetime(2026, 1, 2, 10, tzinfo=UTC)
    _account(store, now - timedelta(minutes=20))
    expiry = None if expiry_minutes is None else now + timedelta(minutes=expiry_minutes)
    _reading(
        store,
        observed=now - timedelta(minutes=10),
        expiry=expiry,
        now=now,
        used=100 - remaining,
        started=started,
    )
    cfg = parse_allowance_alert_config(_config())
    assert (
        tuple(
            notice.kind
            for notice in plan_allowance_notices(allowance_report(store, as_of=now), cfg, now=now)
        )
        == expected
    )


@pytest.mark.parametrize("next_used", [55, 5])
def test_expected_renewal_sets_a_new_lapse_epoch_without_a_reset_alert(
    tmp_path: Path, next_used: int
) -> None:
    """Use routine renewal to distinguish the periods, not as an out-of-band notice."""
    store = tmp_path / "allowances" / "database.sqlite3"
    now = datetime(2026, 1, 2, 10, tzinfo=UTC)
    initial_expiry = now + timedelta(minutes=12)
    _account(store, now - timedelta(minutes=20))
    _reading(store, observed=now, expiry=initial_expiry, now=now, used=40)
    cfg = parse_allowance_alert_config(_config())
    first = plan_allowance_notices(allowance_report(store, as_of=now), cfg, now=now)
    after = now + timedelta(minutes=15)
    _reading(store, observed=after, expiry=after + timedelta(minutes=20), now=after, used=next_used)
    second = plan_allowance_notices(allowance_report(store, as_of=after), cfg, now=after)
    assert (
        [notice.kind for notice in first]
        == [notice.kind for notice in second]
        == ["allowance_lapse"]
    )
    assert first[0].message_id(_LEAD) != second[0].message_id(_LEAD)


@pytest.mark.parametrize(
    ("bucket", "duration", "reading_offset", "clock_offset"),
    [("five_hour", 300, 10, 45), ("seven_day", 10080, 15, 60), ("seven_day", 10080, -100, 100)],
)
def test_jittered_scheduled_rollover_suppresses_reset_alert(
    tmp_path: Path, bucket: str, duration: int, reading_offset: int, clock_offset: int
) -> None:
    """Near a known deadline the effective reset updates the period without alerting."""
    store = tmp_path / "allowances" / "database.sqlite3"
    boundary = datetime(2026, 1, 6, 12, tzinfo=UTC)
    observed = boundary + timedelta(seconds=reading_offset)
    _account(
        store,
        boundary - timedelta(minutes=20),
        weekly_anchor_utc={"weekday": 1, "hour": 12, "minute": 0},
    )
    _reading(
        store,
        observed=boundary - timedelta(minutes=10),
        expiry=boundary + timedelta(seconds=clock_offset),
        now=observed,
        used=85,
        bucket=bucket,
        duration=duration,
    )
    result = _reading(
        store,
        observed=observed,
        expiry=boundary + timedelta(minutes=duration),
        now=observed,
        used=0,
        bucket=bucket,
        duration=duration,
    )
    assert result["resets"] == {bucket: "used_percent_dropped"}
    report = allowance_report(store, as_of=observed)
    assert report["accounts"]["primary"]["history"][-1]["resets"] == result["resets"]
    assert (
        plan_allowance_notices(report, parse_allowance_alert_config(_config()), now=observed) == ()
    )


@pytest.mark.parametrize(
    "scenario", ["expired", "revised_expiry", "exhausted", "routine_rollover", "early_rollover"]
)
def test_reset_notice_requires_current_usable_window(tmp_path: Path, scenario: str) -> None:
    """Retire old reset evidence and use the newest reset's own metadata."""
    store = tmp_path / "allowances" / "database.sqlite3"
    now = datetime(2026, 1, 2, 10, tzinfo=UTC)
    expiry = _recent_reset(store, now)
    if scenario == "exhausted":
        _reading(store, observed=now, expiry=expiry, now=now, used=100)
    elif scenario == "routine_rollover":
        now = expiry + timedelta(minutes=5)
        _reading(store, observed=now, expiry=now + timedelta(hours=5), now=now, used=98)
    elif scenario == "early_rollover":
        _reading(store, observed=now, expiry=expiry, now=now, used=21)
    elif scenario == "revised_expiry":
        _reading(store, observed=now, expiry=expiry + timedelta(hours=3), now=now, used=35)
        now = expiry + timedelta(minutes=1)
    else:
        now = expiry + timedelta(minutes=10)
    cfg = parse_allowance_alert_config(_config())
    notices = plan_allowance_notices(allowance_report(store, as_of=now), cfg, now=now)
    resets = [notice for notice in notices if notice.kind == "allowance_reset"]
    if scenario == "early_rollover":
        assert len(resets) == 1
        assert resets[0].remaining_percent == "79"
        assert resets[0].observed_at == now.isoformat()
        assert resets[0].resets_at == expiry.isoformat()
    else:
        assert resets == []


def test_effective_early_reset_can_have_no_reported_deadline(tmp_path: Path) -> None:
    """Preserve a live reset with known headroom while omitting lapse without a deadline."""
    store = tmp_path / "allowances" / "database.sqlite3"
    now = datetime(2026, 1, 2, 10, tzinfo=UTC)
    _account(store, now - timedelta(minutes=20))
    _reading(store, observed=now - timedelta(minutes=10), expiry=None, now=now, used=85)
    _reading(store, observed=now, expiry=None, now=now, used=25)
    cfg = parse_allowance_alert_config(_config())
    notices = plan_allowance_notices(allowance_report(store, as_of=now), cfg, now=now)
    assert [(item.kind, item.resets_at, item.remaining_percent) for item in notices] == [
        ("allowance_reset", None, "75"),
    ]


def test_archived_false_reset_is_never_planned(tmp_path: Path) -> None:
    """Only consume effective reset entries, including when audit records persist."""
    store = tmp_path / "allowances" / "database.sqlite3"
    now = datetime(2026, 1, 2, 10, tzinfo=UTC)
    expiry = now + timedelta(hours=2)
    _account(store, now - timedelta(minutes=20))
    _reading(store, observed=now - timedelta(minutes=10), expiry=expiry, now=now, used=50)
    result = _reading(store, observed=now, expiry=expiry + timedelta(seconds=1), now=now, used=55)
    with closing(sqlite3.connect(store)) as connection, connection:
        connection.execute(
            "INSERT INTO allowance_resets VALUES (?, ?, ?)",
            (result["reading_id"], "five_hour", "reset_moved_outside_anchor"),
        )
    report = allowance_report(store, as_of=now)
    archived = report["accounts"]["primary"]["history"][-1]
    assert archived["recorded_resets"] and not archived["resets"]
    assert plan_allowance_notices(report, parse_allowance_alert_config(_config()), now=now) == ()


def test_stale_reset_and_inactive_account_are_excluded(tmp_path: Path) -> None:
    """Ignore old surplus and suppress alerts for inactive subscriptions."""
    start = datetime(2026, 1, 2, 10, tzinfo=UTC)
    cfg = parse_allowance_alert_config(_config())
    store = tmp_path / "allowances" / "database.sqlite3"
    _recent_reset(store, start)
    later = start + timedelta(hours=2)
    assert plan_allowance_notices(allowance_report(store, as_of=later), cfg, now=later) == ()
    inactive = tmp_path / "inactive" / "database.sqlite3"
    _account(inactive, start, status="suspended")
    _reading(inactive, observed=start, expiry=start + timedelta(minutes=20), now=start, used=1)
    assert plan_allowance_notices(allowance_report(inactive, as_of=start), cfg, now=start) == ()


@pytest.mark.parametrize(
    "patch",
    [
        {"sender": "all"},
        {"recipients": ["LAB/*"]},
        {"recipients": ["LAB/lead-rx"]},
        {"recipients": [_MANAGER, _MANAGER]},
        {"recipients": [_SENDER]},
        {"recipients": []},
        {"lapse_lead_minutes": False},
        {"reset_lookback_minutes": 0},
        {"reset_lookback_minutes": 10081},
        {"accounts": {}},
        {"accounts": {"%bad": _WORK}},
        {"accounts": {"primary": []}},
        {"accounts": {"primary": [{"task_id": "LAB:1"}]}},
        {"accounts": {"primary": [{"task_id": "LAB:1", "work": "billing"}]}},
        {"accounts": {"primary": [_WORK[0], _WORK[0]]}},
        {"unknown": "not allowed"},
    ],
)
def test_config_refuses_unsafe_scope_and_missing_work(patch: dict[str, object]) -> None:
    """Keep alerts exact-directed and tie every account to an explicit useful plan."""
    with pytest.raises(AllowanceAlertError):
        parse_allowance_alert_config({**_config(), **patch})


@pytest.fixture
def cli_files(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Prepare a valid R-3a ledger and a separate private alert configuration."""
    store = tmp_path / "allowances" / "database.sqlite3"
    _recent_reset(store, datetime.now(UTC).replace(microsecond=0))
    config = tmp_path / "alert.json"
    config.write_text(json.dumps(_config()), encoding="utf-8")
    config.chmod(0o600)
    return store, config, tmp_path / "receipts" / "database.sqlite3"


def _notify(files: tuple[Path, Path, Path], *arguments: str) -> int:
    store, config, receipt = files
    return main(
        [
            "entitlements",
            "notify-allowances",
            "--file",
            str(config),
            "--store",
            str(store),
            "--receipts",
            str(receipt),
            *arguments,
        ]
    )


def _chats(store: EventStore) -> list[dict[str, Any]]:
    return [event.payload for event in store.iter_events(kinds=[EventKind.CHAT])]


async def test_preview_and_live_dual_recipient_dispatch_are_read_only_and_idempotent(
    tmp_path: Path,
    cli_files: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Preview, route each event once, and prove the owner ledger was read-only."""
    store, _, receipts = cli_files
    original = store.read_bytes()
    journal = EventStore(tmp_path / "loopback.db")
    async with running_hub(SynapseHub(journal=journal, private_directed_messages=True)) as (
        _hub,
        uri,
    ):
        lead = await connect_agent(_LEAD, uri)
        manager = await connect_agent(_MANAGER, uri)
        unrelated = await connect_agent("LAB/other", uri)
        try:
            assert _notify(cli_files, "--uri", uri) == 0
            preview = json.loads(capsys.readouterr().out)["alerts"]
            assert len(preview) == 4
            assert {row["status"] for row in preview} == {"planned"}
            assert not receipts.exists() and not _chats(journal)
            for _ in range(2):
                assert await asyncio.to_thread(_notify, cli_files, "--uri", uri, "--send") == 0
                result = json.loads(capsys.readouterr().out)["alerts"]
                assert {row["status"] for row in result} == {"delivered"}
            chats = _chats(journal)
            assert {frame["target"] for frame in chats} == {_LEAD, _MANAGER}
            assert len(chats) == 4
            assert all(item["sender"] == _SENDER for item in chats)
            assert {json.loads(item["payload"])["kind"] for item in chats} == {
                "allowance_reset",
                "allowance_lapse",
            }
            assert not any(item["type"] == MessageType.CHAT for item in unrelated.recorder.messages)
        finally:
            await close_agents(lead, manager, unrelated)
    assert store.read_bytes() == original


async def test_offline_exact_recipient_has_durable_queued_outcome(
    tmp_path: Path,
    cli_files: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An offline manager leaves a durable directed backlog without a fake positive receipt."""
    journal = EventStore(tmp_path / "loopback.db")
    async with running_hub(SynapseHub(journal=journal, private_directed_messages=True)) as (
        _hub,
        uri,
    ):
        live = await connect_agent(_LEAD, uri)
        try:
            for _ in range(2):
                assert await asyncio.to_thread(_notify, cli_files, "--uri", uri, "--send") == 0
                result = json.loads(capsys.readouterr().out)["alerts"]
                queued = [item for item in result if item["status"] == "queued"]
                assert len(queued) == 2 and all(item["recipient"] == _MANAGER for item in queued)
                assert all(isinstance(item["message_seq"], int) for item in queued)
            assert len(_chats(journal)) == 4
        finally:
            await close_agents(live)


@pytest.mark.parametrize("wrong_target", [False, True])
async def test_unusable_receipt_is_reported_and_other_alerts_can_resume(
    wrong_target: bool,
    tmp_path: Path,
    cli_files: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Treat missing and mismatched receipts alike without repeating the delivery."""

    class DropOneReceiptHub(SynapseHub):
        lose_receipt = True

        async def send_json(self, websocket: Any, data: dict[str, Any]) -> None:
            if self.lose_receipt and data.get("type") == MessageType.DELIVERY_RECEIPT:
                self.lose_receipt = False
                if wrong_target:
                    await super().send_json(websocket, {**data, "message_target": "LAB/other"})
                return
            await super().send_json(websocket, data)

    monkeypatch.setattr(allowance_alert_delivery, "_RECEIPT_TIMEOUT", 1.0)
    journal = EventStore(tmp_path / "loopback.db")
    async with running_hub(DropOneReceiptHub(journal=journal, private_directed_messages=True)) as (
        _hub,
        uri,
    ):
        lead = await connect_agent(_LEAD, uri)
        manager = await connect_agent(_MANAGER, uri)
        try:
            assert await asyncio.to_thread(_notify, cli_files, "--uri", uri, "--send") == 3
            first = json.loads(capsys.readouterr().out)["alerts"]
            assert [row["status"] for row in first].count("unconfirmed") == 1
            assert [row["status"] for row in first].count("not_sent") == 3
            assert len(_chats(journal)) == 1
            assert await asyncio.to_thread(_notify, cli_files, "--uri", uri, "--send") == 3
            second = json.loads(capsys.readouterr().out)["alerts"]
            assert [row["status"] for row in second].count("unconfirmed") == 1
            assert [row["status"] for row in second].count("delivered") == 3
            assert len(_chats(journal)) == 4
        finally:
            await close_agents(lead, manager)


async def test_concurrent_commands_share_default_receipts(
    tmp_path: Path,
    cli_files: tuple[Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep two overlapping CLI invocations from delivering the same notice twice."""

    class PairWelcomeHub(SynapseHub):
        wait_for_pair = False

        async def send_json(self, websocket: Any, data: dict[str, Any]) -> None:
            if self.wait_for_pair and data.get("type") == MessageType.WELCOME:
                arrivals.append(websocket)
                if len(arrivals) == 2:
                    both_arrived.set()
                await asyncio.wait_for(both_arrived.wait(), timeout=HANG_GUARD_SECONDS)
            await super().send_json(websocket, data)

    both_arrived = asyncio.Event()
    arrivals: list[Any] = []
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    store, config, _ = cli_files
    second = tmp_path / "second.json"
    second.write_text(json.dumps({**_config(), "sender": "LAB/second-watch"}), encoding="utf-8")
    second.chmod(0o600)
    journal = EventStore(tmp_path / "loopback.db")
    hub = PairWelcomeHub(journal=journal, private_directed_messages=True)

    async with running_hub(hub) as (_, uri):
        lead = await connect_agent(_LEAD, uri)
        manager = await connect_agent(_MANAGER, uri)
        hub.wait_for_pair = True

        def send(path: Path) -> int:
            return main(
                [
                    "entitlements",
                    "notify-allowances",
                    "--file",
                    str(path),
                    "--store",
                    str(store),
                    "--uri",
                    uri,
                    "--send",
                ]
            )

        try:
            results = await asyncio.gather(
                asyncio.to_thread(send, config), asyncio.to_thread(send, second)
            )
            assert set(results) <= {0, 3}
            assert len(arrivals) == 2
            assert await asyncio.to_thread(send, config) == 0
            assert len(_chats(journal)) == 4
        finally:
            await close_agents(lead, manager)
    database = state / "synapse-channel" / "allowance-alerts" / "receipts.sqlite3"
    with closing(sqlite3.connect(database)) as connection, connection:
        assert connection.execute(
            "SELECT status, COUNT(*) FROM allowance_alert_receipts GROUP BY status"
        ).fetchall() == [("delivered", 4)]


async def test_disconnect_after_first_receipt_leaves_other_notices_unsent(
    tmp_path: Path,
    cli_files: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Resume the remaining notices after an ordinary hub-side shutdown."""

    class ClosingHub(SynapseHub):
        """Close one sending socket after forwarding its real first receipt."""

        closed_sender = False

        async def send_json(self, websocket: ServerConnection, data: dict[str, Any]) -> None:
            """Flush the first real receipt and the close frame in one write."""
            if data.get("type") != MessageType.DELIVERY_RECEIPT or self.closed_sender:
                await super().send_json(websocket, data)
                return
            self.closed_sender = True
            async with websocket.send_context():
                websocket.protocol.send_text(json.dumps(data).encode())
                websocket.protocol.send_close(1001, "test server stopping")
                websocket.transport.write(b"".join(websocket.protocol.data_to_send()))

    journal = EventStore(tmp_path / "alerts.sqlite3")
    async with running_hub(ClosingHub(journal=journal, private_directed_messages=True)) as (
        _hub,
        uri,
    ):
        assert await asyncio.to_thread(_notify, cli_files, "--uri", uri, "--send") == 3
        first = json.loads(capsys.readouterr().out)["alerts"]
        assert [row["status"] for row in first] == ["queued", "not_sent", "not_sent", "not_sent"]
        assert len(_chats(journal)) == 1
        assert await asyncio.to_thread(_notify, cli_files, "--uri", uri, "--send") == 0
        resumed = json.loads(capsys.readouterr().out)["alerts"]
        assert [row["status"] for row in resumed] == ["queued"] * 4
        assert len({frame["client_msg_id"] for frame in _chats(journal)}) == 4


async def test_receipt_archive_refuses_a_write_before_delivery(
    tmp_path: Path,
    cli_files: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Leave the hub untouched if the local archive declines an attempt."""
    store, _, receipts = cli_files
    with closing(open_alert_receipts(receipts, allowance_store=store)) as archive, archive:
        archive.execute(
            "CREATE TRIGGER archive_read_only BEFORE INSERT ON allowance_alert_receipts "
            "BEGIN SELECT RAISE(IGNORE); END"
        )
    initial = receipts.read_bytes()

    journal = EventStore(tmp_path / "refused-alerts.sqlite3")
    async with running_hub(SynapseHub(journal=journal, private_directed_messages=True)) as (
        _hub,
        uri,
    ):
        assert await asyncio.to_thread(_notify, cli_files, "--uri", uri, "--send") == 2
        assert _chats(journal) == []

    result = capsys.readouterr()
    assert not result.out
    assert "conflicting allowance alert attempt" in result.err
    assert receipts.read_bytes() == initial


def test_notification_reports_an_unreadable_receipt_layout(
    cli_files: tuple[Path, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """Refuse to dispatch when existing receipt evidence cannot be read."""
    store, _, receipts = cli_files
    with closing(open_alert_receipts(receipts, allowance_store=store)) as archive, archive:
        archive.execute("ALTER TABLE allowance_alert_receipts DROP COLUMN message_seq")
    initial = receipts.read_bytes()

    assert _notify(cli_files, "--uri", "ws://127.0.0.1:1", "--send") == 2

    output = capsys.readouterr()
    assert not output.out
    assert output.err == "entitlements: cannot complete allowance alert delivery\n"
    assert receipts.read_bytes() == initial


def test_inaccessible_hub_does_not_claim_an_unsent_alert(
    cli_files: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keep all messages eligible after pre-send connection failure."""
    assert _notify(cli_files, "--uri", f"ws://127.0.0.1:{free_port()}", "--send") == 2
    assert "could not register" in capsys.readouterr().err
    with closing(sqlite3.connect(cli_files[2])) as connection, connection:
        assert connection.execute("SELECT COUNT(*) FROM allowance_alert_receipts").fetchone() == (
            0,
        )


@pytest.mark.parametrize("token_source", ["env", "file", "flag"])
async def test_secured_private_hub_uses_standard_client_token_sources(
    tmp_path: Path,
    cli_files: tuple[Path, Path, Path],
    token_source: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Authenticate on a token-only private hub through each supported CLI source."""
    token = "-" + secrets.token_urlsafe(24)
    monkeypatch.setenv("SYNAPSE_TOKEN", token if token_source == "env" else "synthetic-fallback")
    args: tuple[str, ...] = ()
    if token_source == "file":
        path = tmp_path / "token"
        path.write_text(token, encoding="utf-8")
        path.chmod(0o600)
        args = ("--token-file", str(path))
    elif token_source == "flag":
        args = (f"--token={token}",)
    journal = EventStore(tmp_path / "secure-loopback.db")
    hub = SynapseHub(
        authenticator=TokenAuthenticator([token]), journal=journal, private_directed_messages=True
    )
    async with running_hub(hub) as (_hub, uri):
        lead = await connect_agent(_LEAD, uri, token=token)
        manager = await connect_agent(_MANAGER, uri, token=token)
        try:
            assert await asyncio.to_thread(_notify, cli_files, "--uri", uri, "--send", *args) == 0
            captured = capsys.readouterr()
            assert token not in captured.out and token not in captured.err
            alerts = json.loads(captured.out)["alerts"]
            assert len(alerts) == 4 and {row["status"] for row in alerts} == {"delivered"}
            chats = _chats(journal)
            assert len(chats) == 4 and {item["target"] for item in chats} == {_LEAD, _MANAGER}
            assert token not in json.dumps(chats)
        finally:
            await close_agents(lead, manager)


async def test_hub_without_private_fanout_receives_no_allowance_chat(
    tmp_path: Path,
    cli_files: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Refuse to submit a private account notice to a hub that broadcasts directed chats."""
    journal = EventStore(tmp_path / "open-hub.db")
    async with running_hub(SynapseHub(journal=journal)) as (_hub, uri):
        assert await asyncio.to_thread(_notify, cli_files, "--uri", uri, "--send") == 2
    assert "private directed chat" in capsys.readouterr().err
    assert not _chats(journal)


@pytest.mark.parametrize(
    ("raw", "error"),
    [
        (b'{"sender":"LAB/a","sender":"LAB/b"}', "repeated key"),
        (b"\xff", "UTF-8 JSON"),
        (b"[]", "configuration fields"),
    ],
)
def test_config_file_refusals_have_no_delivery_side_effect(
    cli_files: tuple[Path, Path, Path], capsys: pytest.CaptureFixture[str], raw: bytes, error: str
) -> None:
    """Reject ambiguous owner configuration before any connection or receipt write."""
    store, config, receipts = cli_files
    original = store.read_bytes()
    config.write_bytes(raw)
    assert _notify(cli_files, "--send") == 2
    assert error in capsys.readouterr().err
    assert not receipts.exists() and store.read_bytes() == original


def test_missing_binding_is_an_operator_error(
    cli_files: tuple[Path, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """Make a misspelled account visible rather than silently skipping it."""
    _, config, receipts = cli_files
    config.write_text(json.dumps({**_config(), "accounts": {"missing": _WORK}}))
    assert _notify(cli_files) == 2
    assert "no allowance binding" in capsys.readouterr().err
    assert not receipts.exists()


def test_invalid_hub_uri_is_rejected_before_any_receipt_write(
    cli_files: tuple[Path, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """Make an invalid destination an operator error before any send is attempted."""
    assert _notify(cli_files, "--uri", "https://example.invalid", "--send") == 2
    assert "invalid Synapse hub URI" in capsys.readouterr().err
    assert not cli_files[2].exists()


async def test_negative_without_a_hub_journal_is_uncertain(
    cli_files: tuple[Path, Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """Avoid labelling an offline receipt queued without a durable journal sequence."""
    async with running_hub(SynapseHub(private_directed_messages=True)) as (_hub, uri):
        assert await asyncio.to_thread(_notify, cli_files, "--uri", uri, "--send") == 3
    notices = json.loads(capsys.readouterr().out)["alerts"]
    assert notices[0]["status"] == "unconfirmed"
    assert notices[0]["message_seq"] is None
    assert all(row["status"] == "not_sent" for row in notices[1:])


def test_no_due_alert_requires_no_connection_or_receipt_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A normal monitoring tick with no eligible notice has no dispatch effect."""
    store = tmp_path / "allowances" / "database.sqlite3"
    config = tmp_path / "config.json"
    config.write_text(json.dumps(_config()))
    config.chmod(0o600)
    receipts = tmp_path / "receipts" / "database.sqlite3"
    now = datetime.now(UTC)
    _account(store, now)
    _reading(store, observed=now, expiry=now + timedelta(hours=3), now=now, used=20)
    assert _notify((store, config, receipts), "--uri", "ws://127.0.0.1:1", "--send") == 0
    assert json.loads(capsys.readouterr().out)["alerts"] == []
    assert not receipts.exists()


def test_early_off_anchor_weekly_reset_is_planned(tmp_path: Path) -> None:
    """Carry a verified anchored clock reset into the owner notification."""
    store = tmp_path / "allowances" / "database.sqlite3"
    now = datetime(2026, 1, 2, 10, tzinfo=UTC)
    previous_anchor = datetime(2026, 1, 6, 12, tzinfo=UTC)
    _account(
        store,
        now - timedelta(minutes=20),
        weekly_anchor_utc={"weekday": 1, "hour": 12, "minute": 0},
    )
    _reading(
        store,
        observed=now - timedelta(minutes=10),
        expiry=previous_anchor,
        now=now,
        used=50,
        bucket="seven_day",
        duration=10080,
    )
    _reading(
        store,
        observed=now,
        expiry=previous_anchor + timedelta(hours=1),
        now=now,
        used=55,
        bucket="seven_day",
        duration=10080,
    )
    notices = plan_allowance_notices(
        allowance_report(store, as_of=now), parse_allowance_alert_config(_config()), now=now
    )
    assert [(notice.kind, notice.reason) for notice in notices] == [
        ("allowance_reset", "reset_moved_outside_anchor")
    ]
