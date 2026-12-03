# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — `synapse multihub observe` CLI regressions

from __future__ import annotations

import argparse
import json
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path

import pytest

from synapse_channel.cli_multihub import (
    _cmd_follow,
    _cmd_observe,
    _cmd_recover,
    _render,
    add_parsers,
)
from synapse_channel.core.journal import EventKind, record_multihub_equivocation
from synapse_channel.core.journal_replay import restore_active_multihub_quarantines
from synapse_channel.core.multihub_equivocation import FederationQuarantine
from synapse_channel.core.multihub_fold import fold_observed_state
from synapse_channel.core.multihub_follower import EventFetcher
from synapse_channel.core.multihub_merge import HubEvent
from synapse_channel.core.multihub_transport import MultiHubFetchError
from synapse_channel.core.persistence import EventStore, StoredEvent


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    add_parsers(parser.add_subparsers())
    return parser


def _args(*argv: str) -> argparse.Namespace:
    return _parser().parse_args(["multihub", *argv])


def _peer_db(tmp_path: Path, name: str = "peer-east.db") -> str:
    path = tmp_path / name
    store = EventStore(str(path))
    store.append(
        EventKind.LEDGER_TASK, {"task_id": "T1", "title": "build", "status": "open"}, ts=1.0
    )
    store.append(
        EventKind.LEDGER_TASK, {"task_id": "T2", "title": "test", "status": "done"}, ts=2.0
    )
    store.append(EventKind.CLAIM, {"task_id": "T1", "owner": "alpha"}, ts=3.0)
    store.append(EventKind.LEDGER_PROGRESS, {"task_id": "T1", "text": "started"}, ts=4.0)
    store.close()
    return str(path)


