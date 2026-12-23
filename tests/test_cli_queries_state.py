# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the read-only hub query commands (who/state/board/manifest/health)

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
import time
from pathlib import Path

import pytest

from cli_e2e_helpers import run_cli
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import AgentHandle, close_agents, connect_agent, free_port, running_hub
from synapse_channel import cli, cli_queries
from synapse_channel.claim_state import fetch_state_snapshot
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.multihub_fold import fold_observed_state
from synapse_channel.core.multihub_merge import HubEvent
from synapse_channel.observed_peers import ObservedPeerSnapshot


async def test_packaged_state_and_overlap_agree_after_real_lease_expiry() -> None:
    async with running_hub(SynapseHub()) as (_, uri):
        owner = await connect_agent("expiry/owner", uri)
        contender = await connect_agent("expiry/contender", uri)
        try:
            await owner.agent.claim("short-lease", ttl_seconds=30, paths=["short-lease"])
            await owner.agent.claim("retained-lease", ttl_seconds=90, paths=["retained-lease"])
            await owner.recorder.wait_for(
                lambda message: (
                    message.get("type") == "claim_granted"
                    and message.get("task_id") == "retained-lease"
                )
            )
            await owner.agent.save_checkpoint("short-lease", "resume-here")
            await owner.recorder.wait_for(
                lambda message: (
                    message.get("type") == "checkpoint_saved"
                    and message.get("task_id") == "short-lease"
                )
            )
            before = await fetch_state_snapshot(
                uri=uri, requester="expiry/snapshot-before", token=None, timeout=HANG_GUARD_SECONDS
            )
            short = next(row for row in before["active_claims"] if row["task_id"] == "short-lease")
            expires = float(short["lease_expires_at"])
            await contender.agent.claim("overlap", paths=["short-lease"])
            await contender.recorder.wait_for(
                lambda message: (
                    message.get("type") == "claim_denied" and message.get("task_id") == "overlap"
                )
            )
            argv = [
                sys.executable,
                "-m",
                "synapse_channel.cli",
                "state",
                "--uri",
                uri,
                "--name",
                "expiry/cli",
                "--owner",
                "expiry/owner",
            ]
            visible = await asyncio.to_thread(
                subprocess.run, argv, capture_output=True, text=True, timeout=HANG_GUARD_SECONDS
            )
            assert visible.returncode == 0, visible.stderr
            assert "Active claims (2)" in visible.stdout
            assert "short-lease [claimed]" in visible.stdout
            assert "checkpoint=resume-here" in visible.stdout
            await asyncio.sleep(max(0, expires - time.time()) + 0.05)
            expired = await asyncio.to_thread(
                subprocess.run, argv, capture_output=True, text=True, timeout=HANG_GUARD_SECONDS
            )
            assert expired.returncode == 0, expired.stderr
            assert "Active claims (1)" in expired.stdout
            assert "short-lease" not in expired.stdout
            assert "retained-lease [claimed]" in expired.stdout
            await contender.agent.claim("short-lease", paths=["short-lease"])
            await contender.recorder.wait_for(
                lambda message: (
                    message.get("type") == "claim_granted"
                    and message.get("task_id") == "short-lease"
                    and message.get("owner") == "expiry/contender"
                )
            )
            after = await fetch_state_snapshot(
                uri=uri, requester="expiry/snapshot-after", token=None, timeout=HANG_GUARD_SECONDS
            )
            renewed = next(row for row in after["active_claims"] if row["task_id"] == "short-lease")
            assert renewed["owner"] == "expiry/contender"
            assert renewed["checkpoint"] == "resume-here"
            assert renewed["epoch"] > short["epoch"]
        finally:
            await close_agents(contender, owner)


