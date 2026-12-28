# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the command that fetches an intent, against a live hub
"""``synapse operation intent``, run as an approver runs it before the decision."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import operation_attempt_scenario as scene
import settlement_scenario as settle
from hang_guard import HANG_GUARD_SECONDS, HUB_ANSWER_SECONDS
from slow_link_helpers import slow_link
from synapse_channel import cli_operation_intent as command
from synapse_channel.cli import build_parser
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore

READER = "Q/desk"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[EventStore]:
    """Yield the journal of the hub and close it afterwards."""
    journal = EventStore(tmp_path / "hub.db")
    yield journal
    journal.close()


async def fetch(uri: str, out: Path, *words: str, name: str = READER) -> int:
    """Run the command for the declared operation and return its exit code."""
    limits = ["--ready-timeout", str(HANG_GUARD_SECONDS), "--timeout", str(HANG_GUARD_SECONDS)]
    seat = ["--name", name, "--uri", uri, "--token", settle.credential(name)]
    named = ["--task", scene.TASK, "--operation-id", scene.OPERATION, "--out", str(out)]
    args = build_parser().parse_args(["operation", "intent", *seat, *limits, *named, *words])
    code = await asyncio.to_thread(args.func, args)
    assert isinstance(code, int)
    return code


async def test_the_file_holds_the_bytes_that_the_approval_names(
    store: EventStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The digest of the file is the declared one, and a second run replaces nothing."""
    out = tmp_path / "intent.json"
    async with settle.bench(store) as run:
        await run.open()
        assert await fetch(run.uri, out) == command.EXIT_WRITTEN
        assert capsys.readouterr().out == f"intent sha256:{run.digest} written to {out}\n"
        content = out.read_bytes()
        assert hashlib.sha256(content).hexdigest() == run.digest
        assert await fetch(run.uri, out) == command.EXIT_UNWRITABLE
        assert capsys.readouterr().out == f"no intent written: {out}: File exists\n"
        assert out.read_bytes() == content
        second = tmp_path / "again.json"
        assert await fetch(run.uri, second, "--json") == command.EXIT_WRITTEN
        printed = json.loads(capsys.readouterr().out)
        assert (printed["intent_sha256"], printed["file"]) == (run.digest, str(second))
        assert printed["unshown_characters"] == []
        assert printed["approval"]["state"] == "approved"


async def test_a_reader_without_a_grant_and_a_silent_hub_get_their_own_exit_codes(
    store: EventStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No file appears in any of the cases."""
    out = tmp_path / "intent.json"
    async with settle.bench(store) as run:
        await run.open()
        assert await fetch(run.uri, out, name="X/desk") == command.EXIT_REFUSED
        assert capsys.readouterr().out == (
            f"no intent written: X/desk holds no grant that reads the operations of {scene.TASK}\n"
        )
        port = int(run.uri.rsplit(":", 1)[1])
        async with slow_link(port, b"operation_state_result") as (link, relay):
            link.open.clear()
            wait = ["--timeout", str(HUB_ANSWER_SECONDS)]
            assert await fetch(f"ws://127.0.0.1:{relay}", out, *wait) == command.EXIT_NO_VERDICT
        assert capsys.readouterr().out == "no intent written: the hub returned no answer\n"
    # The hub has stopped now, so nothing listens on its port.
    assert await fetch(run.uri, out, "--ready-timeout", "0.1") == command.EXIT_NO_VERDICT
    assert capsys.readouterr().out.startswith("no intent written: ")
    assert not out.exists()


TEXT = '{"tool":"render-report"}'
DIGEST = hashlib.sha256(TEXT.encode("utf-8")).hexdigest()
ANSWER = {
    "type": "operation_state_result",
    "status": "accepted",
    "intent_json": TEXT,
    "intent_refusal": "",
    "intent_sha256": DIGEST,
}
"""The members of an accepted answer that the command reads."""

ANSWERS: dict[str, tuple[dict[str, Any], int, str]] = {
    "the-hub-does-not-know-the-request": (
        {"type": "error", "payload": "Unknown message type 'operation_state'."},
        command.EXIT_UNSUPPORTED,
        "this hub does not know operation_state",
    ),
    "the-hub-refuses-the-caller-for-now": (
        {"type": "error", "error_code": "rate_limited", "payload": "slow down"},
        command.EXIT_REFUSED,
        "slow down",
    ),
    "the-hub-answers-without-an-intent": (
        {name: ANSWER[name] for name in ("type", "status", "intent_sha256")},
        command.EXIT_UNSUPPORTED,
        "this hub is too old to send an intent",
    ),
    "the-row-of-the-journal-was-changed": (
        {**ANSWER, "intent_json": "", "intent_refusal": "digest_mismatch"},
        command.EXIT_REFUSED,
        "the hub gives none (digest_mismatch)",
    ),
    "the-text-is-another-one": (
        {**ANSWER, "intent_json": TEXT + " "},
        command.EXIT_REFUSED,
        f"the text does not have the declared digest {DIGEST}",
    ),
}


@pytest.mark.parametrize("case", list(ANSWERS))
def test_an_answer_that_gives_no_intent_leaves_no_file(
    case: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command trusts no hub: it computes the digest of the text itself."""
    answer, code, why = ANSWERS[case]
    out = tmp_path / "intent.json"
    assert command.report_intent(answer, out) == code
    assert capsys.readouterr().out == f"no intent written: {why}\n"
    assert not out.exists()
    assert command.report_intent(ANSWER, out) == command.EXIT_WRITTEN
    assert out.read_text(encoding="utf-8") == TEXT


@pytest.mark.parametrize("json_output", [False, True])
def test_characters_that_a_terminal_does_not_show_are_named_beside_the_file(
    json_output: bool, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hub of an earlier release kept such an intent, so its approver has to be told.

    No hub of this release keeps one, so the test hands the command the answer that an
    earlier hub gives; the hub's own refusal is tested over the wire below.
    """
    text = '{"path":"out/\u202etxt.\u200bexe"}'
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    out = tmp_path / "intent.json"
    answer = {**ANSWER, "intent_json": text, "intent_sha256": digest}
    assert command.report_intent(answer, out, json_output=json_output) == command.EXIT_WRITTEN
    assert out.read_bytes() == text.encode("utf-8")
    printed = capsys.readouterr().out
    if json_output:
        assert json.loads(printed)["unshown_characters"] == ["U+200B", "U+202E"]
        return
    assert printed.splitlines() == [
        f"intent sha256:{digest} written to {out}",
        "it holds characters a terminal does not show: U+200B, U+202E",
    ]


@pytest.mark.parametrize("place", ["statement", "target"])
async def test_the_hub_declares_no_intent_that_an_approver_could_misread(
    place: str, store: EventStore
) -> None:
    """The character may stand in the statement or in the target; no row is written."""
    async with settle.bench(store) as run:
        worker = run.seats[scene.WORKER]
        epoch = await scene.claim(worker)
        path = "out/report\u202etxt.exe" if place == "target" else "out/report.txt"
        tool = {"name": "render\u202e" if place == "statement" else "render", "version": "1"}
        answer = await scene.record(
            worker,
            record="declare",
            task_id=scene.TASK,
            operation_id=scene.OPERATION,
            epoch=epoch,
            effect="file",
            effect_target={"path": path, "sha256": scene.TARGET_SHA},
            intent=scene.statement(tool=tool),
        )
    assert (answer["status"], answer["reason"]) == ("refused", "intent_invalid")
    assert answer["payload"].endswith("U+202E")
    assert not store.read_since(0, kinds=(EventKind.OPERATION_DECLARED,))
