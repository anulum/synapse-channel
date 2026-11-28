# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — per-message authentication coverage tests
"""Per-message authentication covers every mutating verb; ``legacy`` keeps the first tranche."""

from __future__ import annotations

import json
import time
from contextlib import ExitStack
from pathlib import Path
from typing import NoReturn

import pytest
from websockets.asyncio.client import connect

from hub_e2e_helpers import read_until_type, running_hub, send_json
from synapse_channel.cli import build_parser
from synapse_channel.cli_hub_journal import configure_replay_contract
from synapse_channel.cli_hub_startup import HubStartup, HubStartupFactories
from synapse_channel.cli_processes_hub import _cmd_hub
from synapse_channel.core.handlers import VERBS
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.message_auth import (
    DEFAULT_SIGNED_MESSAGE_TYPES,
    FEDERATION_SIGNED_MESSAGE_TYPES,
    FULL_COVERAGE_MISSING_HINT,
    LEGACY_SIGNED_MESSAGE_TYPES,
    MESSAGE_AUTH_EXEMPT_TYPES,
    MessageAuthCoverage,
    MessageAuthKey,
    sign_frame,
    signed_message_types,
)
from synapse_channel.core.protocol import MessageType, build_envelope

_MUTATING = frozenset(str(name) for name, spec in VERBS.items() if spec.mutates)
_SIGNED_READS = frozenset({MessageType.ATTACHMENT_INFO, MessageType.ATTACHMENT_READ})
_FIRST_TRANCHE = frozenset(
    {
        "claim",
        "release",
        "task_update",
        "handoff",
        "checkpoint",
        "delivery_request",
        "delivery_boundary",
        "delivery_ack",
        "delivery_outcome",
        "delivery_cancel",
        "attachment_begin",
        "attachment_chunk",
        "attachment_commit",
        "attachment_abort",
        "attachment_info",
        "attachment_read",
        "attachment_ref",
        "attachment_gc",
        "offer_resource",
        "resource",
        "resource_offer",
    }
)
_KEY = MessageAuthKey(key_id="main", secret=b"shared-secret", senders=frozenset({"ALPHA"}))
_PLAIN_MISSING = "per-message authentication failed: missing"


def _hub(coverage: MessageAuthCoverage | str = MessageAuthCoverage.FULL) -> SynapseHub:
    """Build a hub that requires per-message authentication at the given coverage."""
    return SynapseHub(
        hub_id="syn-test",
        require_per_message_auth=True,
        per_message_auth_keys=[_KEY],
        per_message_auth_window_seconds=30.0,
        per_message_auth_replay_capacity=16,
        per_message_auth_coverage=coverage,
    )


def test_every_mutating_verb_is_signed_unless_exempted_on_purpose() -> None:
    """The signed set is the registry's mutating verbs minus the exemptions, plus the reads."""
    assert DEFAULT_SIGNED_MESSAGE_TYPES == (_MUTATING - MESSAGE_AUTH_EXEMPT_TYPES) | _SIGNED_READS


def test_the_exemptions_are_the_connect_frame_and_the_peer_hub_requests() -> None:
    """Exactly four mutating verbs stay outside per-message authentication."""
    assert MESSAGE_AUTH_EXEMPT_TYPES == {
        "heartbeat",
        "multihub_claim_request",
        "multihub_message_forward",
        "attachment_peer_request",
    }
    assert MESSAGE_AUTH_EXEMPT_TYPES <= _MUTATING
    assert not MESSAGE_AUTH_EXEMPT_TYPES & DEFAULT_SIGNED_MESSAGE_TYPES


def test_the_first_tranche_and_the_federation_set_stay_frozen() -> None:
    """Legacy coverage and the federation gate keep the first tranche, a strict subset."""
    assert LEGACY_SIGNED_MESSAGE_TYPES == _FIRST_TRANCHE
    assert FEDERATION_SIGNED_MESSAGE_TYPES == _FIRST_TRANCHE
    assert LEGACY_SIGNED_MESSAGE_TYPES < DEFAULT_SIGNED_MESSAGE_TYPES


def test_signed_message_types_follows_the_coverage() -> None:
    """Full and legacy coverage resolve to their sets; anything else is refused."""
    assert signed_message_types("full") is DEFAULT_SIGNED_MESSAGE_TYPES
    assert signed_message_types(MessageAuthCoverage.LEGACY) is LEGACY_SIGNED_MESSAGE_TYPES
    with pytest.raises(ValueError, match="all"):
        signed_message_types("all")


def test_an_unknown_coverage_refuses_hub_construction() -> None:
    """A hub never starts on a coverage it cannot resolve."""
    with pytest.raises(ValueError, match="all"):
        _hub("all")


