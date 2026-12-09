# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — where each agent vendor keeps the session a running agent uses
"""Each agent vendor's session id shape, and where a running agent's session id is read.

The session ledger restores a seat as the same conversation, so it needs the
vendor's own id for the session a process runs. The vendors keep it in
different places; this module reads the ones that a process does not hold open:

* **Grok** lists every live session in ``~/.grok/active_sessions.json`` with its
  process id and that process's start ticks, an exact match.
* **Gemini** maps a working directory to a project name in
  ``~/.gemini/projects.json`` and starts each chat file under
  ``~/.gemini/tmp/<project>/chats/`` with its ``sessionId`` and ``startTime``.
  It writes the file when the agent starts, but resumes only a chat with
  content, so a chat counts once the model has replied in it.
* **Kimi** indexes its sessions with their working directory in
  ``~/.kimi-code/session_index.jsonl``.
* **OpenCode** keeps them in its SQLite database, table ``session``, with the
  directory and the creation time.

Claude writes its per-process sessions file when the agent starts, but
resumes only a session with a transcript (``~/.claude/projects/<dir>/<id>.jsonl``):
it refuses any other id ("No conversation found"). A Claude id therefore
counts only once its transcript exists, wherever it was read.

Only Grok's file names the process. For the others, a session belongs to an
agent when it was started in the agent's working directory after the agent
started, and an id is returned only when exactly one session fits: two
agents of one vendor in one directory get no id rather than a wrong one, and a
restore then holds them back. Every store is read without writing; one that is
missing, unreadable or malformed gives no id. The shapes are the ids each
vendor's resume option takes, so a value of another shape is never passed on.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from synapse_channel.core.protocol import loads_document

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"

SESSION_ID_SHAPES: Mapping[str, re.Pattern[str]] = {
    "claude": re.compile(_UUID),
    "codex": re.compile(_UUID),
    "grok": re.compile(_UUID),
    "gemini": re.compile(_UUID),
    "agy": re.compile(_UUID),
    "kimi": re.compile(f"session_{_UUID}"),
    "opencode": re.compile(r"ses_[0-9A-Za-z]{8,64}"),
}
"""The session id each vendor's resume option takes, matched whole."""

SESSION_FLAGS: Mapping[str, frozenset[str]] = {
    "claude": frozenset({"--resume", "-r", "--session-id"}),
    "codex": frozenset({"resume"}),
    "grok": frozenset({"--resume", "-r", "--session-id", "-s"}),
    "gemini": frozenset({"--resume", "-r", "--session-id"}),
    "agy": frozenset({"--conversation"}),
    "kimi": frozenset({"--session", "-S"}),
    "opencode": frozenset({"--session", "-s"}),
}
"""The options after which each vendor's command names the session it runs."""

FORK_FLAGS = frozenset({"--fork", "--fork-session"})
"""Options that make a resumed session a new one: the named session is then not the one run."""

CLOCK_SLACK_SECONDS = 1.0
"""How much earlier than the agent a session may seem to start: clocks are read apart."""

MAX_STORE_BYTES = 8_000_000
"""The most of a vendor's list or index file that is read; a larger one gives no id."""

MAX_HEADER_BYTES = 65_536
"""The most of a chat file's first line that is read as its header."""

GEMINI_REPLY = b'"type":"gemini"'
"""A Gemini chat record of the model's reply; inside a JSON string its quotes are escaped."""

CHUNK_BYTES = 1 << 20
"""How much of a chat file is searched at a time for a reply."""


def is_session_id(vendor: str | None, value: object) -> bool:
    """Return whether ``value`` is an id of the shape ``vendor``'s resume option takes.

    Parameters
    ----------
    vendor : str or None
        The agent's vendor; an unknown vendor has no shape.
    value : object
        The candidate id.

    Returns
    -------
    bool
        ``True`` only for a string that matches the vendor's shape whole.

    Examples
    --------
    >>> is_session_id("kimi", "session_11111111-2222-3333-4444-555555555555")
    True
    >>> is_session_id("gemini", "latest")
    False
    """
    shape = SESSION_ID_SHAPES.get(vendor or "")
    return shape is not None and isinstance(value, str) and shape.fullmatch(value) is not None


