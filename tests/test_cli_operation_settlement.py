# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the settlement commands against a live hub, their output and exit codes
"""``admit``, ``retain``, ``withdraw`` and ``settlement``, each run as a person runs it.

Every command is parsed from its words and connects to a listening hub. A lost answer
is lost on a real connection: a relay holds it back.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import operation_attempt_scenario as scene
import settlement_scenario as settle
from hang_guard import HANG_GUARD_SECONDS, HUB_ANSWER_SECONDS
from slow_link_helpers import slow_link
from synapse_channel import cli_operation_settlement as command
from synapse_channel.cli import build_parser
from synapse_channel.core.persistence import EventStore

ADMITTER, CUSTODIAN, READER = "ADM/desk", "CUST/desk", "Q/desk"
"""Seats of the projects that hold the grants; the scenario keeps its own ones connected."""


@pytest.fixture
def store(tmp_path: Path) -> Iterator[EventStore]:
    """Yield the journal of the hub and close it afterwards."""
    journal = EventStore(tmp_path / "hub.db")
    yield journal
    journal.close()


async def run_command(
    uri: str, action: str, name: str, *words: str, timeout: float = HANG_GUARD_SECONDS
) -> int:
    """Run ``synapse operation <action>`` with ``words`` and return its exit code."""
    connection = ["--name", name, "--uri", uri, "--token", settle.credential(name)]
    limits = ["--ready-timeout", str(HANG_GUARD_SECONDS), "--timeout", str(timeout)]
    args = build_parser().parse_args(["operation", action, *connection, *limits, *words])
    code = await asyncio.to_thread(args.func, args)
    assert isinstance(code, int)
    return code


def about(run: settle.Bench, *, task: bool = True) -> list[str]:
    """Return the words that name the attempt."""
    named = ["--operation-id", scene.OPERATION, "--attempt-id", run.attempt]
    return ["--task", scene.TASK, *named] if task else named


def judged(run: settle.Bench, seen: int, verdict: str = "admitted", *more: str) -> list[str]:
    """Return the words that give a verdict after the observation at ``seen``."""
    digests = ["--evidence-bundle-sha256", settle.BUNDLE, "--statement-sha256", settle.STATEMENT]
    return [*about(run), "--verdict", verdict, "--observation-seq", str(seen), *digests, *more]


def kept(run: settle.Bench, admission: str) -> list[str]:
    """Return the words that keep the result of ``admission``."""
    result = ["--candidate-id", settle.CANDIDATE, "--custody-id", settle.CUSTODY_ID]
    digests = ["--manifest-sha256", settle.MANIFEST, "--request-sha256", settle.REQUEST]
    return [*about(run), "--admission-sha256", admission, *result, *digests]


async def test_the_commands_settle_an_attempt_and_take_the_custody_back(
    store: EventStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Admit, retain, read, withdraw and read again, as text and as JSON."""
    async with settle.ended(store) as (run, seen):
        assert await run_command(run.uri, "admit", ADMITTER, *judged(run, seen)) == 0
        printed = capsys.readouterr().out.splitlines()
        ((seq, _kind, row),) = run.rows()
        digest = row["admission_sha256"]
        assert printed[:3] == [
            f"operation admission recorded for attempt {run.attempt} of {scene.OPERATION}: "
            "the attempt is admitted",
            f"journal seq: {seq}",
            f"admission digest: {digest}",
        ]
        assert re.fullmatch(r"request key: [0-9a-f]{32}", printed[3])
        assert row["sender"] == ADMITTER

        read = ["--json", *about(run, task=False)]
        assert await run_command(run.uri, "settlement", READER, *read) == 1
        before = json.loads(capsys.readouterr().out)
        assert (before["answer"], before["eligible"]) == ("status", False)

        words = [*kept(run, digest), "--idem-key", "keep-1", "--json"]
        assert await run_command(run.uri, "retain", CUSTODIAN, *words) == 0
        answer = json.loads(capsys.readouterr().out)
        assert (answer["answer"], answer["seq"], answer["replayed"], answer["request_key"]) == (
            "recorded",
            run.rows()[-1][0],
            False,
            "keep-1",
        )
        assert await run_command(run.uri, "settlement", READER, *about(run, task=False)) == 0
        assert capsys.readouterr().out.splitlines() == [
            f"operation settlement status for attempt {run.attempt} of {scene.OPERATION}: "
            "the attempt is eligible for settlement: eligible",
            "attempt state: closed",
            f"latest observation: positive at journal seq {seen}",
            f"admission rows: 1, latest {digest}",
            "custody: retained",
        ]
        gone = [*about(run), "--admission-sha256", digest, "--reason", "the disk is replaced"]
        assert await run_command(run.uri, "withdraw", CUSTODIAN, *gone) == 0
        assert "custody withdrawal recorded" in capsys.readouterr().out
        assert await run_command(run.uri, "settlement", READER, *about(run, task=False)) == 1
        assert capsys.readouterr().out.splitlines()[-1] == "custody: withdrawn"
    assert [row[2]["sender"] for row in run.rows()] == [ADMITTER, CUSTODIAN, CUSTODIAN]


