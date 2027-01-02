# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the operator's file of service grants on real files and hubs
"""A program answers for a prefix only while the operator's file says so."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect

from cli_processes_helpers import _hub_ns
from cli_processes_hub_helpers import _close_runner
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import _await_listening, free_port, running_hub
from synapse_channel import cli_processes
from synapse_channel.cli import build_parser
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.hub_config import HubConfig, config_fingerprint
from synapse_channel.core.secret_files import SecretFileError
from synapse_channel.core.service_grants import (
    NO_SERVICE_GRANTS,
    ServiceGrantFile,
    ServiceGrants,
    ServiceGrantsError,
    parse_service_grants,
)
from test_service_rpc import Seat
from thread_file_calls import file_calls

PLANNER = Seat("PLANNER/service", "planner")
OTHER = Seat("OTHER/service", "other")


def _entry(seat: Seat, *prefixes: str, **more: object) -> dict[str, object]:
    """Return the entry of one service as an operator writes it."""
    return {
        "name": seat.name,
        "key_id": seat.kid,
        "public_key": seat.pub,
        "prefixes": list(prefixes),
        **more,
    }


def _text(*services: object, **more: object) -> str:
    """Return a whole document."""
    return json.dumps({"version": 1, "services": list(services), **more})


def _write(path: Path, text: str) -> None:
    """Put a new owner-only file in place of the former one in one step."""
    fresh = path.with_suffix(".new")
    fresh.write_text(text, encoding="utf-8")
    fresh.chmod(0o600)
    fresh.replace(path)


def _changed(source: ServiceGrantFile) -> ServiceGrants | None:
    """Look at the file and accept what it says, as the router does on its loop."""
    look = source.look()
    if look is None:
        return None
    source.accept(look)
    return look.grants


def test_a_document_names_each_prefix_with_its_name_and_key() -> None:
    """One service may hold several prefixes, and a document may grant nothing."""
    found = parse_service_grants(
        _text(_entry(PLANNER, "work", "plan_2"), _entry(OTHER, "sample", expires_at=1.5))
    )
    assert found.grants == {
        ("work", PLANNER.name, PLANNER.kid),
        ("plan_2", PLANNER.name, PLANNER.kid),
        ("sample", OTHER.name, OTHER.kid),
    }
    assert found.bundle is not None
    assert {(key.key_id, tuple(key.senders)) for key in found.bundle.keys.values()} == {
        (PLANNER.kid, (PLANNER.name,)),
        (OTHER.kid, (OTHER.name,)),
    }
    assert found.bundle.keys[OTHER.kid].expires_at == 1.5
    assert parse_service_grants(_text()).grants == frozenset()


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("{", "not valid JSON"),
        ("[]", "exactly version and services"),
        (_text(note=1), "exactly version and services"),
        ('{"version": 1, "version": 1, "services": []}', "appears twice"),
        ('{"version": true, "services": []}', "must be 1"),
        ('{"version": 2, "services": []}', "must be 1"),
        ('{"version": 1, "services": {}}', "services must be a list"),
        (_text("PLANNER"), "service 0 needs exactly"),
        (_text({"name": "A"}), "service 0 needs exactly"),
        (_text(_entry(PLANNER, "work", revoked=True)), "service 0 needs exactly"),
        (_text(_entry(PLANNER, "work", name=7)), "name must be text"),
        (_text(_entry(PLANNER, "work", key_id=" planner")), "key_id must be text"),
        (_text(_entry(PLANNER, "work", public_key="")), "public_key must be text"),
        (_text(_entry(PLANNER)), "at least one prefix"),
        (_text(_entry(PLANNER, prefixes="work")), "at least one prefix"),
        (_text(_entry(PLANNER, "Work")), "small letter first"),
        (_text(_entry(PLANNER, prefixes=[1])), "small letter first"),
        (_text(_entry(PLANNER, "work", public_key="AAAA")), "32 raw Ed25519 bytes"),
        (_text(_entry(PLANNER, "work", expires_at="soon")), "must be a number"),
        (_text(_entry(PLANNER, "work"), _entry(OTHER, "work")), "granted once"),
        (_text(_entry(PLANNER, "work", "work")), "granted once"),
        (_text(_entry(PLANNER, "work"), _entry(PLANNER, "plan", key_id="b")), "share one name"),
        (_text(_entry(PLANNER, "work"), _entry(OTHER, "plan", key_id="planner")), "duplicate"),
    ],
)
def test_one_fault_refuses_the_whole_document(text: str, reason: str) -> None:
    """Nothing of a faulty document is granted.

    Parameters
    ----------
    text : str
        The document.
    reason : str
        What the operator has to read.
    """
    with pytest.raises(ServiceGrantsError, match=reason):
        parse_service_grants(text)


def test_the_file_is_read_after_a_change_and_grants_nothing_while_it_is_unusable(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Each state of a faulty file is logged once, without its content."""
    path = tmp_path / "grants.json"
    source = ServiceGrantFile(path)
    with pytest.raises(SecretFileError, match="--service-grants"):
        source.load()
    assert _changed(source) == NO_SERVICE_GRANTS
    assert _changed(source) is None
    _write(path, _text(_entry(PLANNER, "work")))
    with caplog.at_level(logging.INFO):
        found = _changed(source)
    assert found is not None
    assert found.grants == {("work", PLANNER.name, PLANNER.kid)}
    assert _changed(source) is None
    assert PLANNER.pub not in caplog.text
    caplog.clear()
    _write(path, '{"secret": ')
    assert _changed(source) == NO_SERVICE_GRANTS
    assert _changed(source) is None
    assert len(caplog.records) == 1
    assert "not valid JSON" in caplog.text
    assert "secret" not in caplog.text
    path.unlink()
    assert _changed(source) == NO_SERVICE_GRANTS
    assert _changed(source) is None
    (tmp_path / "plain").touch()
    below = ServiceGrantFile(tmp_path / "plain" / "grants.json")
    assert _changed(below) == NO_SERVICE_GRANTS
    assert _changed(below) is None


