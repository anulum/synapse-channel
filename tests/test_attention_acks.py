# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — attention for directed requests that asked for a reply and got none
"""A message sent with --expect-ack is open until a recipient replies, then resolved."""

from __future__ import annotations

import argparse
from typing import Any

import pytest

from synapse_channel import cli_attention
from synapse_channel.cli_messaging_send import _chat_extras, _cmd_send
from synapse_channel.core.attention import (
    ATTENTION_EVENT_KINDS,
    STORED_ATTENTION_KINDS,
    project_hub_attention,
)
from synapse_channel.core.attention_acks import (
    DEFAULT_ACK_ESCALATE_SECONDS,
    DEFAULT_ACK_SECONDS,
    UNACKED_KIND,
    AckFinding,
    AckTracker,
)
from synapse_channel.core.attention_store import AttentionStoreError
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.waiter_identity import seat_owner

ASKER = "SYNAPSE-CHANNEL/claude-f636"
PEER = "CEO/claude-a21597a3"


def _chat(seq: int, ts: float, sender: str, target: str, **extra: Any) -> StoredEvent:
    return StoredEvent(seq, ts, EventKind.CHAT, {"sender": sender, "target": target, **extra})


def _receipt(seq: int, ts: float, message_seq: Any, recipients: Any, **extra: Any) -> StoredEvent:
    payload = {"message_seq": message_seq, "delivered": True, "recipients": recipients, **extra}
    return StoredEvent(seq, ts, EventKind.DELIVERY_RECEIPT_IMMEDIATE, payload)


def _findings(*events: StoredEvent, now: float) -> list[AckFinding]:
    tracker = AckTracker()
    for event in events:
        tracker.observe(event)
    return tracker.findings(now=now, ack_seconds=1800, escalate_seconds=7200)


ASK = _chat(10, 1000.0, f"{ASKER}-tx", PEER, ack_requested=True)
DELIVERED = _receipt(11, 1000.5, 10, [f"{PEER}-rx"])


def test_seat_owner_maps_send_and_waiter_sidecars_to_the_seat() -> None:
    assert seat_owner(f"{ASKER}-tx") == ASKER
    assert seat_owner("-tx") == "-tx"
    assert seat_owner(ASKER) == ASKER


def test_a_reply_in_time_leaves_no_trace() -> None:
    reply = _chat(12, 1500.0, f"{PEER}-tx", ASKER)
    assert _findings(ASK, DELIVERED, reply, now=99999.0) == []


def test_an_unanswered_request_warns_then_turns_critical() -> None:
    warning = _findings(ASK, DELIVERED, now=1000.0 + 1800)
    assert warning == [
        AckFinding(
            key="unacked:10",
            subject="10",
            severity="warning",
            state="open",
            action="No reply yet: escalate to the recipient's group manager",
            source_revision="10",
            observed_at=1000.0,
        )
    ]
    critical = _findings(ASK, DELIVERED, now=1000.0 + 7200)
    assert (critical[0].severity, critical[0].action) == (
        "critical",
        "No reply after the escalation window: escalate to the CEO",
    )
    assert _findings(ASK, DELIVERED, now=1000.0 + 1799) == []


def test_a_late_reply_resolves_the_alert_at_its_revision() -> None:
    reply = _chat(20, 1000.0 + 3600, PEER, f"{ASKER}-rx")
    assert _findings(ASK, DELIVERED, reply, now=99999.0) == [
        AckFinding(
            key="unacked:10",
            subject="10",
            severity="info",
            state="resolved",
            action="A recipient replied after the ack window",
            source_revision="20",
            observed_at=1000.0 + 3600,
        )
    ]


@pytest.mark.parametrize(
    "reply",
    [
        _chat(12, 1500.0, "OTHER/seat", ASKER),
        _chat(12, 1500.0, PEER, "OTHER/seat"),
        _chat(12, 1500.0, PEER, ASKER, channel="ops"),
        _chat(12, 1500.0, PEER, "all"),
        _chat(12, 1500.0, "", ASKER),
    ],
)
def test_only_a_recipient_writing_back_to_the_sender_answers(reply: StoredEvent) -> None:
    assert [item.state for item in _findings(ASK, DELIVERED, reply, now=1000.0 + 1800)] == ["open"]