async def test_an_unsigned_chat_from_an_older_client_gets_the_explicit_refusal() -> None:
    """Full coverage refuses what a first-tranche client leaves unsigned, and names the fix."""
    async with running_hub(_hub()) as (_, uri):
        async with connect(uri) as websocket:
            await read_until_type(websocket, "welcome")
            await send_json(websocket, sender="ALPHA", type="chat", payload="hello")
            denied = await read_until_type(websocket, "error")

    assert denied["verification_result"] == "missing"
    assert denied["payload"] == f"{_PLAIN_MISSING} ({FULL_COVERAGE_MISSING_HINT})"


async def test_an_unsigned_first_tranche_frame_keeps_its_plain_refusal() -> None:
    """A type every client already signs is refused exactly as before."""
    async with running_hub(_hub()) as (_, uri):
        async with connect(uri) as websocket:
            await read_until_type(websocket, "welcome")
            await send_json(websocket, sender="ALPHA", type="claim", task_id="T1")
            denied = await read_until_type(websocket, "error")

    assert denied["payload"] == _PLAIN_MISSING


async def test_a_signed_chat_is_delivered_under_full_coverage() -> None:
    """A current client signs chat, and the hub delivers it."""
    signed = sign_frame(
        build_envelope("ALPHA", "chat", payload="hello", now=1.0),
        key=_KEY,
        nonce="n1",
        sequence=1,
        timestamp=time.time(),
    )
    async with running_hub(_hub()) as (_, uri):
        async with connect(uri) as websocket:
            await read_until_type(websocket, "welcome")
            await websocket.send(json.dumps(signed))
            chat = await read_until_type(websocket, "chat")

    assert chat["payload"] == "hello"


async def test_legacy_coverage_admits_the_older_client_and_still_guards_the_first_tranche() -> None:
    """``legacy`` lets an unsigned chat through and still refuses an unsigned claim."""
    async with running_hub(_hub(MessageAuthCoverage.LEGACY)) as (_, uri):
        async with connect(uri) as websocket:
            await read_until_type(websocket, "welcome")
            await send_json(websocket, sender="ALPHA", type="chat", payload="hello")
            chat = await read_until_type(websocket, "chat")
            await send_json(websocket, sender="ALPHA", type="claim", task_id="T1")
            denied = await read_until_type(websocket, "error")

    assert chat["payload"] == "hello"
    assert denied["payload"] == _PLAIN_MISSING


def test_the_cli_defaults_to_full_coverage_and_accepts_legacy() -> None:
    """``--message-auth-coverage`` offers exactly the two coverages, full by default."""
    parser = build_parser()
    assert parser.parse_args(["hub"]).message_auth_coverage == "full"
    legacy = parser.parse_args(
        ["hub", "--require-message-auth", "--message-auth-coverage", "legacy"]
    )
    assert legacy.message_auth_coverage == "legacy"
    with pytest.raises(SystemExit):
        parser.parse_args(["hub", "--message-auth-coverage", "all"])


def test_legacy_coverage_without_message_auth_refuses_startup(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A coverage choice cannot arm anything without ``--require-message-auth``."""
    database = tmp_path / "events.db"
    args = build_parser().parse_args(
        ["hub", "--db", str(database), "--message-auth-coverage", "legacy"]
    )
    assert _cmd_hub(args) == 2
    assert "--message-auth-coverage requires --require-message-auth" in capsys.readouterr().err
    assert not database.exists()


def _not_reached(*_args: object, **_kwargs: object) -> NoReturn:
    """Stand in for a startup factory the replay-contract stage never calls."""
    raise AssertionError("the replay-contract stage called a factory")


def _replay_contract_stderr(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    """Run only the replay-contract startup stage and return what it printed."""
    factories = HubStartupFactories(
        runner=_not_reached,
        hub=_not_reached,
        journal=_not_reached,
        replay=_not_reached,
        logging=_not_reached,
        tls=_not_reached,
        certificate_pin_support=_not_reached,
        drain_aef=_not_reached,
    )
    with ExitStack() as resources:
        startup = HubStartup(
            args=build_parser().parse_args(argv), factories=factories, resources=resources
        )
        configure_replay_contract(startup)
    return capsys.readouterr().err


@pytest.mark.parametrize("enforcement", ["--require-acl", "--require-role-claim"])
def test_legacy_coverage_under_enforcement_warns_that_unsigned_frames_rest_on_the_connection(
    capsys: pytest.CaptureFixture[str], enforcement: str
) -> None:
    """ACL and role decisions on the unsigned frames are named as connection-bound."""
    err = _replay_contract_stderr(
        ["hub", "--require-message-auth", "--message-auth-coverage", "legacy", enforcement],
        capsys,
    )
    assert "WARNING --message-auth-coverage legacy signs only the first tranche" in err


def test_full_coverage_under_enforcement_gives_no_coverage_warning(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Full coverage binds every mutating frame, so there is nothing to warn about."""
    err = _replay_contract_stderr(["hub", "--require-message-auth", "--require-acl"], capsys)
    assert "--message-auth-coverage legacy" not in err
