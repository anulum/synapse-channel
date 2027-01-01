# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — orphaned mailboxes are found from the journal alone
"""A name with pending mail and no journalled activity for long enough is an orphan.

The core tests build journal events directly. The command tests write a real
event store and read it back read-only through ``synapse mailbox orphans``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.cli import build_parser
from synapse_channel.cli_doctor_mailbox import DoctorRoster
from synapse_channel.cli_mailbox import DEFAULT_LIMIT, _cmd_orphans
from synapse_channel.cli_mailbox_query import non_negative_days, positive_days
from synapse_channel.core.event_row_mac import load_or_create_row_mac_key, row_mac_key_path
from synapse_channel.core.journal import EventKind
from synapse_channel.core.mailbox_orphans import (
    MailboxStanding,
    mailbox_standings,
    orphaned_mailboxes,
    project_of,
)
from synapse_channel.core.persistence import EventStore, StoredEvent

DAY = 86_400.0
NOW = 100 * DAY


def _chat(seq: int, ts: float, sender: str, target: str, **extra: Any) -> StoredEvent:
    payload = {"sender": sender, "target": target, "payload": f"m{seq}", **extra}
    return StoredEvent(seq, ts, EventKind.CHAT, payload)


def _mark(seq: int, ts: float, identity: str, through: int) -> StoredEvent:
    payload = {"identity": identity, "through_seq": through, "source": "ack"}
    return StoredEvent(seq, ts, EventKind.MAILBOX_WATERMARK, payload)


def _by_name(events: list[StoredEvent]) -> dict[str, MailboxStanding]:
    return {item.identity: item for item in mailbox_standings(events)}


def test_pending_mail_counts_only_directed_chats_after_the_watermark() -> None:
    events = [
        _chat(1, 1.0, "P/a", "P/b"),
        _chat(2, 2.0, "P/a", "P/b"),
        _mark(3, 3.0, "P/b", 1),
        _chat(4, 4.0, "P/a", "P/b"),
        _chat(5, 5.0, "P/b", "P/b"),
        _chat(6, 6.0, "P/a", "all"),
        _chat(7, 7.0, "P/a", "P/b", channel="ops"),
        _chat(8, 8.0, "P/a", "P/b, ,Q/c"),
    ]
    standing = _by_name(events)["P/b"]
    assert (standing.pending, standing.watermark) == (3, 1)
    assert standing.oldest_pending_ts == 2.0
    assert standing.last_activity_ts == 5.0
    assert _by_name(events)["Q/c"].pending == 1


def test_a_role_mailbox_counts_role_mail_after_its_own_watermark() -> None:
    """Once a holder acknowledged role mail, the role is its own mailbox in its project."""
    events = [
        _chat(1, 1.0, "X/z", "P/reviewer"),
        _chat(2, 2.0, "X/z", "P/reviewer"),
        _mark(3, 3.0, "role:P/reviewer", 1),
        _chat(4, 4.0, "P/a", "P/review?r"),
        _chat(5, 5.0, "X/z", "P/reviewer,P/a"),
        _chat(6, 6.0, "X/z", "P/a"),
        _chat(7, 7.0, "X/z", "P/a?"),
    ]
    standings = _by_name(events)
    role = standings["role:P/reviewer"]
    assert "P/reviewer" not in standings
    assert (role.project, role.pending, role.watermark) == ("P", 3, 1)
    assert (role.oldest_pending_ts, role.last_activity_ts) == (2.0, 3.0)
    assert standings["P/a"].pending == 2
    assert project_of("role:P/reviewer") == "P"


def test_project_and_glob_targets_reach_every_listed_name() -> None:
    """A bare project and a single-name glob are directed; ``P/*`` is an audience, as in the hub."""
    events = [
        _chat(1, 1.0, "X/z", "P/a"),
        _chat(2, 2.0, "X/z", "P/b"),
        _chat(3, 3.0, "X/z", "P"),
        _chat(4, 4.0, "X/z", "P/?"),
        _chat(5, 5.0, "X/z", "seat@OTHER-HUB"),
        _chat(6, 6.0, "X/z", "P/*"),
    ]
    standings = _by_name(events)
    assert standings["P/a"].pending == 3
    assert standings["P/b"].pending == 3
    assert "seat@OTHER-HUB" not in standings
    assert project_of("P/a") == "P" and project_of("bare") == "bare"


def test_a_watermark_never_counts_beyond_its_own_event() -> None:
    events = [_chat(1, 1.0, "X/z", "P/a"), _mark(2, 2.0, "P/a", 99), _chat(3, 3.0, "X/z", "P/a")]
    standing = _by_name(events)["P/a"]
    assert (standing.watermark, standing.pending) == (2, 1)


def test_a_sidecar_counts_as_activity_of_its_owner() -> None:
    events = [_chat(1, 10.0, "X/z", "P/a"), _chat(2, 20.0, "P/a-rx", "X/z")]
    assert _by_name(events)["P/a"].last_activity_ts == 20.0


def test_a_send_only_sidecar_counts_as_activity_of_its_owner() -> None:
    """A seat that sends through ``-tx`` is active under its own name."""
    events = [_chat(1, 10.0, "X/z", "P/a"), _chat(2, 20.0, "P/a-tx", "X/z")]
    assert _by_name(events)["P/a"].last_activity_ts == 20.0


def test_a_release_sidecar_is_not_activity_of_its_seat() -> None:
    """A claim-release sidecar says nothing about the seat being at work."""
    events = [_chat(1, 10.0, "X/z", "P/a"), _chat(2, 20.0, "P/a-release", "X/z")]
    assert _by_name(events)["P/a"].last_activity_ts is None


def test_a_connected_send_only_sidecar_keeps_its_owner_off_the_list() -> None:
    """A live ``-tx`` connection shows that its owner is around."""
    standings = mailbox_standings([_chat(1, NOW - 30 * DAY, "X/z", "P/a")])
    assert orphaned_mailboxes(standings, now=NOW, dormant_after_days=7, active=["P/a-tx"]) == []
    assert len(orphaned_mailboxes(standings, now=NOW, dormant_after_days=7)) == 1


def test_events_without_a_name_change_nothing() -> None:
    events = [
        StoredEvent(1, 1.0, EventKind.CLAIM, {"task_id": "T"}),
        _mark(2, 2.0, " ", 1),
        _chat(3, 3.0, "", "P/a"),
    ]
    standings = _by_name(events)
    assert list(standings) == ["P/a"]
    assert standings["P/a"].last_activity_ts is None


def test_orphans_are_quiet_names_with_pending_mail() -> None:
    events = [
        _chat(1, NOW - 30 * DAY, "X/z", "P/old"),
        _chat(2, NOW - 30 * DAY, "P/old", "X/z"),
        _chat(3, NOW - 3 * DAY, "X/z", "P/recent"),
        _chat(4, NOW - 3 * DAY, "P/recent", "X/z"),
        _chat(5, NOW - 2 * DAY, "X/z", "P/never"),
        _chat(6, NOW - 2 * DAY, "X/z", "P/never"),
        _chat(7, NOW - 2 * DAY, "X/z", "P/connected"),
        _chat(8, NOW - 2 * DAY, "X/z", "Q/other"),
        _chat(9, NOW - 9 * DAY, "P/drained", "X/z"),
        _mark(10, NOW - 9 * DAY, "P/drained", 9),
        _chat(11, NOW - 7 * DAY, "P/edge", "X/z"),
        _chat(12, NOW - 7 * DAY, "X/z", "P/edge"),
    ]
    standings = mailbox_standings(events)
    orphans = orphaned_mailboxes(
        standings, now=NOW, dormant_after_days=7, active=["P/connected-rx"], project="P"
    )
    assert [item.identity for item in orphans] == ["P/never", "P/edge", "P/old"]
    assert orphans[0].dormant_for(NOW) is None
    assert orphans[2].dormant_for(NOW) == 30 * DAY
    everyone = orphaned_mailboxes(standings, now=NOW, dormant_after_days=7)
    assert {item.identity for item in everyone} == {
        "P/never",
        "P/edge",
        "P/old",
        "P/connected",
        "Q/other",
    }


@pytest.mark.parametrize(
    "days",
    [-1.0, -0.001, float("nan"), float("inf"), float("-inf"), 10**400, True, False],
)
def test_the_dormancy_period_must_be_non_negative_and_finite(days: float) -> None:
    with pytest.raises(ValueError, match="non-negative and finite"):
        orphaned_mailboxes([], now=NOW, dormant_after_days=days)


def test_zero_dormancy_includes_just_ended_names_while_skipping_active_ones(
    tmp_path: Path,
) -> None:
    """Zero dormancy selects every inactive mailbox with pending mail, never live or clean ones."""
    events = [
        _chat(1, NOW, "P/just-left", "X/z"),
        _chat(2, NOW, "X/z", "P/just-left"),
        _chat(3, NOW + 1.0, "P/skewed", "X/z"),
        _chat(4, NOW + 1.0, "X/z", "P/skewed"),
        _chat(5, NOW, "X/z", "P/never"),
        _chat(6, NOW, "X/z", "P/online"),
        _chat(7, NOW, "P/clean", "X/z"),
    ]
    standings = mailbox_standings(events)
    default_orphans = orphaned_mailboxes(
        standings, now=NOW, dormant_after_days=7, active=["P/online-rx"], project="P"
    )
    assert [item.identity for item in default_orphans] == ["P/never"]
    for zero in (0, -0.0):
        immediate = orphaned_mailboxes(
            standings, now=NOW, dormant_after_days=zero, active=["P/online-rx"], project="P"
        )
        assert [item.identity for item in immediate] == ["P/just-left", "P/never", "P/skewed"]

    db = _store(tmp_path)
    code, lines = _orphans(db, "--active", "P/here", now=4.0)
    assert (code, lines) == (0, ["no orphaned mailboxes (quiet for 7 days or more)"])
    for flag_value in ("0", "-0"):
        code, lines = _orphans(
            db, "--dormant-after-days", flag_value, "--active", "P/here", now=4.0
        )
        assert code == 0
        assert [line.split()[1] for line in lines[:-1]] == ["P/gone", "X/z"]
        assert lines[-1] == "3 pending messages in 2 orphaned mailboxes (quiet for 0 days or more)"


def _store(tmp_path: Path) -> Path:
    db = tmp_path / "hub.db"
    with EventStore(db) as store:
        store.append(EventKind.CHAT, {"sender": "X/z", "target": "P/gone", "payload": "a"}, ts=1.0)
        store.append(EventKind.CHAT, {"sender": "P/gone", "target": "X/z", "payload": "b"}, ts=2.0)
        store.append(EventKind.CHAT, {"sender": "X/z", "target": "P/gone", "payload": "c"}, ts=3.0)
        store.append(EventKind.CHAT, {"sender": "X/z", "target": "P/here", "payload": "d"}, ts=4.0)
    return db


def _orphans(db: Path, *extra: str, now: float = NOW) -> tuple[int, list[str]]:
    args = build_parser().parse_args(["mailbox", "orphans", str(db), *extra])
    lines: list[str] = []
    return _cmd_orphans(args, clock=lambda: now, write=lines.append), lines


def test_the_command_lists_orphans_from_a_real_store(tmp_path: Path) -> None:
    db = _store(tmp_path)
    code, lines = _orphans(db)
    assert code == 0
    assert lines == [
        "      2  P/gone  last active 1970-01-01  oldest pending 1970-01-01",
        "      1  P/here  last active never  oldest pending 1970-01-01",
        "      1  X/z  last active 1970-01-01  oldest pending 1970-01-01",
        "4 pending messages in 3 orphaned mailboxes (quiet for 7 days or more)",
    ]
    code, lines = _orphans(db, "--active", "P/here", "--project", "P")
    assert code == 0 and len(lines) == 2


def test_the_command_reports_no_orphans_and_writes_json(tmp_path: Path) -> None:
    db = _store(tmp_path)
    code, lines = _orphans(db, "--dormant-after-days", "200", "--active", "P/here", now=3 * DAY)
    assert (code, lines) == (0, ["no orphaned mailboxes (quiet for 200 days or more)"])
    code, lines = _orphans(db, "--json")
    document = json.loads(lines[0])
    assert document["orphaned_names"] == 3 and document["orphaned_messages"] == 4
    assert document["orphans"][0] == {
        "identity": "P/gone",
        "project": "P",
        "pending": 2,
        "watermark": 0,
        "last_activity": "1970-01-01",
        "quiet_days": round((NOW - 2.0) / DAY, 1),
        "oldest_pending": "1970-01-01",
        "roles": [],
    }
    assert document["orphans"][1]["identity"] == "P/here"
    assert document["orphans"][1]["quiet_days"] is None
    assert document["roles"] == "per mailbox: the roles it last bound, from role_binding events"


def test_the_text_view_is_bounded_unless_all_is_asked(tmp_path: Path) -> None:
    db = tmp_path / "hub.db"
    with EventStore(db) as store:
        for index in range(DEFAULT_LIMIT + 2):
            payload = {"sender": "X/z", "target": f"P/s{index:02d}", "payload": "x"}
            store.append(EventKind.CHAT, payload, ts=1.0)
    _code, lines = _orphans(db)
    assert len(lines) == DEFAULT_LIMIT + 1
    assert lines[-1].endswith("; 2 more with --all")
    _code, lines = _orphans(db, "--all")
    assert len(lines) == DEFAULT_LIMIT + 3


def test_the_row_key_beside_the_store_is_used_by_default(tmp_path: Path) -> None:
    db = _store(tmp_path)
    load_or_create_row_mac_key(row_mac_key_path(db), current_max_seq=4, log_has_macs=False)
    assert _orphans(db)[0] == 0
    explicit = tmp_path / "elsewhere.key"
    load_or_create_row_mac_key(explicit, current_max_seq=4, log_has_macs=False)
    assert _orphans(db, "--row-mac-key", str(explicit))[0] == 0


def test_a_missing_store_or_key_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _orphans(tmp_path / "absent.db")[0] == 1
    assert "synapse mailbox orphans: existing event journal is required" in capsys.readouterr().err
    db = _store(tmp_path)
    assert _orphans(db, "--row-mac-key", str(tmp_path / "no.key"))[0] == 1
    assert "row-authentication key" in capsys.readouterr().err


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink boundary")
def test_a_store_under_a_symlinked_folder_names_the_link(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The row key beside a store reached through a symlinked folder is refused by name."""
    real = tmp_path / "real"
    real.mkdir()
    db = _store(real)
    load_or_create_row_mac_key(row_mac_key_path(db), current_max_seq=4, log_has_macs=False)
    link = tmp_path / "home-link"
    link.symlink_to(real, target_is_directory=True)
    assert _orphans(link / "hub.db")[0] == 1
    error = capsys.readouterr().err
    assert f"{link} is a symlink" in error
    assert "Not a directory" not in error
    assert _orphans(db)[0] == 0


@pytest.mark.parametrize("text", ["0", "-2", "inf", "seven"])
def test_the_day_option_refuses_what_is_not_a_positive_number(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        positive_days(text)
    assert positive_days("1.5") == 1.5


@pytest.mark.parametrize("text", ["-2", "-0.1", "inf", "-inf", "nan", "seven"])
def test_non_negative_days_accepts_zero_and_refuses_negative_or_non_finite(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        non_negative_days(text)
    assert non_negative_days("0") == 0.0
    zero = non_negative_days("-0")
    assert zero == 0.0 and math.copysign(1.0, zero) == 1.0
    assert non_negative_days("1.5") == 1.5


def test_live_names_are_active_and_the_probe_is_not_counted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--live reads the hub roster; a connected name is never an orphan."""
    db = _store(tmp_path)
    seen: list[dict[str, Any]] = []

    async def roster(**kwargs: Any) -> DoctorRoster:
        seen.append(kwargs)
        return DoctorRoster(agents=("P/gone", "mailbox-orphans"), mailbox_pending=None)

    args = build_parser().parse_args(
        ["mailbox", "orphans", str(db), "--live", "--uri", "ws://hub", "--json"]
    )
    lines: list[str] = []
    assert _cmd_orphans(args, clock=lambda: NOW, write=lines.append, roster_probe=roster) == 0
    document = json.loads(lines[0])
    assert [row["identity"] for row in document["orphans"]] == ["P/here", "X/z"]
    assert document["live_roster"] == 1
    assert (seen[0]["uri"], seen[0]["name"]) == ("ws://hub", "mailbox-orphans")

    async def silent(**_kwargs: Any) -> None:
        return None

    plain = build_parser().parse_args(["mailbox", "orphans", str(db), "--live", "--uri", "ws://x"])
    assert _cmd_orphans(plain, clock=lambda: NOW, write=lines.append, roster_probe=silent) == 1
    assert "no live roster from ws://x" in capsys.readouterr().err
    offline = build_parser().parse_args(["mailbox", "orphans", str(db), "--json"])
    lines.clear()
    assert _cmd_orphans(offline, clock=lambda: NOW, write=lines.append, roster_probe=silent) == 0
    assert json.loads(lines[0])["live_roster"] is None


def test_a_role_mailbox_starts_at_its_plain_names_watermark_offline() -> None:
    events = [
        _chat(1, 1.0, "X/z", "P/reviewer"),
        _chat(2, 2.0, "X/z", "P/reviewer"),
        _mark(3, 3.0, "P/reviewer", 2),
        _chat(4, 4.0, "X/z", "P/reviewer"),
        _mark(5, 5.0, "role:P/reviewer", 1),
    ]
    role = _by_name(events)["role:P/reviewer"]
    assert (role.watermark, role.pending, role.oldest_pending_ts) == (2, 1, 4.0)


def test_role_bindings_name_a_quiet_names_roles_and_give_roles_mailboxes() -> None:
    """A journalled binding shows the roles a name last held; a sidecar's count for its owner."""
    events = [
        StoredEvent(1, 1.0, EventKind.ROLE_BINDING, {"identity": "P/gone", "roles": ["P/lead"]}),
        StoredEvent(
            2, 2.0, EventKind.ROLE_BINDING, {"identity": "P/gone-rx", "roles": [" P/triage ", ""]}
        ),
        StoredEvent(3, 3.0, EventKind.ROLE_BINDING, {"identity": "", "roles": ["P/x"]}),
        StoredEvent(4, 4.0, EventKind.ROLE_BINDING, {"identity": "P/odd", "roles": "P/x"}),
        _chat(5, 5.0, "X/z", "P/gone"),
        _chat(6, 6.0, "X/z", "P/lead"),
        StoredEvent(7, 7.0, EventKind.ROLE_BINDING, {"identity": "P/gone", "roles": ["P/lead", 3]}),
    ]
    standings = _by_name(events)
    assert standings["P/gone"].roles == ("P/lead", "P/triage")
    assert standings["P/gone"].last_activity_ts == 7.0
    assert standings["role:P/lead"].pending == 1
    assert standings["role:P/lead"].roles == ()
    assert "P/lead" not in standings and "P/odd" not in standings


def test_the_text_line_names_the_last_roles(tmp_path: Path) -> None:
    db = tmp_path / "hub.db"
    with EventStore(db) as store:
        store.append(EventKind.ROLE_BINDING, {"identity": "P/gone", "roles": ["P/lead"]}, ts=1.0)
        store.append(EventKind.CHAT, {"sender": "X/z", "target": "P/gone", "payload": "a"}, ts=1.0)
    _code, lines = _orphans(db)
    assert lines[0] == (
        "      1  P/gone  last active 1970-01-01  oldest pending 1970-01-01  roles P/lead"
    )


def test_a_dormant_presence_holder_belongs_to_its_project_unless_live() -> None:
    events = [
        _chat(1, NOW - 10 * DAY, "X/z", "P-presence"),
        _chat(2, NOW - 10 * DAY, "X/z", "Q-presence"),
    ]
    standings = mailbox_standings(events)
    assert {item.identity: item.project for item in standings} == {
        "P-presence": "P",
        "Q-presence": "Q",
    }
    offline = orphaned_mailboxes(standings, now=NOW, dormant_after_days=7, project="P")
    assert [item.identity for item in offline] == ["P-presence"]
    live = orphaned_mailboxes(
        standings, now=NOW, dormant_after_days=7, active=["P-presence"], project="P"
    )
    assert live == []
