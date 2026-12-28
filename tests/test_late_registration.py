# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a signed registration that the hub reads too late
"""A registration read too late is refused for this attempt, not for good.

On 26 December 2026 a hub on a machine short of memory stood still for up to
47 seconds. Twenty signatures of its own seats were then older than the window
of ten seconds. The hub answered as if each key were a foreign one, and every
unbounded waiter among them stopped until somebody started it again.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel import cli_arm
from synapse_channel.connect_failures import (
    CAPACITY_CLOSE_CODE,
    describe_connect_failure,
    is_identity_refused_close,
    registration_requires_change,
)
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.identity_binding import parse_identity_trust_document
from synapse_channel.core.identity_keys import load_signing_key, public_key_b64, sign_registration
from synapse_channel.core.message_auth import (
    DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS,
    EventSignatureTrustBundle,
    MessageReplayCache,
)
from synapse_channel.core.protocol import build_envelope
from synapse_channel.machine_identity import machine_identity_agent_kwargs

NAME = "PROJ/late"
WAITER = f"{NAME}-rx"
REASON = "registration signature expired"


def _machine_key(folder: Path) -> tuple[Ed25519PrivateKey, str]:
    machine = machine_identity_agent_kwargs(base=folder)
    return load_signing_key(str(machine["identity_key_path"])), str(machine["identity_key_id"])


def _bundle(
    key: Ed25519PrivateKey, key_id: str, *, expires_at: float | None = None
) -> EventSignatureTrustBundle:
    """Return an operator's bundle that lets ``key`` prove the name."""
    entry: dict[str, Any] = {
        "key_id": key_id,
        "public_key": public_key_b64(key),
        "senders": [NAME],
    }
    if expires_at is not None:
        entry["expires_at"] = expires_at
    return EventSignatureTrustBundle(
        keys=parse_identity_trust_document({"keys": [entry]}),
        replay_cache=MessageReplayCache(
            max_entries=16, window_seconds=DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS
        ),
    )


def _registration(
    key: Ed25519PrivateKey, key_id: str, *, sequence: int, age: float
) -> dict[str, Any]:
    """Sign the first frame of a client ``age`` seconds in the past."""
    frame = build_envelope(NAME, "heartbeat", target="System", payload="online")
    frame["identity_public_key"] = public_key_b64(key)
    return sign_registration(
        frame,
        private_key=key,
        key_id=key_id,
        nonce=f"late-{sequence}",
        sequence=sequence,
        signed_at=time.time() - age,
    )


async def _register(uri: str, frame: dict[str, Any]) -> tuple[int | None, str, dict[str, Any]]:
    """Send ``frame`` and return the close code, its reason and the hub's error."""
    error: dict[str, Any] = {}
    async with connect(uri) as websocket:
        await websocket.recv()  # welcome
        await websocket.send(json.dumps(frame))
        await websocket.send(
            json.dumps(build_envelope(NAME, "who_request", target="System", payload="who"))
        )
        try:
            while True:
                answer = json.loads(await asyncio.wait_for(websocket.recv(), HANG_GUARD_SECONDS))
                if answer.get("type") == "error":
                    error = answer
                if answer.get("type") == "who_snapshot":
                    return None, "", error
        except ConnectionClosed:
            return websocket.close_code, str(websocket.close_reason), error