async def _claim(
    uri: str,
    name: str,
    task_id: str,
    *,
    paths: list[str],
    checkpoint: str = "",
    git: dict[str, str] | None = None,
) -> AgentHandle:
    handle = await connect_agent(name, uri)
    await handle.agent.claim(task_id, paths=paths, git=git)
    await handle.recorder.wait_for(
        lambda message: (
            message.get("type") == "claim_granted"
            and message.get("task_id") == task_id
            and message.get("owner") == name
        )
    )
    if checkpoint:
        await handle.agent.save_checkpoint(task_id, checkpoint)
        await handle.recorder.wait_for(
            lambda message: (
                message.get("type") == "checkpoint_saved" and message.get("task_id") == task_id
            )
        )
    return handle


async def test_state_prints_claims_filtered(capsys: pytest.CaptureFixture[str]) -> None:
    async with running_hub(SynapseHub()) as (_, uri):
        quantum = await _claim(uri, "quantum/agent-1", "T1", paths=["src"], checkpoint="cp1")
        other = await _claim(uri, "other/agent-2", "T2", paths=["docs"])
        try:
            code = await cli_queries._state(uri=uri, name="U", owner="quantum")
        finally:
            await close_agents(quantum, other)

    assert code == 0
    out = capsys.readouterr().out
    assert "Active claims (1)" in out
    assert "T1" in out
    assert "checkpoint=cp1" in out
    assert "other/agent-2" not in out


async def test_state_lists_all_without_owner(capsys: pytest.CaptureFixture[str]) -> None:
    async with running_hub(SynapseHub()) as (_, uri):
        owner = await _claim(uri, "a", "T1", paths=["src"])
        try:
            assert await cli_queries._state(uri=uri, name="U") == 0
        finally:
            await close_agents(owner)

    assert "Active claims (1)" in capsys.readouterr().out


async def test_packaged_state_reports_a_refused_identity_without_replacing_the_pin(
    tmp_path: Path,
) -> None:
    """A stale local key gets an actionable refusal from the real state command."""
    name = "query/pinned"
    original_home = tmp_path / "original"
    original = {
        "XDG_DATA_HOME": str(original_home),
        "XDG_STATE_HOME": str(original_home),
        "SYNAPSE_TOKEN": "",
    }
    replacement_home = tmp_path / "replacement"
    replacement = {
        "XDG_DATA_HOME": str(replacement_home),
        "XDG_STATE_HOME": str(replacement_home),
        "SYNAPSE_TOKEN": "",
    }
    async with running_hub(SynapseHub(identity_pin_path=tmp_path / "pins.json")) as (hub, uri):
        args = ("state", "--name", name, "--uri", uri)
        observer = await connect_agent("query/observer", uri)
        try:
            admitted = await asyncio.to_thread(run_cli, *args, env=original)
            assert admitted.ok(), admitted.output
            assert "Active claims (0)" in admitted.stdout
            pin = hub.identity_pins.pinned(name)
            assert pin is not None
            await observer.recorder.wait_for(
                lambda frame: (
                    frame.get("type") == "presence_update"
                    and frame.get("agent") == name
                    and frame.get("event") == "left"
                ),
                timeout=HANG_GUARD_SECONDS,
            )
        finally:
            await close_agents(observer)

        refused = await asyncio.to_thread(run_cli, *args, env=replacement)
        assert refused.returncode == 1, refused.output
        assert f"[{name}] identity proof refused:" in refused.stdout
        assert "code 4013" in refused.stdout
        assert "Active claims" not in refused.stdout
        assert "Traceback" not in refused.output
        assert hub.identity_pins.pinned(name) == pin

        recovered = await asyncio.to_thread(run_cli, *args, env=original)
        assert recovered.ok(), recovered.output
        assert "Active claims (0)" in recovered.stdout


async def test_state_reports_unreachable(capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        await cli_queries._state(uri=f"ws://127.0.0.1:{free_port()}", name="U", ready_timeout=0.1)
        == 1
    )
    assert "Could not reach hub" in capsys.readouterr().out


async def test_state_query_fails_when_no_matching_snapshot() -> None:
    rendered: list[str] = []
    async with running_hub(SynapseHub()) as (_, uri):
        assert (
            await cli_queries._query_hub(
                uri=uri,
                name="U",
                token=None,
                response_type="not_a_real_snapshot_type",
                request=lambda agent: agent.request_state(),
                render=lambda value: rendered.append(str(value)),
                attempts=1,
            )
            == 1
        )
    assert rendered == []


