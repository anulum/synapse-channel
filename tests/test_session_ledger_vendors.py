# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for where each vendor keeps a running agent's session
"""Each vendor's session id shape, its options, and the stores a session id is read from.

The stores are built in the shapes the installed CLIs write (Grok 1.0.100,
Gemini CLI 0.73.0, Kimi Code 2.4.1, OpenCode 1.19.5), with made-up content.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from synapse_channel import session_ledger_vendors as vendors
from synapse_channel.session_ledger_vendors import (
    SESSION_FLAGS,
    SESSION_ID_SHAPES,
    STORE_SOURCES,
    Agent,
    flag_session,
    gemini_session,
    grok_session,
    is_session_id,
    kimi_session,
    opencode_session,
    resumable,
    store_session,
)

UUID_A = "11111111-2222-3333-4444-555555555555"
UUID_B = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
KIMI_A = f"session_{UUID_A}"
KIMI_B = f"session_{UUID_B}"
OPEN_A = "ses_eb4a3c45bffetFRSAJVp55"
OPEN_B = "ses_eb4a846d9ffej2JqXzJ5fq"
CWD = "/work/project"
STARTED = 1_800_000_000.0
AGENT = Agent({900: 90, 901: 91}, STARTED, CWD)


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat().replace("+00:00", "Z")


# --- shapes and options --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("vendor", "value", "valid"),
    [
        ("claude", UUID_A, True),
        ("codex", UUID_A, True),
        ("grok", UUID_A, True),
        ("gemini", UUID_A, True),
        ("agy", UUID_A, True),
        ("kimi", KIMI_A, True),
        ("opencode", OPEN_A, True),
        ("kimi", UUID_A, False),  # Kimi's id carries its prefix
        ("opencode", UUID_A, False),
        ("claude", KIMI_A, False),
        ("gemini", "latest", False),  # Gemini's other resume values are not ids
        ("gemini", "5", False),
        ("claude", UUID_B.upper(), False),
        ("claude", f"{UUID_A}\n", False),
        ("opencode", "ses_short", False),
        ("claude", "--dangerously-skip-permissions", False),
        ("claude", 7, False),
        ("claude", None, False),
        ("unlisted", UUID_A, False),
        (None, UUID_A, False),
    ],
)
def test_an_id_is_valid_only_in_its_vendors_shape(
    vendor: str | None, value: object, valid: bool
) -> None:
    assert is_session_id(vendor, value) is valid


def test_every_vendor_with_options_has_a_shape() -> None:
    assert set(SESSION_FLAGS) == set(SESSION_ID_SHAPES)
    assert set(STORE_SOURCES) <= set(SESSION_ID_SHAPES)


@pytest.mark.parametrize(
    ("vendor", "argv", "found"),
    [
        ("claude", ("claude", "--resume", UUID_A), UUID_A),
        ("claude", ("claude", "--session-id", UUID_A), UUID_A),
        ("claude", ("claude", f"--resume={UUID_A}"), UUID_A),
        ("codex", ("node", "/x/codex.js", "resume", UUID_A), UUID_A),
        ("grok", ("grok", "-s", UUID_A), UUID_A),
        ("gemini", ("gemini", "--resume", UUID_A), UUID_A),
        ("gemini", ("gemini", "--resume", "latest"), None),
        ("agy", ("agy", "--conversation", UUID_A), UUID_A),
        ("kimi", ("kimi", "-S", KIMI_A), KIMI_A),
        ("kimi", ("kimi", "--session", UUID_A), None),  # the wrong shape for Kimi
        ("opencode", ("opencode", "--session", OPEN_A), OPEN_A),
        ("opencode", ("opencode", "--session", OPEN_A, "--fork"), None),  # a new session
        ("grok", ("grok", "--resume", UUID_A, "--fork-session"), None),
        ("codex", ("codex", "--resume", UUID_A), None),  # not Codex's own form
        ("claude", ("claude", "--conversation", UUID_A), None),
        ("claude", ("claude", "--model=opus", "--resume"), None),
        (None, ("vim", "--resume", UUID_A), None),
    ],
)
def test_an_option_of_the_vendors_own_names_the_session(
    vendor: str | None, argv: tuple[str, ...], found: str | None
) -> None:
    assert flag_session(vendor, [argv]) == found


def test_a_later_process_can_name_the_session_when_an_earlier_one_forks() -> None:
    argvs = [("opencode", "-s", OPEN_B, "--fork"), ("opencode", "-s", OPEN_A)]
    assert flag_session("opencode", argvs) == OPEN_A


# --- reading the stores ----------------------------------------------------------------------


def test_a_store_file_is_read_whole_or_not_at_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "store.json"
    assert vendors._read_text(path) is None  # missing
    path.write_text("[1, 2]", encoding="utf-8")
    assert vendors._read_text(path) == "[1, 2]"
    monkeypatch.setattr(vendors, "MAX_STORE_BYTES", 3)
    assert vendors._read_text(path) is None  # larger than the bound: never cut short


def test_malformed_json_gives_nothing() -> None:
    assert vendors._json(None) is None
    assert vendors._json("{") is None
    assert vendors._json("[" * 5000 + "]" * 5000) is None  # nested past the bound
    assert vendors._json('{"a": 1}') == {"a": 1}


def test_only_the_first_line_of_a_chat_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "session-a.jsonl"
    assert vendors._first_line(path) is None  # missing
    path.write_text('{"sessionId": "x"}\n' + "y" * 100, encoding="utf-8")
    monkeypatch.setattr(vendors, "MAX_STORE_BYTES", 10)  # the whole file is never read
    assert vendors._first_line(path) == {"sessionId": "x"}
    path.write_text("[1]\n", encoding="utf-8")
    assert vendors._first_line(path) is None  # not an object
    monkeypatch.setattr(vendors, "MAX_HEADER_BYTES", 5)
    path.write_text('{"sessionId": "x"}\n', encoding="utf-8")
    assert vendors._first_line(path) is None  # cut short by the bound: not read as an object


def test_only_object_lines_are_read(tmp_path: Path) -> None:
    path = tmp_path / "index.jsonl"
    path.write_text('{"a": 1}\n[2]\nnot json\n\n{"b": 3}\n', encoding="utf-8")
    assert list(vendors._lines(path)) == [{"a": 1}, {"b": 3}]
    assert list(vendors._lines(tmp_path / "missing.jsonl")) == []


def test_exactly_one_id_of_the_shape_is_trusted() -> None:
    assert vendors._only("kimi", set()) is None
    assert vendors._only("kimi", {KIMI_A}) == KIMI_A
    assert vendors._only("kimi", {KIMI_A, KIMI_B}) is None  # two fit: neither is trusted
    assert vendors._only("kimi", {KIMI_A, UUID_B}) == KIMI_A  # a wrong shape is not a candidate


def test_a_timestamp_is_read_as_utc_seconds() -> None:
    assert vendors._epoch("2026-07-13T17:49:57.074Z") == pytest.approx(1_783_964_997.074)
    assert vendors._epoch("2026-07-13T17:49:57+00:00") == 1_783_964_997.0
    assert vendors._epoch("yesterday") is None
    assert vendors._epoch(1_783_964_997) is None


# --- Grok ----------------------------------------------------------------------------------


def _grok(home: Path, entries: object) -> None:
    folder = home / ".grok"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "active_sessions.json").write_text(json.dumps(entries), encoding="utf-8")


def _grok_entry(session: str, pid: object, pid_start: object) -> dict[str, object]:
    return {
        "session_id": session,
        "pid": pid,
        "pid_start": pid_start,
        "cwd": CWD,
        "opened_at": "2026-12-09T11:45:11.970000000Z",
    }


def test_grok_names_the_session_of_the_process_and_its_start(tmp_path: Path) -> None:
    assert grok_session(AGENT, tmp_path) is None  # no list
    _grok(tmp_path, {"not": "a list"})
    assert grok_session(AGENT, tmp_path) is None
    _grok(
        tmp_path,
        [
            "not an entry",
            _grok_entry(UUID_B, 900, 12345),  # the same pid, a different process
            _grok_entry(UUID_B, 902, 90),  # another process
            _grok_entry(UUID_B, "900", 90),  # a pid that is not a number
            _grok_entry(UUID_A, 901, 91),  # the agent's own child
        ],
    )
    assert grok_session(AGENT, tmp_path) == UUID_A
    _grok(tmp_path, [_grok_entry(UUID_A, 900, 90), _grok_entry(UUID_B, 901, 91)])
    assert grok_session(AGENT, tmp_path) is None  # two sessions for one agent
    _grok(tmp_path, [_grok_entry("not-a-uuid", 900, 90)])
    assert grok_session(AGENT, tmp_path) is None


# --- Gemini --------------------------------------------------------------------------------


def _gemini_projects(home: Path, projects: object) -> None:
    folder = home / ".gemini"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "projects.json").write_text(json.dumps(projects), encoding="utf-8")


def _compact(record: object) -> str:
    """A record as Gemini writes it: JSON without spaces."""
    return json.dumps(record, separators=(",", ":"))


def _gemini_chat(
    home: Path, name: str, header: object, project: str = "project", *, reply: bool = True
) -> Path:
    chats = home / ".gemini" / "tmp" / project / "chats"
    chats.mkdir(parents=True, exist_ok=True)
    lines = [_compact(header) if header is not None else ""]
    lines.append(
        _compact({"id": "m1", "timestamp": "t", "type": "user", "content": [{"text": "hi"}]})
    )
    if reply:
        lines.append(_compact({"id": "m2", "timestamp": "t", "type": "gemini", "content": "pong"}))
    lines.append(_compact({"$set": {"lastUpdated": "t"}}))
    path = chats / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _gemini_header(session: object, start: object, kind: str | None = "main") -> dict[str, object]:
    header = {"sessionId": session, "projectHash": "e967", "startTime": start}
    return header | ({"kind": kind} if kind is not None else {})


def test_gemini_names_the_one_chat_started_in_the_directory_since_the_agent(
    tmp_path: Path,
) -> None:
    assert gemini_session(AGENT, tmp_path) is None  # no projects file
    _gemini_projects(tmp_path, {"projects": {CWD: "project"}})
    assert gemini_session(AGENT, tmp_path) is None  # no chats yet
    _gemini_chat(tmp_path, "session-2026-01-01T00-00-old.jsonl", _gemini_header(UUID_B, _iso(1)))
    _gemini_chat(tmp_path, "session-a.jsonl", None)  # an empty first line
    _gemini_chat(tmp_path, "session-b.jsonl", _gemini_header(UUID_B, _iso(STARTED), "subagent"))
    _gemini_chat(tmp_path, "session-c.jsonl", _gemini_header(UUID_B, "not a time"))
    _gemini_chat(tmp_path, "session-d.jsonl", _gemini_header(7, _iso(STARTED + 5)))
    _gemini_chat(tmp_path, "notes.jsonl", _gemini_header(UUID_B, _iso(STARTED + 5)))
    assert gemini_session(AGENT, tmp_path) is None
    _gemini_chat(tmp_path, "session-e.jsonl", _gemini_header(UUID_A, _iso(STARTED - 0.5), None))
    assert gemini_session(AGENT, tmp_path) == UUID_A  # within the clock slack, kind defaulted
    _gemini_chat(tmp_path, "session-f.jsonl", _gemini_header(UUID_B, _iso(STARTED + 60)))
    assert gemini_session(AGENT, tmp_path) is None  # two fit: neither is trusted


@pytest.mark.parametrize(
    "projects",
    [
        ["not", "a", "mapping"],
        {"projects": ["not", "a", "mapping"]},
        {"projects": {"/elsewhere": "project"}},
        {"projects": {CWD: ""}},
        {"projects": {CWD: "../escape"}},
        {"projects": {CWD: ".."}},
        {"projects": {CWD: 7}},
    ],
)
def test_gemini_reads_no_chat_without_a_plain_project_name(
    tmp_path: Path, projects: object
) -> None:
    _gemini_projects(tmp_path, projects)
    _gemini_chat(tmp_path, "session-a.jsonl", _gemini_header(UUID_A, _iso(STARTED + 5)), "project")
    assert gemini_session(AGENT, tmp_path) is None


def test_a_gemini_chat_counts_once_the_model_has_replied(tmp_path: Path) -> None:
    _gemini_projects(tmp_path, {"projects": {CWD: "project"}})
    header = _gemini_header(UUID_A, _iso(STARTED + 5))
    _gemini_chat(tmp_path, "session-a.jsonl", header, reply=False)  # written at the start
    assert gemini_session(AGENT, tmp_path) is None  # Gemini would not resume it
    _gemini_chat(tmp_path, "session-a.jsonl", header)
    assert gemini_session(AGENT, tmp_path) == UUID_A


def test_a_reply_is_found_across_chunks_and_only_within_the_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not vendors._has_reply(tmp_path / "missing.jsonl")
    path = _gemini_chat(tmp_path, "session-a.jsonl", _gemini_header(UUID_A, "t"))
    assert vendors._has_reply(path)
    monkeypatch.setattr(vendors, "CHUNK_BYTES", 7)  # the record split between reads
    assert vendors._has_reply(path)
    monkeypatch.setattr(vendors, "MAX_STORE_BYTES", path.read_bytes().index(b'"type":"gemini"'))
    assert not vendors._has_reply(path)  # beyond the bound: never read
    quoted = _gemini_chat(tmp_path, "session-b.jsonl", _gemini_header(UUID_A, "t"), reply=False)
    text = {"id": "m3", "type": "user", "content": [{"text": '{"type":"gemini"}'}]}
    quoted.write_text(quoted.read_text(encoding="utf-8") + _compact(text) + "\n", encoding="utf-8")
    monkeypatch.setattr(vendors, "MAX_STORE_BYTES", 1 << 20)
    assert not vendors._has_reply(quoted)  # the words inside a message are escaped


def test_gemini_needs_the_directory_and_the_start(tmp_path: Path) -> None:
    _gemini_projects(tmp_path, {"projects": {CWD: "project"}})
    _gemini_chat(tmp_path, "session-a.jsonl", _gemini_header(UUID_A, _iso(STARTED + 5)))
    assert gemini_session(Agent({900: 90}, STARTED, None), tmp_path) is None
    assert gemini_session(Agent({900: 90}, None, CWD), tmp_path) is None
    assert gemini_session(AGENT, tmp_path) == UUID_A


# --- Kimi ----------------------------------------------------------------------------------


def _kimi(home: Path, entries: list[object], *, raw: str = "") -> None:
    folder = home / ".kimi-code"
    folder.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(entry) for entry in entries]
    (folder / "session_index.jsonl").write_text("\n".join(lines) + "\n" + raw, encoding="utf-8")


def _kimi_dir(home: Path, session: str, mtime: float) -> str:
    folder = home / ".kimi-code" / "sessions" / "wd_project_0123456789ab" / session
    folder.mkdir(parents=True, exist_ok=True)
    os.utime(folder, (mtime, mtime))
    return str(folder)


def test_kimi_names_the_one_session_of_the_directory_active_since_the_agent(
    tmp_path: Path,
) -> None:
    assert kimi_session(AGENT, tmp_path) is None  # no index
    old = _kimi_dir(tmp_path, KIMI_B, STARTED - 3600)
    fresh = _kimi_dir(tmp_path, KIMI_A, STARTED + 5)
    _kimi(
        tmp_path,
        [
            {"sessionId": KIMI_B, "sessionDir": old, "workDir": CWD},  # before the agent
            {"sessionId": KIMI_B, "sessionDir": fresh, "workDir": "/elsewhere"},
            {"sessionId": 7, "sessionDir": fresh, "workDir": CWD},
            {"sessionId": KIMI_B, "sessionDir": None, "workDir": CWD},
            {"sessionId": KIMI_B, "sessionDir": str(tmp_path / "gone"), "workDir": CWD},
            {"sessionId": KIMI_A, "sessionDir": fresh, "workDir": CWD},
        ],
        raw="not json\n",
    )
    assert kimi_session(AGENT, tmp_path) == KIMI_A
    assert kimi_session(Agent({900: 90}, STARTED, None), tmp_path) is None
    assert kimi_session(Agent({900: 90}, None, CWD), tmp_path) is None
    second = _kimi_dir(tmp_path, KIMI_B, STARTED + 9)
    _kimi(
        tmp_path,
        [
            {"sessionId": KIMI_A, "sessionDir": fresh, "workDir": CWD},
            {"sessionId": KIMI_B, "sessionDir": second, "workDir": CWD},
        ],
    )
    assert kimi_session(AGENT, tmp_path) is None  # two fit: neither is trusted


# --- OpenCode ------------------------------------------------------------------------------


def _opencode(home: Path, rows: list[tuple[object, str, int, str | None]]) -> Path:
    folder = home / ".local" / "share" / "opencode"
    folder.mkdir(parents=True, exist_ok=True)
    database = folder / "opencode.db"
    con = sqlite3.connect(database)
    con.execute(
        "create table if not exists session"
        " (id text primary key, directory text not null, time_created integer not null,"
        " parent_id text)"
    )
    con.execute("delete from session")
    con.executemany("insert into session values (?, ?, ?, ?)", rows)
    con.commit()
    con.close()
    return database


def test_opencode_names_the_one_top_level_session_of_the_directory_since_the_agent(
    tmp_path: Path,
) -> None:
    assert opencode_session(AGENT, tmp_path) is None  # no database
    since = int(STARTED * 1000)
    database = _opencode(
        tmp_path,
        [
            (OPEN_B, CWD, since - 3_600_000, None),  # before the agent
            (OPEN_B + "x", "/elsewhere", since + 5000, None),
            (OPEN_B + "y", CWD, since + 6000, OPEN_A),  # a sub-session
            (OPEN_A, CWD, since - 500, None),  # within the clock slack
        ],
    )
    before = database.read_bytes()
    assert opencode_session(AGENT, tmp_path) == OPEN_A
    assert database.read_bytes() == before  # read, never written
    assert opencode_session(Agent({900: 90}, STARTED, None), tmp_path) is None
    assert opencode_session(Agent({900: 90}, None, CWD), tmp_path) is None
    _opencode(tmp_path, [(OPEN_A, CWD, since + 1, None), (OPEN_B, CWD, since + 2, None)])
    assert opencode_session(AGENT, tmp_path) is None  # two fit: neither is trusted
    _opencode(tmp_path, [(12345, CWD, since + 1, None)])
    assert opencode_session(AGENT, tmp_path) is None  # an id that is not text


def test_an_unreadable_opencode_database_gives_nothing(tmp_path: Path) -> None:
    folder = tmp_path / ".local" / "share" / "opencode"
    folder.mkdir(parents=True)
    (folder / "opencode.db").write_bytes(b"not a database" * 100)
    assert opencode_session(AGENT, tmp_path) is None
    (folder / "opencode.db").unlink()
    sqlite3.connect(folder / "opencode.db").close()  # a database without the table
    assert opencode_session(AGENT, tmp_path) is None


# --- choosing the store --------------------------------------------------------------------


def test_a_store_is_read_only_for_its_vendor_and_its_exactness(tmp_path: Path) -> None:
    _grok(tmp_path, [_grok_entry(UUID_A, 900, 90)])
    assert store_session("grok", AGENT, tmp_path, exact=True) == (UUID_A, "grok_active_sessions")
    assert store_session("grok", AGENT, tmp_path, exact=False) == (None, None)
    assert store_session("grok", AGENT, None, exact=True) == (None, None)
    assert store_session("claude", AGENT, tmp_path, exact=True) == (None, None)
    assert store_session(None, AGENT, tmp_path, exact=False) == (None, None)
    _kimi(tmp_path, [])
    assert store_session("kimi", AGENT, tmp_path, exact=True) == (None, None)
    assert store_session("kimi", AGENT, tmp_path, exact=False) == (None, None)
    fresh = _kimi_dir(tmp_path, KIMI_A, STARTED + 5)
    _kimi(tmp_path, [{"sessionId": KIMI_A, "sessionDir": fresh, "workDir": CWD}])
    assert store_session("kimi", AGENT, tmp_path, exact=False) == (KIMI_A, "kimi_session_index")


# --- what a vendor would resume ------------------------------------------------------------


def test_claude_resumes_only_a_session_with_a_transcript(tmp_path: Path) -> None:
    assert not resumable("claude", UUID_A, tmp_path)
    folder = tmp_path / ".claude" / "projects" / "-home-user-work"
    folder.mkdir(parents=True)
    (folder / f"{UUID_A}.jsonl").write_text("{}\n", encoding="utf-8")
    assert resumable("claude", UUID_A, tmp_path)
    assert not resumable("claude", UUID_B, tmp_path)
    assert not resumable("claude", UUID_A, None)  # no home: no transcript to find
    assert not resumable("claude", "*", tmp_path)  # never a pattern
    for vendor in ("codex", "grok", "gemini", "agy", "kimi", "opencode", None):
        assert resumable(vendor, UUID_B, None)  # their ids are taken as read