async def test_a_refusal_prints_its_reason_and_the_key(
    store: EventStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A verdict on an old observation, a wrong caller and a reused key end with 1."""
    async with settle.ended(store) as (run, seen):
        key = ["--idem-key", "one"]
        old = judged(run, seen - 1, "admitted", *key)
        assert await run_command(run.uri, "admit", ADMITTER, *old) == 1
        first, last = capsys.readouterr().out.splitlines()
        assert first.startswith(f"operation admission stale_state for attempt {run.attempt}")
        assert last == "request key: one"
        assert await run_command(run.uri, "admit", READER, *judged(run, seen)) == 1
        assert " not_authorised for " in capsys.readouterr().out
        refused = judged(run, seen, "refused", "--reason", "evidence_incomplete", *key)
        assert await run_command(run.uri, "admit", ADMITTER, *refused) == 0
        capsys.readouterr()
        # The key belongs to the refused verdict now; the hub answers with an error frame.
        other = judged(run, seen, "admitted", "--admission-index", "1", "--json", *key)
        assert await run_command(run.uri, "admit", ADMITTER, *other) == 1
        conflict = json.loads(capsys.readouterr().out)
        assert "conflict" in conflict["answer"]
        assert "seq" not in conflict
        unknown: dict[str, Any] = {"operation_id": scene.OPERATION, "attempt_id": run.attempt}
        code = await command.request_settlement(
            uri=run.uri,
            actor=READER,
            message_type="operation_unheard_of",
            fields=unknown,
            token=settle.credential(READER),
            ready_timeout=HANG_GUARD_SECONDS,
            result_timeout=HANG_GUARD_SECONDS,
            json_output=False,
        )
        assert code == command.EXIT_UNSUPPORTED
        assert "operation unheard of unsupported_by_hub" in capsys.readouterr().out
    assert [row[2]["reason"] for row in run.rows()] == ["evidence_incomplete"]


async def test_a_lost_answer_is_asked_for_again_with_its_key(
    store: EventStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The row is written although the answer never came; the same key brings the answer."""
    async with settle.ended(store) as (run, seen):
        port = int(run.uri.rsplit(":", 1)[1])
        words = judged(run, seen, "admitted", "--idem-key", "lost")
        async with slow_link(port, b"operation_settlement_result") as (link, relay):
            link.open.clear()
            slow = f"ws://127.0.0.1:{relay}"
            code = await run_command(slow, "admit", ADMITTER, *words, timeout=HUB_ANSWER_SECONDS)
            assert code == command.EXIT_NO_VERDICT
            assert capsys.readouterr().out.splitlines() == [
                "operation admission unconfirmed: "
                "the hub returned no answer and may have recorded it",
                "request key: lost",
            ]
            read = about(run, task=False)
            code = await run_command(slow, "settlement", READER, *read, timeout=HUB_ANSWER_SECONDS)
            assert code == command.EXIT_NO_VERDICT
            assert capsys.readouterr().out.splitlines() == [
                "operation settlement unconfirmed: the hub returned no answer"
            ]
        assert await run_command(run.uri, "admit", ADMITTER, *words) == 0
        assert " (repeated request): the attempt is admitted" in capsys.readouterr().out
        assert len(run.rows()) == 1
    # The hub has stopped now, so nothing listens on its port.
    stopped = ["--ready-timeout", "0.1", *words]
    assert await run_command(run.uri, "admit", ADMITTER, *stopped) == command.EXIT_NO_VERDICT
    assert capsys.readouterr().out.splitlines()[-1] == "request key: lost"