def test_cmd_state_dispatches_real_query() -> None:
    ns = argparse.Namespace(
        uri=f"ws://127.0.0.1:{free_port()}",
        name="U",
        owner=None,
        token=None,
        ready_timeout=0.1,
    )
    assert cli_queries._cmd_state(ns) == 1


async def test_state_shows_git_branch(capsys: pytest.CaptureFixture[str]) -> None:
    async with running_hub(SynapseHub()) as (_, uri):
        owner = await _claim(
            uri,
            "a",
            "T1",
            paths=["src"],
            git={"branch": "feature/x", "base": "main", "auto_release_on": "merge"},
        )
        try:
            assert await cli_queries._state(uri=uri, name="U") == 0
        finally:
            await close_agents(owner)

    assert "git=feature/x->main" in capsys.readouterr().out


def test_render_state_marks_observed_claims_as_advisory(
    capsys: pytest.CaptureFixture[str],
) -> None:
    observed = ObservedPeerSnapshot(
        hub_id="east",
        uri="ws://east",
        reachable=True,
        cursor=1,
        state=fold_observed_state(
            [
                HubEvent(
                    "east",
                    1,
                    1.0,
                    EventKind.CLAIM,
                    {"task_id": "T", "owner": "remote/agent", "paths": ["src/x.py"]},
                )
            ]
        ),
    )

    cli_queries._render_state({"active_claims": []}, observed_peers=(observed,))

    out = capsys.readouterr().out
    assert "Active claims (0)" in out
    assert "Observed claims (1; advisory, never local grants):" in out
    assert "T [observed@east] owner=remote/agent paths=src/x.py" in out


def test_state_parser_accepts_observed_peer_flags() -> None:
    args = cli.build_parser().parse_args(
        [
            "state",
            "--observed-peer",
            "east=ws://127.0.0.1:8877",
            "--observed-token",
            "secret",
            "--observed-timeout",
            "3.5",
        ]
    )

    assert args.observed_peers[0].hub_id == "east"
    assert args.observed_peers[0].uri == "ws://127.0.0.1:8877"
    assert args.observed_token == "secret"
    assert args.observed_timeout == 3.5


def test_parsers_accept_observed_pin_and_commands_refuse_a_stray_pin(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--observed-pin`` parses fail-fast and a pin for an unfetched hub exits 2."""
    pin = "sha256:" + "a" * 64
    args = cli.build_parser().parse_args(
        ["state", "--observed-peer", "east=wss://e:8877", "--observed-pin", f"east={pin}"]
    )
    assert args.observed_pins == [("east", pin)]

    with pytest.raises(SystemExit) as excinfo:
        cli.build_parser().parse_args(["who", "--observed-pin", "east=md5:aa"])
    assert excinfo.value.code == 2

    for command in ("who", "state"):
        stray = cli.build_parser().parse_args([command, "--observed-pin", f"ghost={pin}"])
        assert stray.func(stray) == 2
        assert "does not fetch" in capsys.readouterr().err


def test_render_state_marks_a_claim_whose_holder_is_offline(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An offline holder is visible before the hub releases its claim."""
    cli_queries._render_state(
        {
            "active_claims": [
                {
                    "task_id": "T-AWAY",
                    "status": "claimed",
                    "owner": "P/a",
                    "paths": ["src"],
                    "holder_online": False,
                    "holder_offline_seconds": 12.4,
                },
                {
                    "task_id": "T-HERE",
                    "status": "claimed",
                    "owner": "P/b",
                    "paths": [],
                    "holder_online": True,
                    "holder_offline_seconds": None,
                },
            ]
        }
    )
    lines = capsys.readouterr().out.splitlines()
    away = next(line for line in lines if "T-AWAY" in line)
    here = next(line for line in lines if "T-HERE" in line)
    assert away.endswith("holder-offline=12s")
    assert "holder-offline" not in here
