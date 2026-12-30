# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests of what a sender says it needs from the receiver
"""The mark of a message comes from its fields and its sender, never from its text."""

from __future__ import annotations

import pytest

from synapse_channel.core.wake_marks import WakeMark, only_notices, wake_mark

PEER = "ALPHA/claude-1"


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({}, WakeMark.UNMARKED),
        ({"notice": False, "ack_requested": False, "priority": False}, WakeMark.UNMARKED),
        ({"payload": "for information only, no answer needed"}, WakeMark.UNMARKED),
        ({"notice": True}, WakeMark.NOTICE),
        ({"notice": True, "payload": "please answer at once"}, WakeMark.NOTICE),
        ({"ack_requested": True}, WakeMark.ASKS),
        ({"priority": True}, WakeMark.PRIORITY),
        ({"priority": True, "ack_requested": True}, WakeMark.PRIORITY),
        ({"notice": True, "ack_requested": True}, WakeMark.CONTRADICTORY),
        ({"notice": True, "priority": True}, WakeMark.CONTRADICTORY),
        ({"notice": 1}, WakeMark.MALFORMED),
        ({"notice": "true"}, WakeMark.MALFORMED),
        ({"notice": None}, WakeMark.MALFORMED),
        ({"notice": True, "ack_requested": "no"}, WakeMark.MALFORMED),
        ({"notice": True, "priority": 0}, WakeMark.MALFORMED),
    ],
)
def test_the_mark_follows_the_fields(fields: dict[str, object], expected: WakeMark) -> None:
    assert wake_mark({"sender": PEER, **fields}) is expected


@pytest.mark.parametrize("sender", ["CEO", "CEO/claude-1", "CEO/codex-2"])
def test_a_notice_of_a_lead_is_no_plain_notice(sender: str) -> None:
    assert wake_mark({"sender": sender, "notice": True}) is WakeMark.LEAD
    assert wake_mark({"sender": sender}) is WakeMark.LEAD
    assert wake_mark({"sender": sender, "notice": True, "priority": True}) is WakeMark.CONTRADICTORY


@pytest.mark.parametrize("sender", ["CEO-HELPERS/claude-1", "ALPHA/CEO", "ceo", ""])
def test_a_name_that_only_resembles_a_lead_is_an_ordinary_sender(sender: str) -> None:
    assert wake_mark({"sender": sender, "notice": True}) is WakeMark.NOTICE


def test_a_message_without_a_sender_can_still_be_a_notice() -> None:
    assert wake_mark({"notice": True}) is WakeMark.NOTICE


@pytest.mark.parametrize("other", [mark for mark in WakeMark if mark is not WakeMark.NOTICE])
def test_one_message_of_another_kind_makes_the_wake_needed(other: WakeMark) -> None:
    assert only_notices([WakeMark.NOTICE, WakeMark.NOTICE])
    assert not only_notices([WakeMark.NOTICE, other, WakeMark.NOTICE])
    assert not only_notices([other])


def test_a_wake_without_a_message_holds_no_notice() -> None:
    assert not only_notices([])