def flag_session(vendor: str | None, argvs: Iterable[Sequence[str]]) -> str | None:
    """Return the session id an option of the vendor's own names in an argument vector.

    Parameters
    ----------
    vendor : str or None
        The agent's vendor; its options are the only ones read.
    argvs : iterable of sequences of str
        The argument vectors of the agent's processes, read in memory only.

    Returns
    -------
    str or None
        The first value of the vendor's shape after one of its options, written
        ``--option value`` or ``--option=value``; ``None`` when there is none,
        or when the vector forks the session it names.

    Examples
    --------
    >>> flag_session("opencode", [("opencode", "--session=ses_eb4a3c45bffetFRSAJVp55")])
    'ses_eb4a3c45bffetFRSAJVp55'
    >>> flag_session("gemini", [("gemini", "--resume", "latest")]) is None
    True
    """
    flags = SESSION_FLAGS.get(vendor or "", frozenset())
    for argv in argvs:
        if FORK_FLAGS.intersection(argv):
            continue
        pairs = [
            (token.partition("=")[0], token.partition("=")[2])
            for token in argv
            if token.startswith("--") and "=" in token
        ]
        pairs.extend(zip(argv, argv[1:], strict=False))
        for flag, value in pairs:
            if flag in flags and is_session_id(vendor, value):
                return value
    return None


def resumable(vendor: str | None, session: str, home: Path | None) -> bool:
    """Return whether the vendor would resume ``session``.

    Claude resumes only a session with a transcript under its projects
    directory; every other vendor's id is taken as read. Without a home no
    transcript can be found, so no Claude id is resumable.

    Parameters
    ----------
    vendor : str or None
        The agent's vendor.
    session : str
        The id read for the agent.
    home : pathlib.Path or None
        The user's home.

    Returns
    -------
    bool
        ``False`` only for a Claude id of the wrong shape or without a transcript.
    """
    if vendor != "claude":
        return True
    if home is None or not is_session_id("claude", session):
        return False
    return any((home / ".claude" / "projects").glob(f"*/{session}.jsonl"))


@dataclass(frozen=True)
class Agent:
    """The facts about a running agent that its vendor's store is matched against.

    ``processes`` maps the agent's process and its own child processes to their
    start ticks; ``started`` is the agent's start in seconds since the epoch.
    """

    processes: Mapping[int, int]
    started: float | None
    cwd: str | None


def _read_text(path: Path) -> str | None:
    """Return a bounded store file's text, or ``None`` when it cannot be read whole."""
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_STORE_BYTES + 1)
    except OSError:
        return None
    if len(data) > MAX_STORE_BYTES:
        return None
    return data.decode("utf-8", errors="replace")


def _json(text: str | None) -> object:
    """Return a document's value, or ``None`` when it is missing or malformed."""
    if text is None:
        return None
    try:
        value: object = loads_document(text)
    except ValueError:
        return None
    return value


def _first_line(path: Path) -> Mapping[str, object] | None:
    """Return a file's first line as a JSON object, or ``None``; nothing after it is read."""
    try:
        with path.open("rb") as handle:
            line = handle.readline(MAX_HEADER_BYTES)
    except OSError:
        return None
    value = _json(line.decode("utf-8", errors="replace"))
    return value if isinstance(value, Mapping) else None


def _has_reply(path: Path) -> bool:
    """Return whether a Gemini chat holds a reply of the model within ``MAX_STORE_BYTES``."""
    seen, carried = 0, b""
    try:
        with path.open("rb") as handle:
            while seen < MAX_STORE_BYTES:
                chunk = handle.read(min(CHUNK_BYTES, MAX_STORE_BYTES - seen))
                if not chunk:
                    return False
                window = carried + chunk
                if GEMINI_REPLY in window:
                    return True
                # Keep what could begin the record, however short the reads are.
                carried, seen = window[1 - len(GEMINI_REPLY) :], seen + len(chunk)
    except OSError:
        return False
    return False


def _lines(path: Path) -> Iterator[Mapping[str, object]]:
    """Yield each JSON object line of a bounded JSON-lines file; others are skipped."""
    for line in (_read_text(path) or "").splitlines():
        value = _json(line)
        if isinstance(value, Mapping):
            yield value


def _only(vendor: str, found: set[str]) -> str | None:
    """Return the one id of the right shape, or ``None`` for none or several."""
    valid = {value for value in found if is_session_id(vendor, value)}
    return valid.pop() if len(valid) == 1 else None