def test_a_file_that_others_may_read_grants_nothing(tmp_path: Path) -> None:
    """The mode alone is a change, and so is a second name for the file."""
    path = tmp_path / "grants.json"
    _write(path, _text(_entry(PLANNER, "work")))
    source = ServiceGrantFile(path)
    before = _changed(source)
    assert before is not None
    path.chmod(0o644)
    assert _changed(source) == NO_SERVICE_GRANTS
    path.chmod(0o600)
    repaired = _changed(source)
    assert repaired is not None
    assert repaired.grants == before.grants
    os.link(path, tmp_path / "second.json")
    assert _changed(source) == NO_SERVICE_GRANTS


def test_the_option_refuses_an_unusable_file_at_the_start(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hub that could not read its grants does not begin to serve."""
    path = tmp_path / "grants.json"
    assert build_parser().parse_args(["hub"]).service_grants is None
    args = build_parser().parse_args(["hub", "--service-grants", str(path)])
    assert args.service_grants == str(path)
    assert cli_processes._cmd_hub(_hub_ns(service_grants=str(path)), runner=_close_runner) == 2
    assert "--service-grants" in capsys.readouterr().err
    _write(path, _text(_entry(PLANNER, "Work")))
    assert cli_processes._cmd_hub(_hub_ns(service_grants=str(path)), runner=_close_runner) == 2
    assert capsys.readouterr().err.startswith("synapse hub: --service-grants: service 0")
    _write(path, _text(_entry(PLANNER, "work")))
    assert cli_processes._cmd_hub(_hub_ns(service_grants=str(path)), runner=_close_runner) == 0


def test_the_file_changes_the_posture_of_a_hub_but_not_by_its_path(tmp_path: Path) -> None:
    """A hub without the option keeps the fingerprint that it always had."""
    first = config_fingerprint(HubConfig(service_grants=ServiceGrantFile(tmp_path / "a")))
    assert first == config_fingerprint(HubConfig(service_grants=ServiceGrantFile(tmp_path / "b")))
    assert first != config_fingerprint(HubConfig())


async def test_a_service_keeps_its_route_until_its_own_grant_changes(tmp_path: Path) -> None:
    """A new key under the same name withdraws the route of the former one."""
    path = tmp_path / "grants.json"
    planner, other = Seat("PLANNER/service", "planner"), Seat("OTHER/service", "other")
    _write(path, _text(_entry(planner, "work")))
    hub = SynapseHub(HubConfig(hub_id="offline", service_grants=ServiceGrantFile(path)))
    async with running_hub(hub) as (_, url), connect(url) as wp, connect(url) as wo:
        await planner.join(wp)
        await other.join(wo)
        await planner.send("service.register", prefix="work")
        await planner.read("registered")
        _write(path, _text(_entry(planner, "work"), _entry(other, "sample")))
        with file_calls() as on_the_serving_thread:
            await other.send("service.register", prefix="sample")
            await other.read("registered")
        assert on_the_serving_thread == []
        assert sorted(hub.services.routes) == ["sample", "work"]
        _write(path, _text(_entry(planner, "work", public_key=other.pub), _entry(other, "sample")))
        await other.send("service.call", prefix="work", method="list", request_id="one")
        await other.expect("SERVICE_UNAVAILABLE")
        assert sorted(hub.services.routes) == ["sample"]


async def _hub_with_a_cancelled_look(path: Path, caplog: pytest.LogCaptureFixture) -> SynapseHub:
    """Return a hub whose first look at the file was cancelled while a thread made it.

    From Python 3.13 on, a look that the thread ends at once is over in one step of the
    loop, before anybody can cancel it. Another hub tries then.
    """
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        while True:
            caplog.clear()
            hub = SynapseHub(HubConfig(hub_id="offline", service_grants=ServiceGrantFile(path)))
            look = asyncio.create_task(hub.services.refresh())
            await asyncio.sleep(0)
            if look.cancel():
                with pytest.raises(asyncio.CancelledError):
                    await look
                return hub
            await look


async def test_a_look_that_is_cancelled_is_made_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Neither the state of the file nor its grants count, and no line says that they do."""
    path = tmp_path / "grants.json"
    caplog.set_level(logging.INFO)
    for _ in range(20):
        _write(path, _text(_entry(PLANNER, "work")))
        hub = await _hub_with_a_cancelled_look(path, caplog)
        assert hub.services.grants == frozenset()
        assert "in force" not in caplog.text
        await hub.services.refresh()
        assert hub.services.grants == {("work", PLANNER.name, PLANNER.kid)}
        assert caplog.text.count("in force") == 1
        _write(path, "{")
        await asyncio.gather(*(hub.services.refresh() for _ in range(8)))
        assert hub.services.grants == frozenset()
        assert caplog.text.count("no service is granted until") == 1


async def test_a_frame_that_waited_for_the_file_counts_only_for_the_current_connection(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A seat that connected anew meanwhile gets no answer for its former connection."""
    path = tmp_path / "grants.json"
    _write(path, _text(_entry(PLANNER, "work")))
    hub = SynapseHub(HubConfig(hub_id="offline", service_grants=ServiceGrantFile(path)))
    caller = Seat("TEST/caller", "caller")
    caplog.set_level(logging.INFO)
    async with running_hub(hub) as (_, url), connect(url) as former, connect(url) as newer:
        await caller.join(former)
        async with hub.services.refreshing:
            await caller.send("service.call", prefix="work", method="list", request_id="one")
            async with asyncio.timeout(HANG_GUARD_SECONDS):
                while "request_id=one" not in caplog.text:
                    await asyncio.sleep(0.01)
            await caller.join(newer, takeover=True)
            assert hub.services.audit["UNVERIFIED"] == 0
        async with asyncio.timeout(HANG_GUARD_SECONDS):
            while not hub.services.audit["UNVERIFIED"]:
                await asyncio.sleep(0.01)
        assert hub.services.audit["SERVICE_UNAVAILABLE"] == 0
        await caller.send("service.call", prefix="work", method="list", request_id="two")
        await caller.expect("SERVICE_UNAVAILABLE")


@pytest.mark.real_hub
async def test_a_running_hub_follows_the_operators_file(tmp_path: Path) -> None:
    """Grant, refusal, a change beside it, withdrawal and a broken file without a restart."""
    path = tmp_path / "grants.json"
    planner, other, caller = (
        Seat("PLANNER/service", "planner"),
        Seat("OTHER/service", "other"),
        Seat("TEST/caller", "caller"),
    )
    _write(path, _text(_entry(planner, "work")))
    port = free_port()
    process = await asyncio.create_subprocess_exec(
        str(Path(sys.executable).parent / "synapse"),
        *("hub", "--host", "localhost", "--port", str(port), "--log-level", "INFO"),
        *("--db", str(tmp_path / "hub.db"), "--service-grants", str(path)),
        env={**os.environ, "HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path / "data")},
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        await _await_listening(port)
        url = f"ws://localhost:{port}"
        async with connect(url) as wp, connect(url) as wo, connect(url) as wc:
            for seat, socket in ((planner, wp), (other, wo), (caller, wc)):
                await seat.join(socket)

            async def call(rid: str) -> None:
                await caller.send(
                    "service.call", prefix="work", method="list", request_id=rid, body={"rid": rid}
                )

            async def served(rid: str) -> None:
                await call(rid)
                forward = await planner.read("forward")
                assert forward["identity"]["bound_name"] == caller.name
                await planner.send("service.reply", token_id=forward["token_id"], body=rid)
                result: dict[str, Any] = await caller.read("result")
                assert (result["request_id"], result["body"]) == (rid, rid)

            await other.send("service.register", prefix="work")
            await other.expect("DENIED")
            await planner.send("service.register", prefix="work")
            await planner.read("registered")
            await served("granted")

            _write(path, _text(_entry(planner, "work"), _entry(other, "sample")))
            await other.send("service.register", prefix="sample")
            await other.read("registered")
            await served("unchanged")

            await call("withdrawn")
            pending = await planner.read("forward")
            _write(path, _text(_entry(other, "sample")))
            await call("after")
            codes = [(await caller.read("error"))["request_id"] for _ in range(2)]
            assert sorted(codes) == ["after", "withdrawn"]
            await planner.send("service.reply", token_id=pending["token_id"], body="late")
            await planner.expect("INVALID_REPLY")
            await planner.send("service.register", prefix="work")
            await planner.expect("DENIED")

            _write(path, "{")
            await other.send("service.register", prefix="sample")
            await other.expect("DENIED")
            _write(path, _text(_entry(planner, "work")))
            await planner.send("service.register", prefix="work")
            await planner.read("registered")
            await served("again")
    finally:
        if process.returncode is None:
            process.terminate()
        _, stderr = await asyncio.wait_for(process.communicate(), HANG_GUARD_SECONDS)
    assert process.returncode == 0, stderr.decode(errors="replace")[-2000:]
    log = stderr.decode()
    assert log.count("no service is granted until") == 1
    assert f"service grants in force: [('work', '{planner.name}', 'planner')]" in log
    assert f"service sender={caller.name!r} type=service.call prefix=work request_id=granted" in log
    assert caller.pub not in log
