# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a frame with half of a UTF-16 pair is answered
"""Half of a UTF-16 pair in a frame is refused or kept, and never ends the connection."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from hub_e2e_helpers import read_until_type, running_hub, send_json
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.causality_otel import run_otel_projection
from synapse_channel.core.handlers import VERBS
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.token_set import TokenSetAuthenticator, connect_token_digest
from synapse_channel.core.utf8_text import text_bytes, utf8_size
from synapse_channel.token_set_admin import add_token

HALF = "k\ud800"
CLAIM = {"type": "claim", "task_id": "T", "paths": ["a"]}
CHAT = {"type": "chat", "target": "S/b", "payload": "hello"}
NOTE = {"type": "ledger_progress", "task_id": "T", "kind": "note"}
KEY = "idem_key must be text that UTF-8 can write."
TARGET = "The target of a chat must be text that UTF-8 can write."
CORE = Path(__file__).resolve().parents[1] / "src" / "synapse_channel" / "core"


async def _answer(store: EventStore, frame: dict[str, Any], kind: str) -> dict[str, Any]:
    """Send ``frame`` as a joined seat; return the answer of ``kind``, then ask once more."""
    async with running_hub(SynapseHub(journal=store)) as (_, uri), connect(uri) as seat:
        await send_json(seat, sender="S/a", type="heartbeat")
        await read_until_type(seat, "welcome")
        await send_json(seat, sender="S/a", **frame)
        answer = await read_until_type(seat, kind)
        await send_json(seat, sender="S/a", type="who_request")
        await read_until_type(seat, "who_snapshot")
    return dict(answer)


@pytest.mark.parametrize(
    ("frame", "reason"),
    [
        ({**CLAIM, "idem_key": HALF}, KEY),
        ({"type": "release", "task_id": "T", "idem_key": HALF}, KEY),
        ({**CHAT, "target": HALF}, TARGET),
    ],
    ids=["the-key-of-a-claim", "the-key-of-a-release", "the-target-of-a-chat"],
)
async def test_a_name_that_no_column_takes_is_refused(
    frame: dict[str, Any], reason: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The sender reads why, nothing is kept, and the same connection goes on."""
    caplog.set_level(logging.ERROR)
    with EventStore(tmp_path / "hub.db") as store:
        answer = await _answer(store, frame, "error")
        kept = [row.kind for row in store.read_all()]
    assert answer["payload"] == reason
    assert (answer.get("error_code") == "invalid_idempotency_request") is (reason == KEY)
    assert not {EventKind.CLAIM, EventKind.RELEASE, EventKind.CHAT} & set(kept)
    assert caplog.records == []


async def test_a_chat_loses_an_identity_that_cannot_be_compared(tmp_path: Path) -> None:
    """The chat itself is accepted, as with any other identity of the wrong form."""
    with EventStore(tmp_path / "hub.db") as store:
        await _answer(store, {**CHAT, "client_msg_id": HALF}, "chat")
        (row,) = [row for row in store.read_all() if row.kind == EventKind.CHAT]
    assert row.payload["payload"] == "hello"
    assert "client_msg_id" not in row.payload


async def test_the_text_of_a_note_keeps_the_character(tmp_path: Path) -> None:
    """The journal stores content escaped, so a note is posted and read back as it was."""
    with EventStore(tmp_path / "hub.db") as store:
        answer = await _answer(store, {**NOTE, "text": HALF}, "ledger_progress_posted")
        assert answer["note"]["text"] == HALF
    with EventStore(tmp_path / "hub.db") as later:
        (row,) = [row for row in later.read_all() if row.kind == EventKind.LEDGER_PROGRESS]
    assert row.payload["text"] == HALF


def test_the_size_of_a_text_is_none_only_for_half_a_pair() -> None:
    """A whole pair is one character of four bytes."""
    assert utf8_size("") == 0
    assert utf8_size("návod") == 6
    assert utf8_size(json.loads('"\\ud83d\\ude00"')) == 4
    assert utf8_size(HALF) is None


def test_the_bytes_of_a_text_are_its_own() -> None:
    """They are UTF-8 for every text that UTF-8 can write, and exist for all others too."""
    assert text_bytes("návod") == "návod".encode()
    different = ["k", "k\ud800", "k\udc00", "k\ud800\udc00", "k\U00010000", "k?", "k\ufffd"]
    assert len({text_bytes(text) for text in different}) == len(different)