def _epoch(value: object) -> float | None:
    """Return an ISO 8601 timestamp's seconds since the epoch, or ``None``."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def grok_session(agent: Agent, home: Path) -> str | None:
    """Return the session Grok lists for exactly one of the agent's processes, or ``None``."""
    listed = _json(_read_text(home / ".grok" / "active_sessions.json"))
    entries = listed if isinstance(listed, list) else []
    found = {
        entry.get("session_id")
        for entry in entries
        if isinstance(entry, Mapping)
        and isinstance(entry.get("pid"), int)
        and agent.processes.get(entry["pid"], -1) == entry.get("pid_start")
    }
    return _only("grok", {value for value in found if isinstance(value, str)})


def gemini_session(agent: Agent, home: Path) -> str | None:
    """Return the one Gemini chat with a reply, started in the agent's directory after it."""
    if agent.cwd is None or agent.started is None:
        return None
    projects = _json(_read_text(home / ".gemini" / "projects.json"))
    names = projects.get("projects") if isinstance(projects, Mapping) else None
    project = names.get(agent.cwd) if isinstance(names, Mapping) else None
    if not isinstance(project, str) or not project or "/" in project or project in {".", ".."}:
        return None
    found: set[str] = set()
    for chat in sorted((home / ".gemini" / "tmp" / project / "chats").glob("session-*.jsonl")):
        header = _first_line(chat)
        if header is None or header.get("kind", "main") != "main":
            continue
        start = _epoch(header.get("startTime"))
        session = header.get("sessionId")
        if start is None or start < agent.started - CLOCK_SLACK_SECONDS:
            continue
        if isinstance(session, str) and _has_reply(chat):
            found.add(session)
    return _only("gemini", found)


def kimi_session(agent: Agent, home: Path) -> str | None:
    """Return the one Kimi session of the agent's directory active since it started."""
    if agent.cwd is None or agent.started is None:
        return None
    found: set[str] = set()
    for entry in _lines(home / ".kimi-code" / "session_index.jsonl"):
        session, folder = entry.get("sessionId"), entry.get("sessionDir")
        if entry.get("workDir") != agent.cwd or not isinstance(session, str):
            continue
        if not isinstance(folder, str):
            continue
        with contextlib.suppress(OSError):
            if Path(folder).stat().st_mtime >= agent.started - CLOCK_SLACK_SECONDS:
                found.add(session)
    return _only("kimi", found)


def opencode_session(agent: Agent, home: Path) -> str | None:
    """Return the one top-level OpenCode session of the agent's directory since it started."""
    if agent.cwd is None or agent.started is None:
        return None
    database = home / ".local" / "share" / "opencode" / "opencode.db"
    if not database.exists():
        return None
    since = int((agent.started - CLOCK_SLACK_SECONDS) * 1000)
    try:
        connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=1)
        try:
            rows = connection.execute(
                "select id from session where directory = ? and time_created >= ?"
                " and parent_id is null",
                (agent.cwd, since),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return None
    return _only("opencode", {row[0] for row in rows if isinstance(row[0], str)})


STORE_SOURCES: Mapping[str, tuple[str, Callable[[Agent, Path], str | None], bool]] = {
    "grok": ("grok_active_sessions", grok_session, True),
    "gemini": ("gemini_chat_file", gemini_session, False),
    "kimi": ("kimi_session_index", kimi_session, False),
    "opencode": ("opencode_session_db", opencode_session, False),
}
"""Each vendor whose session is read from its store: the source's name, its reader, and
whether the store names the process (exact) or only its directory and time (inferred)."""


def store_session(
    vendor: str | None, agent: Agent, home: Path | None, *, exact: bool
) -> tuple[str | None, str | None]:
    """Return the session id the vendor's store gives for the agent, and the source's name.

    Parameters
    ----------
    vendor : str or None
        The agent's vendor.
    agent : Agent
        The process, its start ticks, its start time and its working directory.
    home : pathlib.Path or None
        The user's home, where every vendor keeps its store; ``None`` reads nothing.
    exact : bool
        Read only a store that names the process (``True``), or only one that
        names its directory and time (``False``).

    Returns
    -------
    tuple of (str or None, str or None)
        The id and the name of the store it came from, or ``(None, None)``.
    """
    source = STORE_SOURCES.get(vendor or "")
    if source is None or home is None or source[2] is not exact:
        return None, None
    name, reader, _ = source
    session = reader(agent, home)
    return (session, name) if session is not None else (None, None)