@pytest.mark.parametrize(
    "receipt",
    [
        None,
        _receipt(11, 1000.5, 10, [PEER], delivered=False),
        _receipt(11, 1000.5, 10, "not a list"),
        _receipt(11, 1000.5, [10], [PEER]),
        _receipt(11, 1000.5, 99, [PEER]),
    ],
)
def test_an_undelivered_request_raises_nothing_here(receipt: StoredEvent | None) -> None:
    events = [ASK] if receipt is None else [ASK, receipt]
    assert _findings(*events, now=99999.0) == []


@pytest.mark.parametrize(
    "ask",
    [
        _chat(10, 1000.0, ASKER, PEER),
        _chat(10, 1000.0, ASKER, PEER, ack_requested="yes"),
        _chat(10, 1000.0, ASKER, "all", ack_requested=True),
        _chat(10, 1000.0, ASKER, PEER, ack_requested=True, channel="ops"),
    ],
)
def test_only_a_directed_message_that_asked_for_a_reply_is_tracked(ask: StoredEvent) -> None:
    assert _findings(ask, DELIVERED, now=99999.0) == []


def test_an_answered_request_stays_answered_and_other_kinds_are_ignored() -> None:
    first = _chat(12, 1500.0, PEER, ASKER)
    second = _chat(13, 9000.0, PEER, ASKER)
    other = StoredEvent(14, 9100.0, EventKind.LEDGER_PROGRESS, {})
    assert _findings(ASK, DELIVERED, first, second, other, now=99999.0) == []


@pytest.mark.parametrize(("ack", "escalate"), [(0, 10), (20, 10), (-1, 10)])
def test_the_windows_must_be_positive_and_ordered(ack: float, escalate: float) -> None:
    with pytest.raises(ValueError, match="ack window must be positive"):
        AckTracker().findings(now=0, ack_seconds=ack, escalate_seconds=escalate)


def test_the_hub_projection_turns_findings_into_stored_alerts() -> None:
    assert EventKind.CHAT in ATTENTION_EVENT_KINDS
    assert UNACKED_KIND in STORED_ATTENTION_KINDS
    assert (DEFAULT_ACK_SECONDS, DEFAULT_ACK_ESCALATE_SECONDS) == (1800.0, 7200.0)
    evidence = project_hub_attention([ASK, DELIVERED], now=1000.0 + 7200)
    unacked = [item for item in evidence if item.kind == UNACKED_KIND]
    assert len(unacked) == 1
    assert (unacked[0].key, unacked[0].severity, unacked[0].expires_at) == (
        "unacked:10",
        "critical",
        None,
    )
    shorter = project_hub_attention(
        [ASK, DELIVERED], now=1000.0 + 120, ack_seconds=60, ack_escalate_seconds=600
    )
    assert [item.severity for item in shorter if item.kind == UNACKED_KIND] == ["warning"]


@pytest.mark.parametrize("target", [None, "", 7])
def test_a_dead_letter_without_a_usable_target_raises_nothing(target: object) -> None:
    event = StoredEvent(5, 1.0, EventKind.DEAD_LETTER_ESCALATION, {"target": target})
    assert project_hub_attention([event], now=2.0) == ()


def test_the_message_extras_carry_the_ack_request() -> None:
    extra, receipt = _chat_extras("cli-1", PEER, "", False, False, True)
    assert extra == {"client_msg_id": "cli-1", "receipt_requested": True, "ack_requested": True}
    assert receipt is True
    plain, _ = _chat_extras("cli-2", PEER, "", False, False, False)
    assert "ack_requested" not in plain


@pytest.mark.parametrize(("target", "channel"), [("all", ""), (PEER, "ops")])
def test_expect_ack_refuses_a_room(
    capsys: pytest.CaptureFixture[str], target: str, channel: str
) -> None:
    args = argparse.Namespace(target=target, channel=channel, expect_ack=True)
    assert _cmd_send(args) == 1
    assert "--expect-ack needs a directed target" in capsys.readouterr().out


def test_the_sync_windows_are_bounded_and_converted() -> None:
    args = argparse.Namespace(approval_hours=24.0, ack_minutes=30.0, ack_escalate_hours=2.0)
    assert cli_attention._hub_windows(args) == {
        "approval_ttl_seconds": 86400.0,
        "ack_seconds": 1800.0,
        "ack_escalate_seconds": 7200.0,
    }
    args.ack_minutes = 0.0
    with pytest.raises(AttentionStoreError, match="ack window"):
        cli_attention._hub_windows(args)