def test_observe_prints_board_claims_and_progress(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _args("observe", "--peer-db", _peer_db(tmp_path))
    assert _cmd_observe(args) == 0
    out = capsys.readouterr().out
    assert "observing peer 'peer-east' — 2 tasks, 1 progress notes, 1 observed claims" in out
    assert (
        "board (verified causal heads; display LWW among unresolved heads — "
        "non-authoritative):" in out
    )
    assert "[open] T1 — build [display source peer-east#1 @ 1]" in out
    assert "[done] T2 — test [display source peer-east#2 @ 2]" in out
    assert "observed claims (advisory — not granted):" in out
    assert "T1 -> alpha @ peer-east" in out


def test_observe_json_with_peer_id_override(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _args("observe", "--peer-db", _peer_db(tmp_path), "--peer-id", "east", "--json")
    assert _cmd_observe(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["peer_id"] == "east"
    assert payload["board"]["T2"]["status"] == "done"
    assert payload["board_policy"]["mode"] == "causal-head-then-display-lww"
    assert payload["board_policy"]["causal"] is False
    assert payload["board_provenance"]["T2"]["order_key"] == [2.0, "east", 2]
    assert payload["observed_claims"]["T1"]["hub_id"] == "east"  # tagged with the override id
    assert payload["observed_claims"]["T1"]["observed"] is True


def test_observe_on_an_empty_peer_omits_the_sections(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "empty.db"
    EventStore(str(empty)).close()
    args = _args("observe", "--peer-db", str(empty))
    assert _cmd_observe(args) == 0
    out = capsys.readouterr().out
    assert "0 tasks, 0 progress notes, 0 observed claims" in out
    # the section bodies are omitted (the count line still names them)
    assert "board:\n" not in out
    assert "observed claims (advisory" not in out


def test_render_reports_payload_free_unresolved_board_conflict(
    capsys: pytest.CaptureFixture[str],
) -> None:
    hostile_task = "T\x1b]52;c;YQ==\x07\nforged\u202e"
    state = fold_observed_state(
        [
            HubEvent(
                "west",
                2,
                2.0,
                EventKind.LEDGER_TASK,
                {"task_id": hostile_task, "title": "private west"},
            ),
            HubEvent(
                "east",
                1,
                1.0,
                EventKind.LEDGER_TASK,
                {"task_id": hostile_task, "title": "private east"},
            ),
        ]
    )

    _render(state, "observer", json_out=False)
    rendered = capsys.readouterr().out

    assert "board conflicts (unresolved causal heads — not proof of concurrency):" in rendered
    assert "east#1=" in rendered
    assert "west#2=" in rendered
    assert "private west" in rendered
    conflict_line = next(line for line in rendered.splitlines() if "east#1=" in line)
    assert "private east" not in conflict_line
    assert "private west" not in conflict_line
    assert "T\\x1b]52;c;YQ==\\x07\\nforged\\u202e" in conflict_line
    assert "\x1b" not in conflict_line
    assert "\x07" not in conflict_line
    assert "\u202e" not in conflict_line


def test_observe_reports_a_missing_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _args("observe", "--peer-db", str(tmp_path / "nope.db"))
    assert _cmd_observe(args) == 2
    assert "peer database not found" in capsys.readouterr().err


def test_observe_reports_a_corrupt_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"this is not a sqlite database")
    args = _args("observe", "--peer-db", str(corrupt))
    assert _cmd_observe(args) == 2
    assert "could not read peer event store" in capsys.readouterr().err


def test_observe_handles_a_store_that_fails_to_open(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An exclusive writer blocks the read-only open until the lock is released."""
    db = tmp_path / "present.db"
    EventStore(db).close()
    args = _args("observe", "--peer-db", str(db), "--json")
    with closing(sqlite3.connect(db)) as writer:
        assert writer.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
        writer.execute("BEGIN EXCLUSIVE")
        assert _cmd_observe(args) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "event_store_busy: database is locked or busy" in captured.err
        assert "--db-key-file" not in captured.err
        writer.rollback()

    assert _cmd_observe(args) == 0
    assert json.loads(capsys.readouterr().out)["board"] == {}


def test_observe_handles_a_read_failure_after_opening(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A read-only observer closes its reader when the event query fails."""
    from synapse_channel.core.persistence_reader import EventLogReader

    db = tmp_path / "present.db"
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("CREATE TABLE events (seq INTEGER PRIMARY KEY, ts REAL, kind TEXT)")
        connection.commit()
    original = db.read_bytes()
    opened: list[EventLogReader] = []

    def open_reader(path: str) -> EventLogReader:
        """Retain the actual read-only handle so closure can be checked after the command."""
        reader = EventLogReader(path)
        opened.append(reader)
        return reader

    args = _args("observe", "--peer-db", str(db), "--json")
    assert _cmd_observe(args, store_factory=open_reader) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "could not read peer event store: no such column: payload" in captured.err
    assert len(opened) == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        opened[0].count()
    assert db.read_bytes() == original


def test_peer_id_defaults_to_the_db_stem() -> None:
    args = _args("observe", "--peer-db", "/some/path/peer-west.db")
    assert args.peer_id is None  # the command fills the default from the stem


# --- follow (network pull) ---------------------------------------------------------------


def _peer_events() -> list[StoredEvent]:
    """The same coordination log as the observe fixture, as a fetched event batch."""
    return [
        StoredEvent(
            1, 1.0, EventKind.LEDGER_TASK, {"task_id": "T1", "title": "build", "status": "open"}
        ),
        StoredEvent(
            2, 2.0, EventKind.LEDGER_TASK, {"task_id": "T2", "title": "test", "status": "done"}
        ),
        StoredEvent(3, 3.0, EventKind.CLAIM, {"task_id": "T1", "owner": "alpha"}),
        StoredEvent(4, 4.0, EventKind.LEDGER_PROGRESS, {"task_id": "T1", "text": "started"}),
    ]


def _fetcher_factory(
    *,
    events: Sequence[StoredEvent] = (),
    error: Exception | None = None,
    captured: dict[str, object] | None = None,
) -> Callable[..., EventFetcher]:
    """Return an injectable fetcher factory that records its kwargs and replays events."""

    def factory(uri: str, **kwargs: object) -> EventFetcher:
        if captured is not None:
            captured.update(uri=uri, **kwargs)

        async def fetch(_after_seq: int) -> Sequence[StoredEvent]:
            if error is not None:
                raise error
            return events

        return fetch

    return factory


def test_follow_prints_board_claims_and_progress(capsys: pytest.CaptureFixture[str]) -> None:
    captured: dict[str, object] = {}
    args = _args("follow", "--peer-uri", "wss://east.example:8876/", "--limit", "50")
    factory = _fetcher_factory(events=_peer_events(), captured=captured)
    assert _cmd_follow(args, fetcher_factory=factory) == 0
    out = capsys.readouterr().out
    assert "observing peer 'east.example:8876'" in out
    assert "2 tasks, 1 progress notes, 1 observed claims" in out
    assert "T1 -> alpha @ east.example:8876" in out
    # the connection knobs are forwarded to the transport
    assert captured["uri"] == "wss://east.example:8876/"
    assert captured["local_id"] == "multihub-follower"
    assert captured["limit"] == 50
    assert captured["timeout"] == 10.0
    assert captured["token"] is None


def test_follow_makes_peer_controls_visible(capsys: pytest.CaptureFixture[str]) -> None:
    hostile = "remote\x1b]52;c;YQ==\x07\nforged\u202e"
    events = [
        StoredEvent(
            1,
            1.0,
            EventKind.LEDGER_TASK,
            {"task_id": hostile, "title": hostile, "status": hostile},
        ),
        StoredEvent(2, 2.0, EventKind.CLAIM, {"task_id": hostile, "owner": hostile}),
    ]
    args = _args("follow", "--peer-uri", "wss://east/", "--peer-id", hostile)

    assert _cmd_follow(args, fetcher_factory=_fetcher_factory(events=events)) == 0

    rendered = capsys.readouterr().out
    assert "remote\\x1b]52;c;YQ==\\x07\\nforged\\u202e" in rendered
    assert "\x1b" not in rendered
    assert "\x07" not in rendered
    assert "\u202e" not in rendered


def test_follow_json_with_peer_id_and_token(capsys: pytest.CaptureFixture[str]) -> None:
    captured: dict[str, object] = {}
    args = _args(
        "follow", "--peer-uri", "wss://h/", "--peer-id", "east", "--token", "s3cret", "--json"
    )
    factory = _fetcher_factory(events=_peer_events(), captured=captured)
    assert _cmd_follow(args, fetcher_factory=factory) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["peer_id"] == "east"
    assert payload["board"]["T2"]["status"] == "done"
    assert payload["observed_claims"]["T1"]["hub_id"] == "east"
    assert captured["token"] == "s3cret"


def test_follow_reports_a_failed_pull(capsys: pytest.CaptureFixture[str]) -> None:
    args = _args("follow", "--peer-uri", "wss://down/")
    factory = _fetcher_factory(error=MultiHubFetchError("connection refused"))
    assert _cmd_follow(args, fetcher_factory=factory) == 2
    assert "could not follow peer hub: connection refused" in capsys.readouterr().err


def test_follow_reports_equivocation_without_printing_payloads(
    capsys: pytest.CaptureFixture[str],
) -> None:
    events = [
        StoredEvent(1, 1.0, EventKind.LEDGER_TASK, {"task_id": "T", "secret": "first"}),
        StoredEvent(1, 1.0, EventKind.LEDGER_TASK, {"task_id": "T", "secret": "second"}),
    ]
    args = _args("follow", "--peer-uri", "wss://east/")

    assert _cmd_follow(args, fetcher_factory=_fetcher_factory(events=events)) == 2

    error = capsys.readouterr().err
    assert "peer 'east' equivocated at sequence 1" in error
    assert "first" not in error
    assert "second" not in error


def test_follow_peer_id_defaults_to_the_host() -> None:
    args = _args("follow", "--peer-uri", "wss://east.example:8876/path")
    assert args.peer_id is None  # the command fills the default from the URI host


def test_recover_records_explicit_durable_ceremony(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "hub.db"
    store = EventStore(path)
    record_multihub_equivocation(
        store,
        FederationQuarantine(
            peer_id="east",
            seq=7,
            accepted_fingerprint="a" * 64,
            conflicting_fingerprint="b" * 64,
            detected_at=50.0,
            observer_id="local",
        ),
    )
    store.close()
    args = _args(
        "recover",
        "--journal",
        str(path),
        "--peer-id",
        "east",
        "--operator",
        "incident-commander",
        "--reason",
        "verified checkpoint",
        "--new-log-generation",
        "east-g2",
    )

    assert _cmd_recover(args) == 0
    assert "recorded recovery for peer 'east'" in capsys.readouterr().out
    reopened = EventStore(path)
    assert restore_active_multihub_quarantines(reopened) == {}
    assert reopened.read_all()[-1].payload["reason_sha256"]
    assert "verified checkpoint" not in str(reopened.read_all()[-1].payload)
    reopened.close()

    assert _cmd_recover(args) == 2
    assert "is not quarantined" in capsys.readouterr().err


def test_recover_refuses_a_missing_journal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _args(
        "recover",
        "--journal",
        str(tmp_path / "missing.db"),
        "--peer-id",
        "east",
        "--operator",
        "operator",
        "--reason",
        "verified",
        "--new-log-generation",
        "east-g2",
    )
    assert _cmd_recover(args) == 2
    assert "hub journal not found" in capsys.readouterr().err


def test_follow_pin_forwards_a_pinned_connector(capsys: pytest.CaptureFixture[str]) -> None:
    """``--pin`` hands the transport a connector; the other knobs stay untouched."""
    captured: dict[str, object] = {}
    args = _args("follow", "--peer-uri", "wss://h/", "--pin", "sha256:" + "a" * 64)
    factory = _fetcher_factory(events=_peer_events(), captured=captured)
    assert _cmd_follow(args, fetcher_factory=factory) == 0
    assert callable(captured["connector"])
    assert captured["token"] is None
    assert "observing peer 'h'" in capsys.readouterr().out


def test_follow_without_pin_passes_no_connector() -> None:
    """Without ``--pin`` the factory sees no connector key, keeping the default transport."""
    captured: dict[str, object] = {}
    args = _args("follow", "--peer-uri", "wss://h/")
    factory = _fetcher_factory(events=(), captured=captured)
    assert _cmd_follow(args, fetcher_factory=factory) == 0
    assert "connector" not in captured


def test_follow_pin_refuses_a_plaintext_peer(capsys: pytest.CaptureFixture[str]) -> None:
    """``--pin`` with a ws:// URI fails closed through the real transport, exit 2."""
    args = _args("follow", "--peer-uri", "ws://localhost:1/", "--pin", "sha256:" + "0" * 64)
    assert _cmd_follow(args) == 2
    assert "requires a wss://" in capsys.readouterr().err
