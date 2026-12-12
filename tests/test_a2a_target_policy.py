# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — hand-off target and startup refusal for the A2A bridge
"""The bridge forwards to its configured seat, and a bad seat never connects."""

from __future__ import annotations

from typing import Any

import pytest

from a2a_server_helpers import RecordingAgent
from invalid_arguments import invalid_arguments
from synapse_channel import cli, cli_a2a
from synapse_channel.a2a_server import A2ABridge
from synapse_channel.a2a_store import A2ATaskStore

_BRIDGE = "PROJ/bridge"
_SPECIALIST = "PROJ/specialist"


def _bridge(agent: RecordingAgent, *, target: str = _BRIDGE) -> A2ABridge:
    return A2ABridge(
        agent=agent,
        agent_card={"name": "SYNAPSE CHANNEL"},
        target=target,
        store=A2ATaskStore(),
    )


def _message(task_id: str, context_id: str, message_id: str, text: str) -> dict[str, Any]:
    return {
        "taskId": task_id,
        "contextId": context_id,
        "messageId": message_id,
        "role": "ROLE_USER",
        "parts": [{"text": text}],
    }


@pytest.mark.parametrize("raw", ["all", "PROJ/*", "seat@other"])
def test_metadata_target_is_forwarded_to_the_configured_seat(raw: str) -> None:
    agent = RecordingAgent()
    bridge = _bridge(agent)
    message = _message("task-a", "ctx-a", "m1", "work")
    message["metadata"] = {"target": raw}

    task = bridge.create_working_task(message)

    assert task["metadata"]["synapseTarget"] == _BRIDGE
    assert [target for target, _payload in agent.messages] == [_BRIDGE]


def test_a_default_bridge_ignores_caller_metadata() -> None:
    """An empty allow-list ignores a caller seat; a named exact seat is forwarded."""
    agent = RecordingAgent()
    bridge = _bridge(agent)
    message = _message("task-a", "ctx-a", "m1", "work")
    message["metadata"] = {"target": "PROJ/neurocore"}

    task = bridge.create_working_task(message)

    assert task["metadata"]["synapseTarget"] == _BRIDGE
    opened = _bridge(RecordingAgent())
    opened.target_allow = ("PROJ/neurocore",)
    held = _message("task-b", "ctx-b", "m2", "again")
    held["metadata"] = {"target": "PROJ/neurocore"}
    honoured = opened.create_working_task(held)
    assert honoured["metadata"]["synapseTarget"] == "PROJ/neurocore"


def test_an_allow_listed_seat_is_the_forward_target() -> None:
    agent = RecordingAgent()
    bridge = _bridge(agent)
    bridge.target_allow = (_SPECIALIST,)
    message = _message("task-a", "ctx-a", "m1", "work")
    message["metadata"] = {"target": _SPECIALIST}

    task = bridge.create_working_task(message)

    assert task["metadata"]["synapseTarget"] == _SPECIALIST
    assert [target for target, _payload in agent.messages] == [_SPECIALIST]


def test_a_second_message_does_not_change_the_stored_target() -> None:
    agent = RecordingAgent()
    bridge = _bridge(agent)
    first = bridge.create_working_task(_message("task-a", "ctx-a", "m1", "first"))
    assert first["metadata"]["synapseTarget"] == _BRIDGE

    follow = _message(first["id"], first["contextId"], "m2", "second")
    follow["metadata"] = {"target": "PROJ/other", "synapseTarget": "PROJ/other"}
    result = bridge.send_message({"message": follow}, protocol_version="1.0")

    assert result["task"]["metadata"]["synapseTarget"] == _BRIDGE
    assert [target for target, _payload in agent.messages] == [_BRIDGE, _BRIDGE]