async def test_a_late_signature_is_refused_without_a_verdict_on_the_key(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A late first use pins nothing, and a late owner keeps the pin and comes back."""
    key, key_id = _machine_key(tmp_path / "machine-a")
    late = DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS + 50.0
    hub = SynapseHub(hub_id="syn-late", identity_pin_path=tmp_path / "pins.json")
    async with running_hub(hub) as (_, uri):
        code, reason, error = await _register(uri, _registration(key, key_id, sequence=1, age=late))
        assert (code, reason) == (CAPACITY_CLOSE_CODE, REASON)
        assert error["verification_result"] == "expired"
        assert "compare the clocks" in error["payload"]
        assert "identity reclaim" not in error["payload"]
        assert hub.identity_pins.pinned(NAME) is None

        assert (await _register(uri, _registration(key, key_id, sequence=2, age=0.0)))[0] is None
        pin = hub.identity_pins.pinned(NAME)
        assert pin is not None

        caplog.clear()
        code, reason, _error = await _register(
            uri, _registration(key, key_id, sequence=3, age=late)
        )
        assert (code, reason) == (CAPACITY_CLOSE_CODE, REASON)
        assert hub.identity_pins.pinned(NAME) == pin
        (row,) = [r.getMessage() for r in caplog.records if "signature expired" in r.getMessage()]
        assert row.startswith(f"{REASON} name={NAME} key={key_id} age_seconds=6")

        assert (await _register(uri, _registration(key, key_id, sequence=4, age=0.0)))[0] is None


async def test_a_foreign_key_stays_foreign_however_late_it_comes(tmp_path: Path) -> None:
    """Lateness never softens the refusal of a key that the pin does not name."""
    owner, owner_id = _machine_key(tmp_path / "machine-a")
    stranger, stranger_id = _machine_key(tmp_path / "machine-b")
    hub = SynapseHub(hub_id="syn-late", identity_pin_path=tmp_path / "pins.json")
    async with running_hub(hub) as (_, uri):
        assert (await _register(uri, _registration(owner, owner_id, sequence=1, age=0.0)))[
            0
        ] is None
        code, reason, error = await _register(
            uri, _registration(stranger, stranger_id, sequence=1, age=60.0)
        )
    assert (code, reason) == (CAPACITY_CLOSE_CODE, "identity pin mismatch")
    assert error["verification_result"] == "unknown_key"


async def test_a_stranger_that_names_the_key_of_the_owner_is_not_called_late(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Only the owner can sign with the key, so a forged signature is judged before its time."""
    owner, owner_id = _machine_key(tmp_path / "machine-a")
    stranger, _ = _machine_key(tmp_path / "machine-b")
    hub = SynapseHub(hub_id="syn-late", identity_pin_path=tmp_path / "pins.json")
    async with running_hub(hub) as (_, uri):
        assert (await _register(uri, _registration(owner, owner_id, sequence=1, age=0.0)))[
            0
        ] is None
        for sequence, age in ((2, 0.0), (3, 60.0)):
            code, reason, error = await _register(
                uri, _registration(stranger, owner_id, sequence=sequence, age=age)
            )
            assert (code, reason) == (CAPACITY_CLOSE_CODE, "identity pin mismatch")
            assert error["verification_result"] == "bad_signature"
    assert REASON not in caplog.text


async def test_a_late_owner_signs_in_again_on_a_hub_with_an_operator_bundle(
    tmp_path: Path,
) -> None:
    """The bundle knows the key; a forged signature and an ended key stay refused for good."""
    key, key_id = _machine_key(tmp_path / "machine-a")
    stranger, _ = _machine_key(tmp_path / "machine-b")
    hub = SynapseHub(
        hub_id="syn-late",
        require_identity_binding=True,
        identity_trust_bundle=_bundle(key, key_id),
    )
    async with running_hub(hub) as (_, uri):
        code, reason, error = await _register(uri, _registration(key, key_id, sequence=1, age=60.0))
        assert (code, reason) == (CAPACITY_CLOSE_CODE, REASON)
        assert error["verification_result"] == "expired"
        assert not registration_requires_change(code, reason)
        code, reason, error = await _register(
            uri, _registration(stranger, key_id, sequence=2, age=60.0)
        )
        assert (reason, error["verification_result"]) == (
            "identity binding failed",
            "bad_signature",
        )
        assert (await _register(uri, _registration(key, key_id, sequence=3, age=0.0)))[0] is None

    ended = SynapseHub(
        hub_id="syn-late",
        require_identity_binding=True,
        identity_trust_bundle=_bundle(key, key_id, expires_at=time.time() - 1.0),
    )
    async with running_hub(ended) as (_, uri):
        code, reason, error = await _register(uri, _registration(key, key_id, sequence=4, age=0.0))
        assert (reason, error["verification_result"]) == ("identity binding failed", "expired")
        assert registration_requires_change(code, reason)


async def test_a_key_of_the_bundle_that_ends_later_may_sign_in_again(tmp_path: Path) -> None:
    """An end that is still to come does not turn a late signature into a refused key."""
    key, key_id = _machine_key(tmp_path / "machine-a")
    hub = SynapseHub(
        hub_id="syn-late",
        require_identity_binding=True,
        identity_trust_bundle=_bundle(key, key_id, expires_at=time.time() + 86400.0),
    )
    async with running_hub(hub) as (_, uri):
        code, reason, error = await _register(uri, _registration(key, key_id, sequence=1, age=60.0))
        assert (code, reason) == (CAPACITY_CLOSE_CODE, REASON)
        assert error["verification_result"] == "expired"
        assert not registration_requires_change(code, reason)
        assert (await _register(uri, _registration(key, key_id, sequence=2, age=0.0)))[0] is None


async def test_a_clock_ahead_of_the_hub_is_named_as_such(tmp_path: Path) -> None:
    """The signature lies in the future of the hub; the text has no negative age."""
    key, key_id = _machine_key(tmp_path / "machine-a")
    hub = SynapseHub(hub_id="syn-late", identity_pin_path=tmp_path / "pins.json")
    async with running_hub(hub) as (_, uri):
        code, reason, error = await _register(
            uri, _registration(key, key_id, sequence=1, age=-3600.0)
        )
    assert (code, reason) == (CAPACITY_CLOSE_CODE, REASON)
    assert "seconds after the time of this hub" in error["payload"]
    assert "at most 10 before and 1 after" in error["payload"]
    assert " -" not in error["payload"]


async def test_an_unbounded_waiter_signs_in_again_after_a_stall(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    """Hub and link stand still while the first registration waits; the waiter still wakes."""
    machine = machine_identity_agent_kwargs(base=tmp_path / "machine-a")
    connections = 0
    stalled: list[bool] = []

    async def relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal connections
        connections += 1
        hub_reader, hub_writer = await asyncio.open_connection("127.0.0.1", hub_port)
        own_port = int(writer.get_extra_info("sockname")[1])
        request = await reader.readuntil(b"\r\n\r\n")
        hub_writer.write(request.replace(b":%d\r\n" % own_port, b":%d\r\n" % hub_port, 1))

        async def copy(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
            try:
                while data := await source.read(65536):
                    sink.write(data)
                    await sink.drain()
                    if source is reader and not stalled:
                        # The frame is on its way and nobody runs to read it: the whole
                        # event loop stands still, as a hub without memory does.
                        stalled.append(True)
                        time.sleep(DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS + 1.0)
            except ConnectionError:
                pass
            finally:
                sink.close()

        await asyncio.gather(copy(reader, hub_writer), copy(hub_reader, writer))

    # A longer registration timeout: the stall must meet the check of the signature.
    hub = SynapseHub(
        hub_id="syn-late",
        identity_pin_path=tmp_path / "pins.json",
        auth_timeout=6 * DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS,
    )
    async with running_hub(hub) as (_, uri):
        hub_port = int(uri.rsplit(":", 1)[1])
        server = await asyncio.start_server(relay, "127.0.0.1", 0)
        port = int(server.sockets[0].getsockname()[1])
        observer = await connect_agent("OBSERVER", uri)
        waiter = asyncio.create_task(
            cli_arm._arm(
                uri=f"ws://127.0.0.1:{port}",
                name=WAITER,
                for_name=NAME,
                directed_only=True,
                max_wakes=1,
                reconnect_delay=0.0,
                identity_key_path=str(machine["identity_key_path"]),
                identity_key_id=str(machine["identity_key_id"]),
            )
        )
        try:
            deadline = time.monotonic() + HANG_GUARD_SECONDS
            while hub.clients.agent_sockets.get(WAITER) is None and not waiter.done():
                assert time.monotonic() < deadline, "the waiter never came back"
                await asyncio.sleep(0.05)
            await observer.agent.chat("wake after the stall", target=NAME)
            assert await asyncio.wait_for(waiter, timeout=HANG_GUARD_SECONDS) == 0
        finally:
            waiter.cancel()
            await close_agents(observer)
            server.close()
    printed = capsys.readouterr().out
    assert connections == 2
    assert f"{REASON} name={WAITER}" in caplog.text
    assert "wake after the stall" in printed
    assert "re-arm the waiter" in printed
    assert "disarming" not in printed


def test_the_reason_tells_a_client_to_try_again() -> None:
    """Only a refused key stops a client; lateness names the clocks and allows a retry."""
    assert not is_identity_refused_close(CAPACITY_CLOSE_CODE, REASON)
    assert not registration_requires_change(CAPACITY_CLOSE_CODE, REASON)
    text = describe_connect_failure(
        NAME, "ws://h", close_code=CAPACITY_CLOSE_CODE, close_reason=REASON
    )
    assert "Connect again" in text and "compare the clocks" in text
    assert "hub at capacity" not in text
