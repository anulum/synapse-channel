# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for client-side git-scoped claims

from __future__ import annotations

from pathlib import Path

import pytest
from websockets.asyncio.server import ServerConnection, serve

from cli_e2e_helpers import git_repo, git_run
from hang_guard import HUB_ANSWER_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, free_port, running_hub
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.protocol import MessageType
from synapse_channel.git.gitclaim import GitError, run_git_claim
from synapse_channel.git.githook import install_hooks


def _claim_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create and enter one real feature-branch repository for a claim journey."""
    repo = git_repo(tmp_path / "repo")
    git_run(repo, "branch", "-M", "feature/x")
    monkeypatch.chdir(repo)
    return repo


async def test_run_git_claim_granted_sends_git_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _claim_repo(tmp_path, monkeypatch)
    async with running_hub(SynapseHub()) as (hub, uri):
        rc = await run_git_claim(
            uri=uri,
            name="me",
            task_id="T1",
            paths=["src/a.py"],
            base="develop",
            auto_release_on="commit",
        )

    assert rc == 0
    claim = hub.state.claims["T1"]
    assert claim.owner == "me"
    assert claim.paths == ("src/a.py",)
    assert claim.worktree == str(repo.resolve())
    assert claim.path_identity is not None
    assert claim.git is not None
    assert claim.git.as_dict() == {
        "branch": "feature/x",
        "base": "develop",
        "auto_release_on": "commit",
    }


async def test_run_git_claim_surfaces_name_conflict_close(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _claim_repo(tmp_path, monkeypatch)
    # Claiming under a name another live session already holds (a common slip:
    # reusing your own waiter's identity) must name the real cause, not time out
    # with a misleading "no response from hub".
    async with running_hub(SynapseHub()) as (_hub, uri):
        holder = await connect_agent("busy-name", uri)
        try:
            rc = await run_git_claim(
                uri=uri,
                name="busy-name",
                task_id="T1",
                paths=["src/a.py"],
            )
        finally:
            await close_agents(holder)

    assert rc == 1
    out = capsys.readouterr().out
    assert "already online" in out
    assert "code 4009" in out
    assert "no response from hub" not in out


async def test_run_git_claim_reports_connected_hub_without_welcome(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _claim_repo(tmp_path, monkeypatch)

    async def wait_for_client(websocket: ServerConnection) -> None:
        await websocket.wait_closed()

    async with serve(wait_for_client, "127.0.0.1", 0) as server:
        uri = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        code = await run_git_claim(
            uri=uri,
            name="me",
            task_id="T1",
            paths=["src/a.py"],
            ready_timeout=HUB_ANSWER_SECONDS,
        )

    assert code == 1
    said = f"Connected to hub at {uri}. No welcome arrived within {HUB_ANSWER_SECONDS:g}s."
    assert said in capsys.readouterr().out


async def test_run_git_claim_surfaces_hub_at_capacity_close(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _claim_repo(tmp_path, monkeypatch)
    async with running_hub(SynapseHub(max_clients=1)) as (_hub, uri):
        filler = await connect_agent("filler", uri)
        try:
            rc = await run_git_claim(
                uri=uri,
                name="me",
                task_id="T1",
                paths=["src/a.py"],
            )
        finally:
            await close_agents(filler)

    assert rc == 1
    out = capsys.readouterr().out
    assert "hub at capacity" in out
    assert "code 4013" in out


async def test_run_git_claim_uses_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _claim_repo(tmp_path, monkeypatch)
    token = "s3cret"
    async with running_hub(SynapseHub(authenticator=TokenAuthenticator([token]))) as (hub, uri):
        rc = await run_git_claim(
            uri=uri,
            name="me",
            task_id="T1",
            paths=["src/a.py"],
            token=token,
        )

    assert rc == 0
    assert hub.state.claims["T1"].owner == "me"


async def test_run_git_claim_warns_when_auto_release_hook_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _claim_repo(tmp_path, monkeypatch)
    async with running_hub(SynapseHub()) as (_hub, uri):
        rc = await run_git_claim(
            uri=uri,
            name="me",
            task_id="T1",
            paths=["src"],
            auto_release_on="merge",
        )

    assert rc == 0
    out = capsys.readouterr().out
    assert "will NOT fire" in out and "synapse git-hook" in out
    assert "synapse release --name=me -- T1" in out


async def test_run_git_claim_silent_when_hook_is_installed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _claim_repo(tmp_path, monkeypatch)
    install_hooks(uri="ws://t", name="me", hooks_dir=repo / ".git" / "hooks")
    async with running_hub(SynapseHub()) as (_hub, uri):
        rc = await run_git_claim(
            uri=uri,
            name="me",
            task_id="T1",
            paths=["src"],
            auto_release_on="merge",
        )

    assert rc == 0
    assert "will NOT fire" not in capsys.readouterr().out


async def test_run_git_claim_no_warning_for_manual_auto_release(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _claim_repo(tmp_path, monkeypatch)
    async with running_hub(SynapseHub()) as (_hub, uri):
        rc = await run_git_claim(
            uri=uri,
            name="me",
            task_id="T1",
            paths=["src"],
            auto_release_on="manual",
        )

    assert rc == 0
    assert "will NOT fire" not in capsys.readouterr().out


async def test_run_git_claim_denied_by_existing_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _claim_repo(tmp_path, monkeypatch)
    async with running_hub(SynapseHub()) as (_hub, uri):
        alpha = await connect_agent("ALPHA", uri)
        try:
            await alpha.agent.claim("BLOCK", worktree=str(repo.resolve()), paths=["src"])
            await alpha.recorder.wait_for(
                lambda message: (
                    message.get("type") == MessageType.CLAIM_GRANTED
                    and message.get("task_id") == "BLOCK"
                )
            )
            rc = await run_git_claim(
                uri=uri,
                name="me",
                task_id="T1",
                paths=["src/a.py"],
                attempts=2,
            )
        finally:
            await close_agents(alpha)

    assert rc == 1


async def test_run_git_claim_unreachable_hub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _claim_repo(tmp_path, monkeypatch)
    rc = await run_git_claim(
        uri=f"ws://127.0.0.1:{free_port()}",
        name="me",
        task_id="T1",
        paths=[],
        ready_timeout=0.1,
        attempts=1,
    )
    assert rc == 1


async def test_run_git_claim_git_error_on_repo_resolution() -> None:
    def runner(args: list[str]) -> str:
        if args == ["rev-parse", "--show-toplevel"]:
            raise GitError("not inside a work tree")
        return "main"

    rc = await run_git_claim(
        uri="ws://127.0.0.1:1",
        name="me",
        task_id="T1",
        paths=[],
        runner=runner,
    )
    assert rc == 1


async def test_run_git_claim_git_error() -> None:
    def bad_runner(_args: list[str]) -> str:
        raise GitError("not a git repository")

    rc = await run_git_claim(
        uri="ws://127.0.0.1:1",
        name="me",
        task_id="T1",
        paths=[],
        runner=bad_runner,
    )
    assert rc == 1
