# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — identifier grammar unit and end-to-end regression tests

"""Tests for strict ASCII identifier grammar across registration, channels, roles, and peering."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosedError

from hub_e2e_helpers import read_until_type, running_hub
from synapse_channel.connect_failures import describe_connect_failure, is_name_conflict_close
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.channels import ChannelRegistry
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.hub_address import (
    federated_sender,
    is_single_seat,
    parse_hub_qualified,
)
from synapse_channel.core.identifiers import (
    MAX_CHANNEL_ID_LENGTH,
    MAX_ROLE_LENGTH,
    MAX_SENDER_LENGTH,
    is_valid_channel_id,
    is_valid_role,
    is_valid_sender,
    is_valid_subject_pattern,
)
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.role_grants import RoleGrantError, RoleGrants, load_role_grants


@pytest.mark.parametrize(
    "sender",
    [
        "A",
        "agent-1",
        "anon-123456",
        "SYNAPSE-CHANNEL/agent-1a2b",
        "PROJ/all",
        "PROJ/system",
        "user/terminal-1519658",
        "a.b_c-1/d.e_f-2",
        "x" * MAX_SENDER_LENGTH,
        "operator:dashboard",
        "operator:studio/ops-a",
        "operator:PROJ/all",
        "operator:" + "x" * (MAX_SENDER_LENGTH - len("operator:")),
    ],
)
def test_valid_senders_accepted_by_grammar(sender: str) -> None:
    """Bare seats, single-namespace seats, anon names, and scoped system/all names pass."""
    assert is_valid_sender(sender)


@pytest.mark.parametrize(
    "sender",
    [
        "",
        " ",
        "all",
        "All",
        "ALL",
        "Syn\u0430pseHub",  # Cyrillic 'a' U+0430 look-alike
        "SynapseHub\u200b",  # zero-width space
        "alice\u202ebob",  # BiDi RLO
        "PROJ/caf\u0065\u0301",  # NFD decomposed combining accent
        "PROJ/caf\u00e9",  # non-ASCII NFC
        "evil\nFORGED",
        "alice\x07",
        "alice bob",
        "PROJ/*",
        "alice,bob",
        "PROJ/?",
        "PROJ/[a]",
        "PROJ/",
        "PROJ/-rx",
        "/alice",
        "A//B",
        "A/B/C",
        ".hidden",
        "-leading",
        "_leading",
        "PROJ/..",
        "PROJ/seat@peer",
        "role:PROJ/mgr",
        "x" * (MAX_SENDER_LENGTH + 1),
        "operator:",
        "operator:all",
        "operator:ALL",
        "operator:operator:dashboard",
        "Operator:dashboard",
        "OPERATOR:dashboard",
        "operator: dashboard",
        "operator:Synаpse",
        "operator:a/b/c",
        "operator:PROJ/seat@peer",
        "operator:" + "x" * (MAX_SENDER_LENGTH - len("operator:") + 1),
        "admin:dashboard",
        "dashboard:operator",
    ],
)
def test_invalid_senders_rejected_by_grammar(sender: str) -> None:
    """Homoglyphs, zero-width, BiDi, non-ASCII, controls, globs, bad slashes, and 'all' fail."""
    assert not is_valid_sender(sender)


@pytest.mark.parametrize(
    "channel_id",
    [
        "ops",
        "project:release",
        "SYNAPSE-CHANNEL/ops:v1.2_3",
        "c" * MAX_CHANNEL_ID_LENGTH,
    ],
)
def test_valid_channel_ids_accepted(channel_id: str) -> None:
    """ASCII channels including colons and slash-separated segments pass."""
    assert is_valid_channel_id(channel_id)


@pytest.mark.parametrize(
    "channel_id",
    [
        "",
        "bad channel",
        "ops\x1b",
        "ops\u200b",
        "ops\u202e",
        "ch\u0430nnel",
        "a//b",
        "a/",
        "/a",
        "a*",
        "a,b",
        "a@b",
        "c" * (MAX_CHANNEL_ID_LENGTH + 1),
    ],
)
def test_invalid_channel_ids_rejected(channel_id: str) -> None:
    """Controls, whitespace, globs, non-ASCII, empty segments, and overlong channel ids fail."""
    assert not is_valid_channel_id(channel_id)


@pytest.mark.parametrize(
    "role",
    [
        "a/me",
        "SYNAPSE-CHANNEL/coordinator",
        "REMANENTIA/role/memory-consumer",
        "a/b/c",
        "p.1/r_2-3",
        "p/" + "r" * (MAX_ROLE_LENGTH - 2),
    ],
)
def test_valid_roles_accepted(role: str) -> None:
    """Two or more slash-separated ASCII segments pass as role addresses."""
    assert is_valid_role(role)


@pytest.mark.parametrize(
    "role",
    [
        "",
        "coordinator",
        "a/",
        "/r",
        "a//b",
        "a/-role",
        "a/r\u200b",
        "a/r\n",
        "a/\u0430dmin",
        "a/*",
        "a/b c",
        "a/b:c",
        "p/" + "r" * (MAX_ROLE_LENGTH - 1),
    ],
)
def test_invalid_roles_rejected(role: str) -> None:
    """Bare names, empty segments, globs, colons, controls, non-ASCII, and long roles fail."""
    assert not is_valid_role(role)


@pytest.mark.parametrize(
    "pattern",
    [
        "a/me",
        "alice",
        "SYNAPSE-CHANNEL/worker-2759",
        "SYNAPSE-CHANNEL/*",
        "a/*",
    ],
)
def test_valid_subject_patterns_accepted(pattern: str) -> None:
    """Valid senders and single-segment <project>/* namespace globs pass."""
    assert is_valid_subject_pattern(pattern)


@pytest.mark.parametrize(
    "pattern",
    [
        "",
        "all",
        "*",
        "/*",
        "A//B",
        "A/",
        "/A",
        "*/*/*",
        "A/B/*",
        "REMANENTIA/role/memory-consumer",
        "SYNAPSE-CHANNEL/worker-*",
        "SYNAPSE-CHANNEL/?",
        "SYNAPSE-CHANNEL/[a]",
        "a,b",
        "a@b",
        "a:b",
        "a b",
        "SYNAPSE-CHANNEL/\u200b",
        "SYN\u0410PSE/*",
        "a" * (MAX_SENDER_LENGTH - 1) + "/*",
    ],
)
def test_invalid_subject_patterns_rejected(pattern: str) -> None:
    """Empty/double/trailing slashes, arbitrary globs, non-ASCII, controls, and long globs fail."""
    assert not is_valid_subject_pattern(pattern)


@pytest.mark.parametrize(
    "bad_sender",
    [
        "Syn\u0430pseHub",
        "SynapseHub\u200b",
        "alice\u202ebob",
        "PROJ/caf\u0065\u0301",
        "evil\nFORGED",
        "all",
        "PROJ/*",
        "PROJ/",
        "A/B/C",
        "x" * (MAX_SENDER_LENGTH + 1),
    ],
)
async def test_hub_refuses_invalid_sender_with_4009_invalid_identity(
    bad_sender: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Invalid senders close 4009 with reason 'invalid identity', no binding, and escaped logs."""
    async with running_hub() as (hub, uri):
        async with connect(uri) as websocket:
            await read_until_type(websocket, "welcome")
            with caplog.at_level(logging.WARNING, logger="synapse.hub"):
                await websocket.send(
                    json.dumps({"sender": bad_sender, "type": "heartbeat", "payload": "online"})
                )
                refused = await read_until_type(websocket, "name_conflict")
                with pytest.raises(ConnectionClosedError) as exc_info:
                    await websocket.recv()

    assert refused["target"] == bad_sender
    assert "not a valid agent identifier" in refused["payload"]
    assert exc_info.value.rcvd is not None
    assert exc_info.value.rcvd.code == 4009
    assert exc_info.value.rcvd.reason == "invalid identity"
    assert bad_sender not in hub.agent_sockets
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "invalid identity refused" in logged
    assert "\nFORGED" not in logged
    assert "\u200b" not in logged
    assert "\u202e" not in logged


@pytest.mark.parametrize("relay", ["operator:dashboard", "operator:studio/ops-a"])
async def test_hub_binds_the_dashboard_operator_relay_identity(relay: str) -> None:
    """The dashboard's documented ``operator:<sender>`` relay identity registers and is bound."""
    async with running_hub() as (hub, uri):
        async with connect(uri) as websocket:
            await read_until_type(websocket, "welcome")
            await websocket.send(
                json.dumps({"sender": relay, "type": "heartbeat", "payload": "online"})
            )
            await websocket.send(
                json.dumps({"sender": relay, "type": "chat", "target": "all", "payload": "hi"})
            )
            echoed = await read_until_type(websocket, "chat")
            assert echoed["sender"] == relay
            assert relay in hub.agent_sockets


async def test_reserved_sender_stays_first_and_escapes_warning_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Reserved forms including '@' with controls stay 4009 'reserved identity' and escape logs."""
    crafted = "alice\nFORGED@peer"
    async with running_hub() as (hub, uri):
        async with connect(uri) as websocket:
            await read_until_type(websocket, "welcome")
            with caplog.at_level(logging.WARNING, logger="synapse.hub"):
                await websocket.send(
                    json.dumps({"sender": crafted, "type": "heartbeat", "payload": "online"})
                )
                refused = await read_until_type(websocket, "name_conflict")
                with pytest.raises(ConnectionClosedError) as exc_info:
                    await websocket.recv()

    assert "reserved" in refused["payload"]
    assert exc_info.value.rcvd is not None
    assert exc_info.value.rcvd.code == 4009
    assert exc_info.value.rcvd.reason == "reserved identity"
    assert crafted not in hub.agent_sockets
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert r"reserved identity refused sender=alice\nFORGED@peer" in logged
    assert "alice\nFORGED@peer" not in logged


async def test_invalid_sender_is_refused_before_authentication_and_pinning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An invalid sender on a secured hub fails 4009 invalid identity before auth/TOFU.

    The log of the hub keeps no more of the name than a valid one may have.
    """
    crafted = "Syn\u0430pseHub" * 1000
    hub = SynapseHub(
        authenticator=TokenAuthenticator("secret-token"),
        require_identity_binding=True,
        identity_pin_path=tmp_path / "pins.json",
    )
    async with running_hub(hub) as (_, uri):
        async with connect(uri) as websocket:
            await websocket.send(
                json.dumps(
                    {
                        "sender": crafted,
                        "type": "heartbeat",
                        "token": "wrong-token",
                    }
                )
            )
            refused = await read_until_type(websocket, "name_conflict")
            with pytest.raises(ConnectionClosedError) as exc_info:
                await websocket.recv()

    assert refused["type"] == "name_conflict"
    shown = f"{crafted[:256]}… (10000 characters)"
    assert refused["payload"].startswith(f"Name '{shown}' is not a valid agent identifier.")
    assert exc_info.value.rcvd is not None
    assert exc_info.value.rcvd.code == 4009
    assert exc_info.value.rcvd.reason == "invalid identity"
    assert hub.agent_sockets == {}
    assert not (tmp_path / "pins.json").exists()
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert f"sender={shown} requester_host=" in logged
    assert crafted[:257] not in logged


def test_connect_failures_excludes_invalid_identity_from_name_conflict() -> None:
    """Invalid identity 4009 closes are never retried as live conflicts and give clear guidance."""
    assert not is_name_conflict_close(4009, "invalid identity")
    assert not is_name_conflict_close(4009, "reserved identity")
    assert is_name_conflict_close(4009, "name conflict")
    described = describe_connect_failure(
        "bad",
        "ws://127.0.0.1:8765",
        close_code=4009,
        close_reason="invalid identity",
    )
    assert "not a valid agent identifier" in described
    assert "code 4009" in described


def test_channel_registry_enforces_identifier_grammar() -> None:
    """Channels reject malformed ids, owners, invitees, and members while keeping valid ones."""
    registry = ChannelRegistry()
    assert registry.create("project:release", owner="PROJ/alice")[0] is True
    assert registry.create("bad\u200bchan", owner="PROJ/alice") == (False, "invalid channel id")
    assert registry.create("bad chan", owner="PROJ/alice") == (False, "invalid channel id")
    assert registry.create("ops", owner="Syn\u0430pseHub") == (False, "invalid owner")
    assert registry.invite("project:release", "PROJ/alice", "bob\u202e") == (
        False,
        "invalid invitee",
    )
    assert registry.join("project:release", "bob\u200b") == (False, "invalid member")


def test_role_grants_enforces_role_and_subject_grammar(tmp_path: Path) -> None:
    """Role grants reject malformed roles and malformed subject patterns in memory and on disk."""
    grants = (
        RoleGrants({})
        .with_grant("SYNAPSE-CHANNEL/coordinator", "SYNAPSE-CHANNEL/*")
        .with_grant("REMANENTIA/role/memory-consumer", "REMANENTIA/worker-1")
    )
    assert grants.may_claim("SYNAPSE-CHANNEL/worker-2759", "SYNAPSE-CHANNEL/coordinator")
    assert grants.may_claim("REMANENTIA/worker-1", "REMANENTIA/role/memory-consumer")

    with pytest.raises(RoleGrantError, match="<project>/<role>"):
        RoleGrants({}).with_grant("PROJ/mgr\u200b", "PROJ/alice")
    with pytest.raises(RoleGrantError, match="<project>/<role>"):
        RoleGrants({}).with_grant("PROJ//b", "PROJ/alice")
    for bad_subject in (
        "A//B",
        "A/",
        "*/*/*",
        "PROJ/worker-*",
        "PROJ/\u0430lice",
        "all",
        "REMANENTIA/role/memory-consumer",
    ):
        with pytest.raises(RoleGrantError, match="subject"):
            RoleGrants({}).with_grant("PROJ/mgr", bad_subject)

    store_path = tmp_path / "grants.json"
    store_path.write_text(
        json.dumps({"grants": {"PROJ/mgr": ["A//B"]}}),
        encoding="utf-8",
    )
    with pytest.raises(RoleGrantError, match="subject"):
        load_role_grants(store_path)


async def test_heartbeat_drops_invalid_roles_without_closing_socket() -> None:
    """Heartbeat keeps its forgiving drop posture for malformed roles while binding valid ones."""
    async with running_hub() as (hub, uri):
        async with connect(uri) as websocket:
            await read_until_type(websocket, "welcome")
            await websocket.send(
                json.dumps(
                    {
                        "sender": "PROJ/alice",
                        "type": "heartbeat",
                        "roles": [
                            "PROJ/reviewer",
                            "REMANENTIA/role/memory-consumer",
                            "bare-role",
                            "PROJ/rev\u200b",
                            "PROJ//b",
                            "PROJ/*",
                        ],
                    }
                )
            )
            await read_until_type(websocket, "presence_update")
            await websocket.send(json.dumps({"sender": "PROJ/alice", "type": "who_request"}))
            await read_until_type(websocket, "who_snapshot")
            assert hub.roles_of("PROJ/alice") == (
                "PROJ/reviewer",
                "REMANENTIA/role/memory-consumer",
            )


def test_hub_address_enforces_ascii_seat_grammar() -> None:
    """Cross-hub parsing, single-seat checks, and federated senders reject Unicode/control seats."""
    assert parse_hub_qualified("Syn\u0430pseHub@peer") is None
    assert parse_hub_qualified("alice\u200b@peer") is None
    assert parse_hub_qualified("PROJ/a b@peer") is None
    assert parse_hub_qualified("PROJ/a,PROJ/b@peer") is not None
    assert not is_single_seat("All")
    assert not is_single_seat("Syn\u0430pseHub")
    assert not is_single_seat("PROJ/a b")
    assert is_single_seat("PROJ/bob")
    with pytest.raises(ValueError, match="invalid forwarded sender"):
        federated_sender("Syn\u0430pseHub", "peer")
    with pytest.raises(ValueError, match="invalid forwarded sender"):
        federated_sender("all", "peer")


def test_journal_replay_still_loads_historical_non_ascii_senders(tmp_path: Path) -> None:
    """Replay must never refuse pre-existing journal rows whose sender predates the grammar."""
    db_path = tmp_path / "legacy.db"
    store = EventStore(db_path)
    try:
        store.append(
            EventKind.CHAT,
            {
                "sender": "legacy/caf\u00e9",
                "target": "all",
                "type": "chat",
                "payload": "historical",
            },
        )
        store.append(
            EventKind.ROLE_BINDING,
            {
                "identity": "legacy/caf\u00e9",
                "roles": ["legacy/caf\u00e9"],
            },
        )
    finally:
        store.close()

    reopened = EventStore(db_path)
    hub = SynapseHub(journal=reopened)
    try:
        assert any(msg.get("sender") == "legacy/caf\u00e9" for msg in hub.chat_history)
    finally:
        reopened.close()