@pytest.mark.parametrize("from_a_file", [False, True], ids=["one-secret", "a-token-set"])
async def test_a_first_frame_with_such_a_token_is_refused_like_any_other(
    from_a_file: bool, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Anyone who reaches the port can send it, so it must leave no traceback behind."""
    caplog.set_level(logging.ERROR)
    path = tmp_path / "tokens.json"
    add_token(path, token_id="ops", secret="secret")
    known = TokenSetAuthenticator(path) if from_a_file else TokenAuthenticator(["secret"])
    async with running_hub(SynapseHub(authenticator=known)) as (_, uri), connect(uri) as seat:
        await send_json(seat, sender="S/a", type="heartbeat", token=HALF)
        with pytest.raises(ConnectionClosed) as ended:
            while True:
                await seat.recv()
    assert ended.value.rcvd is not None
    assert (ended.value.rcvd.code, ended.value.rcvd.reason) == (4010, "auth denied")
    assert caplog.records == []


def test_a_secret_that_utf8_cannot_write_admits_its_owner() -> None:
    """The environment of a process may hold any bytes, and Python reads them so."""
    known = TokenAuthenticator({"\udcff": ["S/a"], "other": []})
    assert known.authenticate("\udcff", "S/a") == (True, "Authenticated.")
    assert known.binds_agent("\udcff", "S/a")
    assert known.authenticate("\udcfe", "S/a") == (False, "Invalid authentication token.")
    assert not known.binds_agent("\udcfe", "S/a")
    assert connect_token_digest("\udcff") != connect_token_digest("\udcfe")


async def test_a_leased_name_is_not_given_for_such_a_lease() -> None:
    """The stranger is told that the name is owned, as for any other wrong lease."""
    async with running_hub(SynapseHub()) as (_, uri), connect(uri) as owner:
        await send_json(owner, sender="S/a", type="heartbeat", lease=True)
        await read_until_type(owner, "lease_granted")
        async with connect(uri) as stranger:
            await send_json(stranger, sender="S/a", type="heartbeat", owner_lease=HALF)
            with pytest.raises(ConnectionClosed) as ended:
                while True:
                    await stranger.recv()
    assert ended.value.rcvd is not None
    assert (ended.value.rcvd.code, ended.value.rcvd.reason) == (4016, "name owned")


async def test_a_denied_claim_is_recorded_and_found_again(tmp_path: Path) -> None:
    """The row names the task by a digest, and the trace of that task shows the denial."""
    journal = tmp_path / "hub.db"
    claim = {**CLAIM, "task_id": HALF, "worktree": HALF}
    with EventStore(journal) as store:
        async with running_hub(SynapseHub(journal=store)) as (_, uri), connect(uri) as owner:
            await send_json(owner, sender="S/b", type="heartbeat")
            await send_json(owner, sender="S/b", **claim)
            await read_until_type(owner, "claim_granted")
            async with connect(uri) as seat:
                await send_json(seat, sender="S/a", type="heartbeat")
                await send_json(seat, sender="S/a", **claim)
                await read_until_type(seat, "claim_denied")
                await send_json(seat, sender="S/a", type="who_request")
                await read_until_type(seat, "who_snapshot")
        kinds = [row.kind for row in store.read_all()]
    assert kinds.count(EventKind.CLAIM_DENIAL) == 1
    spans = run_otel_projection(journal, correlate=True).spans
    (denial,) = [span for span in spans if span.name == f"claim denied {HALF}"]
    assert dict(denial.attributes)["synapse.policy.decision"] == "denied"


async def _send_each(seat: ClientConnection, request: str, fields: list[str]) -> None:
    """Send ``request`` once for each field, then a request that no hub knows."""
    common = {**CLAIM, **NOTE, "target": "S/b", "payload": "hello", "text": "x", "title": "t"}
    for field in fields:
        await send_json(seat, sender=f"S/{request}", **{**common, field: HALF, "type": request})
    await send_json(seat, sender=f"S/{request}", type="end-of-this-test")


async def test_no_field_of_any_request_ends_the_connection(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Each request that the hub knows is sent once for each field that the hub reads.

    Another seat holds the path of the claim, so that the refusals are walked as well.
    """
    caplog.set_level(logging.ERROR)
    read = r'\bdata(?:\.get\(|\[)"([a-z_]+)"'
    source = "".join(path.read_text(encoding="utf-8") for path in sorted(CORE.rglob("*.py")))
    fields = sorted(set(re.findall(read, source)) - {"type", "sender", "token"})
    assert {"task_id", "idem_key", "owner_lease", "payload"} < set(fields)
    with EventStore(tmp_path / "hub.db") as store:
        async with running_hub(SynapseHub(journal=store)) as (_, uri):
            async with connect(uri) as owner:
                await send_json(owner, sender="S/b", type="heartbeat")
                await send_json(owner, sender="S/b", **CLAIM)
                await read_until_type(owner, "claim_granted")
            for request in sorted(VERBS):
                async with connect(uri, max_size=None) as seat:
                    await send_json(seat, sender=f"S/{request}", type="heartbeat")
                    sending = asyncio.create_task(_send_each(seat, request, fields))
                    while "end-of-this-test" not in str(await seat.recv()):
                        pass
                    await sending
    assert caplog.records == []