def test_a_reply_from_another_sender_does_not_complete_the_task() -> None:
    agent = RecordingAgent()
    bridge = _bridge(agent)
    message = _message("task-a", "ctx-a", "m1", "work")
    message["metadata"] = {"target": "all"}
    task = bridge.create_working_task(message)

    bridge.handle_synapse_frame(
        {
            "type": "chat",
            "sender": "INTRUDER",
            "payload": "done",
            "metadata": {"a2aTaskId": task["id"], "a2aContextId": task["contextId"]},
        }
    )

    updated = bridge.store.get(task["id"])
    assert updated is not None
    assert updated["status"]["state"] == "TASK_STATE_WORKING"
    assert updated.get("artifacts") in (None, [])


def test_a_stored_broadcast_target_matches_no_sender() -> None:
    bridge = _bridge(RecordingAgent())
    for stored in ("", "all"):
        task = {"metadata": {"synapseTarget": stored}}
        assert bridge._correlator.sender_matches(task, "INTRUDER") is False
        assert bridge._correlator.sender_matches(task, "all") is False
    exact = {"metadata": {"synapseTarget": _BRIDGE}}
    assert bridge._correlator.sender_matches(exact, _BRIDGE) is True
    assert bridge._correlator.sender_matches(exact, "INTRUDER") is False


def _serve_args(*extra: str) -> Any:
    return cli.build_parser().parse_args(
        ["a2a-serve", "--endpoint-url", "http://127.0.0.1:8877/a2a/v1", *extra]
    )


@pytest.mark.parametrize(
    "extra",
    [
        (),
        ("--target", "all"),
        ("--target", "PROJ/*"),
        ("--target", "seat@other"),
        ("--target", ""),
        ("--target", "WORKER"),
        ("--target", "PROJ/seat/extra"),
        ("--target", "PROJ/"),
        ("--target", "/seat"),
        ("--target", "PROJ/seat name"),
        ("--target", "PR?J/seat"),
        ("--target", _BRIDGE, "--target-allow", "PROJ/*"),
        ("--target", _BRIDGE, "--target-allow", "all"),
        ("--target", _BRIDGE, "--target-allow", "name@hub"),
        ("--target", _BRIDGE, "--target-allow", ""),
    ],
)
def test_startup_refuses_a_target_that_is_not_one_seat(
    extra: tuple[str, ...],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fetched = {"yes": False}

    async def fetch(**_: Any) -> None:
        fetched["yes"] = True
        return None

    code = cli_a2a._cmd_a2a_serve(_serve_args(*extra), manifest_fetcher=fetch)

    assert code == 2
    assert fetched["yes"] is False
    err = capsys.readouterr().err
    assert "Refusing to start" in err
    if "--target-allow" in extra:
        entry = extra[extra.index("--target-allow") + 1]
        if entry:
            assert entry in err


def test_startup_reaches_the_hub_for_one_exact_seat(capsys: pytest.CaptureFixture[str]) -> None:
    fetched = {"yes": False}

    async def fetch(**_: Any) -> None:
        fetched["yes"] = True
        return None

    code = cli_a2a._cmd_a2a_serve(
        _serve_args("--target", _BRIDGE, "--target-allow", _SPECIALIST),
        manifest_fetcher=fetch,
    )

    err = capsys.readouterr().err
    assert code == 1
    assert fetched["yes"] is True
    assert "Refusing to start" not in err
    assert "Could not reach hub" in err


@pytest.mark.parametrize(
    "allow",
    [
        "PROJ/a",
        b"PROJ/a",
        ("all",),
        ("PROJ/*",),
        ("seat@hub",),
        ("",),
    ],
)
def test_bridge_refuses_a_target_allow_that_is_not_exact_seats(
    allow: Any, pytestconfig: pytest.Config
) -> None:
    """A string, bytes, or a non-seat member never becomes the allow-list."""
    expected = ("target_allow",) if isinstance(allow, bytes) else ()
    with pytest.raises(ValueError, match="target_allow must list exact PROJECT/seat values"):
        with invalid_arguments(pytestconfig, "a2a_server", *expected):
            A2ABridge(
                agent=RecordingAgent(),
                agent_card={"name": "SYNAPSE CHANNEL"},
                target=_BRIDGE,
                target_allow=allow,
            )
