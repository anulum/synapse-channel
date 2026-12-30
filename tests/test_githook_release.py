# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for git-hook auto-release of branch-scoped claims

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Any

import pytest
import websockets.asyncio.client as websocket_client
from websockets.asyncio.server import ServerConnection, serve

from claim_outcome_helpers import ClaimProxy, claim_proxy
from cli_e2e_helpers import git_repo, git_run
from hang_guard import HANG_GUARD_SECONDS, HUB_ANSWER_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, free_port, running_hub
from synapse_channel import cli_git
from synapse_channel.cli_locking import _lock
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.acl import CLAIM, AclPolicy, AclRule
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.path_identity import CanonicalPathIdentity, ClaimScopeIdentity
from synapse_channel.core.protocol import MessageType
from synapse_channel.git import githook
from synapse_channel.git.gitclaim import GitError, _default_git_runner, run_git_claim
from synapse_channel.git.githook import (
    RELEASE_REFUSED_EXIT_CODE,
    RELEASE_UNREACHABLE_EXIT_CODE,
    _paths_overlap,
    run_git_release,
)
from synapse_channel.git.path_identity import resolve_claim_scope_identity

GitPayload = dict[str, str]
ClaimSpec = tuple[str, list[str], GitPayload | None]


def _release_scope(
    _root: Path,
    paths: list[str],
    *,
    runner: object,
) -> tuple[Path, tuple[str, ...], ClaimScopeIdentity]:
    """Return one deterministic canonical scope for hook orchestration tests."""
    del runner
    displays = tuple(paths)
    return (
        Path("/repo"),
        displays,
        ClaimScopeIdentity(
            worktree_path="/repo",
            case_sensitive=True,
            paths=tuple(CanonicalPathIdentity(path, path) for path in displays),
        ),
    )


def _release_runner(
    changed: str,
    *,
    root: str = "/repo",
    branch: str = "x",
) -> Callable[[list[str]], str]:
    def run(args: list[str]) -> str:
        if args in (
            ["diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"],
            ["diff", "--name-only", "ORIG_HEAD", "HEAD"],
        ):
            return changed
        if args == ["rev-parse", "--show-toplevel"]:
            return root
        if args == ["symbolic-ref", "--quiet", "--short", "HEAD"]:
            return branch
        raise AssertionError(f"unexpected git args: {args!r}")

    return run


def test_release_overlap_does_not_trust_historical_object_identity() -> None:
    claim_identity = ClaimScopeIdentity(
        worktree_path="/repo",
        worktree_object_id="root:1",
        filesystem_namespace="host:1",
        case_sensitive=True,
        paths=(CanonicalPathIdentity("owned.py", "owned.py", "1:2"),),
    )
    changed_identity = ClaimScopeIdentity(
        worktree_path="/repo",
        worktree_object_id="root:1",
        filesystem_namespace="host:1",
        case_sensitive=True,
        paths=(CanonicalPathIdentity("alias.py", "alias.py", "1:2"),),
    )

    assert not _paths_overlap(
        ["owned.py"],
        ["alias.py"],
        claim_identity,
        changed_identity,
    )


async def _wait_until(
    predicate: Callable[[], bool], *, timeout: float = HANG_GUARD_SECONDS
) -> None:
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise TimeoutError("condition did not become true")


async def _claim_many(uri: str, owner: str, claims: list[ClaimSpec]) -> None:
    handle = await connect_agent(owner, uri)
    try:
        for task_id, paths, git in claims:
            await handle.agent.claim(task_id, worktree="/repo", paths=paths, git=git)

            def saw_claim_granted(message: dict[str, Any], expected: str = task_id) -> bool:
                return message.get("type") == "claim_granted" and message.get("task_id") == expected

            await handle.recorder.wait_for(saw_claim_granted)
    finally:
        await close_agents(handle)


async def test_connected_committer_is_not_released_without_worktree_identity(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live seat keeps its name, and a hook with no worktree identity releases nothing."""
    monkeypatch.setattr(githook, "resolve_claim_scope_identity", _release_scope)
    monkeypatch.setenv("SYN_IDENTITY", "committer/seat")
    git = {"branch": "x", "base": "main", "auto_release_on": "commit"}

    async def release_claims(**kwargs: Any) -> int:
        raise AssertionError(f"release must not run: {kwargs}")

    async with running_hub() as (hub, uri):
        await _claim_many(uri, "committer/seat", [("T-env", ["src/a.py"], git)])
        holder = await connect_agent("committer/seat", uri)
        try:
            ns = argparse.Namespace(
                task_id=None,
                uri="ws://baked",
                name="INSTALLER",
                trigger="commit",
                token="baked-tok",
                resolve_identity=True,
            )
            assert (
                cli_git._cmd_git_release(
                    ns, release_runner=release_claims, identity_resolver=lambda: None
                )
                == 0
            )
            assert "T-env" in hub.state.claims
            error = capsys.readouterr().err
            assert "synapse release --name <seat> --uri <hub> -- <task>" in error
            assert "Could not reach hub" not in error
            assert "INSTALLER" not in error
            assert "committer/seat" not in error
            await holder.agent.release("T-env")

            def saw_release(message: dict[str, Any]) -> bool:
                return (
                    message.get("type") == "release_granted" and message.get("task_id") == "T-env"
                )

            await holder.recorder.wait_for(saw_release)
        finally:
            await close_agents(holder)
        await _wait_until(lambda: not hub.state.claims)


async def test_run_git_release_releases_matching_claim(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(githook, "resolve_claim_scope_identity", _release_scope)
    async with running_hub() as (hub, uri):
        await _claim_many(
            uri,
            "me",
            [("T1", ["src/a.py"], {"branch": "x", "base": "main", "auto_release_on": "commit"})],
        )

        rc = await run_git_release(
            uri=uri,
            name="me",
            trigger="commit",
            runner=_release_runner("src/a.py\n"),
        )

        assert rc == 0
        await _wait_until(lambda: "T1" not in hub.state.claims)
    assert "release requested on commit: T1" in capsys.readouterr().out


async def test_the_welcome_probe_reads_only_a_welcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payloads: list[bytes | str] = [
        b'{"type":"welcome","release_sidecar":true}',
        "{",
        '{"type":"heartbeat"}',
        '{"type":"welcome"}',
    ]

    class _ProbeSocket:
        def __init__(self, raw: bytes | str) -> None:
            self.raw = raw

        async def __aenter__(self) -> _ProbeSocket:
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def recv(self) -> bytes | str:
            return self.raw

    def connect(_uri: str, **_kwargs: object) -> _ProbeSocket:
        return _ProbeSocket(payloads.pop(0))

    monkeypatch.setattr(websocket_client, "connect", connect)
    assert await githook.welcome_advertises_release_sidecar("ws://127.0.0.1:9") is True
    assert await githook.welcome_advertises_release_sidecar("ws://127.0.0.1:9") is None
    assert await githook.welcome_advertises_release_sidecar("ws://127.0.0.1:9") is None
    assert await githook.welcome_advertises_release_sidecar("ws://127.0.0.1:9") is False


async def test_a_live_seat_stays_up_while_its_sidecar_releases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(githook, "resolve_claim_scope_identity", _release_scope)
    git = {"branch": "x", "base": "main", "auto_release_on": "commit"}
    async with running_hub() as (hub, uri):
        await _claim_many(uri, "me", [("T1", ["src/a.py"], git)])
        holder = await connect_agent("me", uri)
        seat = holder.agent.connection
        try:
            rc = await run_git_release(
                uri=uri,
                name="me",
                trigger="commit",
                runner=_release_runner("src/a.py\n"),
            )
            assert rc == 0
            await _wait_until(lambda: "T1" not in hub.state.claims)
            await _wait_until(lambda: "me-release" not in hub.agent_sockets)
            assert "me" in hub.agent_sockets
            assert seat is not None and seat.close_code is None
        finally:
            await close_agents(holder)


async def test_an_advertising_hub_releases_an_offline_seat_after_the_sidecar_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(githook, "resolve_claim_scope_identity", _release_scope)
    git = {"branch": "x", "base": "main", "auto_release_on": "commit"}
    async with running_hub() as (hub, uri):
        await _claim_many(uri, "me", [("T1", ["src/a.py"], git)])
        blocker = await connect_agent("me-release", uri)
        held = blocker.agent.connection
        try:
            rc = await run_git_release(
                uri=uri,
                name="me",
                trigger="commit",
                runner=_release_runner("src/a.py\n"),
                ready_timeout=HUB_ANSWER_SECONDS,
            )
            assert rc == 0
            await _wait_until(lambda: "T1" not in hub.state.claims)
            await _wait_until(lambda: "me" not in hub.agent_sockets)
            assert "me-release" in hub.agent_sockets
            assert held is not None and held.close_code is None
        finally:
            await close_agents(blocker)


async def test_run_git_release_skips_non_matching_claims(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(githook, "resolve_claim_scope_identity", _release_scope)
    async with running_hub() as (hub, uri):
        await _claim_many(
            uri,
            "other",
            [
                (
                    "T1",
                    ["src/a.py"],
                    {"branch": "x", "base": "main", "auto_release_on": "commit"},
                )
            ],
        )
        await _claim_many(
            uri,
            "me",
            [
                ("T2", ["src/b.py"], None),
                ("T3", ["src/c.py"], {"branch": "x", "base": "main", "auto_release_on": "merge"}),
                ("T4", ["docs/x"], {"branch": "x", "base": "main", "auto_release_on": "commit"}),
                (
                    "T5",
                    ["src/target.py"],
                    {"branch": "x", "base": "main", "auto_release_on": "commit"},
                ),
            ],
        )

        rc = await run_git_release(
            uri=uri,
            name="me",
            trigger="commit",
            runner=_release_runner("src/target.py\n"),
        )

        assert rc == 0
        await _wait_until(lambda: "T5" not in hub.state.claims)
        assert set(hub.state.claims) == {"T1", "T2", "T3", "T4"}


async def _welcome_then_close(connection: ServerConnection) -> None:
    """Accept registration, send the renewal welcome, and drop the socket."""
    await connection.recv()
    await connection.send(
        json.dumps(
            {
                "type": MessageType.WELCOME,
                "sender": "hub",
                "hub_id": "closing-hub",
                "target": "self",
                "payload": "Welcome to Synapse",
                "lock_renewal_session": "a" * 32,
                "protocol_version": 1,
            }
        )
    )
    await connection.close()


@asynccontextmanager
async def _hub_that_closes_after_welcome() -> AsyncIterator[str]:
    """Serve a peer that dies after welcome, and yield its URI."""
    async with serve(_welcome_then_close, "127.0.0.1", 0) as server:
        sockets = server.sockets
        assert sockets is not None
        yield f"ws://127.0.0.1:{sockets[0].getsockname()[1]}"


async def test_real_repository_names_a_hub_that_closes_after_welcome(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A real commit and a real lock both stop when the hub drops the welcome."""
    repo = git_repo(tmp_path / "repo")
    monkeypatch.chdir(repo)
    async with _hub_that_closes_after_welcome() as uri:
        rc = await run_git_release(
            uri=uri, name="me", trigger="commit", ready_timeout=HANG_GUARD_SECONDS
        )
        release = capsys.readouterr()
        assert rc == RELEASE_UNREACHABLE_EXIT_CODE
        assert "Could not reach hub" not in release.out
        assert f"[me] Could not reach hub at {uri}." in release.err
        assert "Claims of me may stay held." in release.err
        assert "This commit changed:" not in release.err
        assert f"synapse release --name=me --uri={uri} -- <task>" in release.err
        marker = tmp_path / "child-ran"
        code = await _lock(
            uri=uri,
            name="me",
            task_id="mutex",
            command=[
                sys.executable,
                "-c",
                f"import pathlib; pathlib.Path({str(marker)!r}).write_text('ran')",
            ],
            paths=[],
            wait_timeout=0,
            ready_timeout=HANG_GUARD_SECONDS,
            release_timeout=HANG_GUARD_SECONDS,
        )
        locked = capsys.readouterr()
    assert code == 1
    assert "Could not reach hub" in locked.out
    assert not marker.exists()


async def test_unknown_repository_identity_returns_before_the_hub(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A runner that is not a repository exits 0 without opening a hub connection."""
    port = free_port()
    rc = await run_git_release(
        uri=f"ws://localhost:{port}",
        name="me",
        trigger="commit",
        runner=_release_runner("src/a.py\n"),
        ready_timeout=0.1,
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "Could not reach hub" not in captured.out
    assert "git error:" not in captured.out


async def test_run_git_release_git_error_returns_one() -> None:
    def bad_runner(_args: list[str]) -> str:
        raise GitError("not a git repository")

    rc = await run_git_release(
        uri="ws://localhost:9", name="me", trigger="commit", runner=bad_runner, ready_timeout=0.1
    )
    assert rc == 1


async def test_run_git_release_without_active_claims() -> None:
    async with running_hub() as (hub, uri):
        rc = await run_git_release(
            uri=uri,
            name="me",
            trigger="commit",
            runner=_release_runner("src/a.py\n"),
        )

        assert rc == 0
        assert not hub.state.claims


async def test_run_git_release_releases_whole_worktree_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(githook, "resolve_claim_scope_identity", _release_scope)
    async with running_hub() as (hub, uri):
        await _claim_many(
            uri,
            "me",
            [("T1", [], {"branch": "x", "base": "main", "auto_release_on": "commit"})],
        )

        rc = await run_git_release(
            uri=uri,
            name="me",
            trigger="commit",
            runner=_release_runner("src/a.py\n"),
        )

        assert rc == 0
        await _wait_until(lambda: "T1" not in hub.state.claims)


async def test_run_git_release_keeps_same_owner_claim_in_other_worktree(tmp_path: Path) -> None:
    """Canonical release matching cannot free an identical path in another repository."""
    repo = git_repo(tmp_path / "repo")
    other = git_repo(tmp_path / "other")
    for root in (repo, other):
        (root / "owned.py").write_text("VALUE = 1\n", encoding="utf-8")
        git_run(root, "add", "owned.py")
        git_run(root, "commit", "-q", "-m", "owned fixture")
    _, paths, identity = resolve_claim_scope_identity(repo, ("owned.py",))
    _, other_paths, other_identity = resolve_claim_scope_identity(other, ("owned.py",))
    # Claims must match the attached branch of the firing worktree (release_context).
    branch = _default_git_runner(["-C", str(repo), "branch", "--show-current"])
    git = {"branch": branch, "base": "main", "auto_release_on": "commit"}

    async with running_hub() as (hub, uri):
        handle = await connect_agent("me", uri)
        try:
            await handle.agent.claim(
                "HERE",
                worktree=str(repo),
                paths=paths,
                path_identity=identity.as_dict(),
                git=git,
            )
            await handle.agent.claim(
                "AWAY",
                worktree=str(other),
                paths=other_paths,
                path_identity=other_identity.as_dict(),
                git=git,
            )
            await handle.recorder.wait_for(
                lambda message: (
                    message.get("type") == "claim_granted" and message.get("task_id") == "AWAY"
                )
            )
        finally:
            await close_agents(handle)

        def runner(args: list[str]) -> str:
            command = args if "-C" in args else ["-C", str(repo), *args]
            return _default_git_runner(command)

        assert await run_git_release(uri=uri, name="me", trigger="commit", runner=runner) == 0
        await _wait_until(lambda: "HERE" not in hub.state.claims)
        assert "AWAY" in hub.state.claims


@pytest.mark.parametrize(
    "fault",
    [
        "registration",
        "state_request",
        "state_snapshot",
        "release",
        "lost",
        "invalid-identity",
        "non-mapping-snapshot",
    ],
)
async def test_run_git_release_retains_claim_when_snapshot_cannot_authorize_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], fault: str
) -> None:
    """Actual hook reads never release on missing or malformed scope evidence.

    A hub that gave no list of the claims is reported like one that was not reached, and
    so is one that ended the connection before the question, at it, behind its answer or
    at the release.
    """
    repo = git_repo(tmp_path / "repo")
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    git_run(repo, "add", "README.md")
    git_run(repo, "commit", "-q", "-m", "changed")

    def damage(data: dict[str, Any]) -> None:
        if data.get("type") == "state_snapshot":
            if fault == "non-mapping-snapshot":
                data["snapshot"] = "malformed"
            else:
                data["snapshot"]["active_claims"][0]["path_identity"] = {"version": 999}

    with contextlib.chdir(repo):
        async with running_hub() as (hub, upstream):
            assert (
                await run_git_claim(
                    uri=upstream,
                    name="me",
                    task_id="T",
                    paths=["README.md"],
                    auto_release_on="commit",
                )
                == 0
            )
            original = hub.state.claims["T"].as_persisted_dict()
            proxy = ClaimProxy(
                upstream,
                drop_grants=False,
                drop_snapshots=fault == "lost",
                transform=damage if fault in {"invalid-identity", "non-mapping-snapshot"} else None,
                ends_at=fault,
                ends_behind=fault,
            )
            async with claim_proxy(proxy) as uri:
                capsys.readouterr()
                listed = fault == "invalid-identity"
                code = await run_git_release(uri=uri, name="me", trigger="commit")
                assert code == (0 if listed else RELEASE_UNREACHABLE_EXIT_CODE)
                out, told = capsys.readouterr()
                assert "release requested" not in out
                silent = f"[me] The hub at {uri} did not say which claims are held."
                assert (silent in told, "Claims of me may stay held." in told) == (not listed,) * 2
            assert hub.state.claims["T"].as_persisted_dict() == original
            assert proxy.requests.count("release") == (fault == "release")
            assert await run_git_release(uri=upstream, name="me", trigger="commit") == 0
            await _wait_until(lambda: "T" not in hub.state.claims)


@pytest.mark.parametrize("sidecar", [True, False], ids=["release connection", "seat's own name"])
async def test_run_git_release_names_the_claim_that_the_hub_kept(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], sidecar: bool
) -> None:
    """A refused release is reported with the hub's reason; the other claim is released.

    Another machine of the same seat has taken KEPT and ANEW anew, so this machine knows
    a former epoch. ANEW was taken only between the list and this release; in the same
    time GONE was released by somebody and TAKEN went to another seat. Only the seat's
    own name is shown the claims of others.
    """
    repo = git_repo(tmp_path / "repo")
    for name in ("kept.md", "anew.md", "done.md"):
        (repo / name).write_text("changed\n", encoding="utf-8")
        git_run(repo, "add", name)
    git_run(repo, "commit", "-q", "-m", "changed")
    other_machine = partial(SynapseAgent, lease_epoch_root=tmp_path / "other")
    lists = 0

    async def advertised(_uri: str) -> bool:
        return sidecar

    def list_a_claim_that_is_gone(data: dict[str, Any]) -> None:
        nonlocal lists
        if data.get("type") == "state_snapshot" and data["snapshot"].get("active_claims"):
            lists += 1
            if lists == 1:
                claims = data["snapshot"]["active_claims"]
                for listed in claims:
                    listed["epoch"] = former.get(listed["task_id"], listed["epoch"])
                epoch = hub.state.claims["TAKEN"].epoch
                claims.extend(
                    {**claims[0], "task_id": task, "epoch": epoch} for task in ("GONE", "TAKEN")
                )

    with contextlib.chdir(repo):
        async with running_hub() as (hub, upstream):
            claim = partial(run_git_claim, uri=upstream, name="me", auto_release_on="commit")
            again = {"KEPT": ["kept.md"], "ANEW": ["anew.md"]}
            for task, paths in again.items():
                assert await claim(task_id=task, paths=paths) == 0
            former = {"ANEW": hub.state.claims["ANEW"].epoch}
            release = partial(run_git_release, name="me", trigger="commit")
            assert await release(uri=upstream, agent_factory=other_machine) == 0
            for task, paths in again.items():
                assert await claim(task_id=task, paths=paths, agent_factory=other_machine) == 0
            assert hub.state.claims["ANEW"].epoch != former["ANEW"]
            assert await claim(task_id="DONE", paths=["done.md"]) == 0
            assert await claim(name="you", task_id="TAKEN", paths=["taken.md"]) == 0
            proxy = ClaimProxy(upstream, transform=list_a_claim_that_is_gone)
            async with claim_proxy(proxy) as uri:
                capsys.readouterr()
                code = await release(uri=uri, welcome_probe=advertised)
            out, told = capsys.readouterr()
            assert code == RELEASE_REFUSED_EXIT_CODE
            assert set(hub.state.claims) == {"KEPT", "ANEW", "TAKEN"}
    assert "release requested on commit: ANEW, DONE, GONE, TAKEN" in out
    assert "[me] The hub refused to release 'KEPT': " in told
    assert "epoch is stale" in told
    assert told.count("refused to release") == 1


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (None, "access denied: release on claim:T; access denied: release on claim:U"),
        ("access \x1b[8mdenied", r"access \x1b[8mdenied"),
        ("", "it gave no reason"),
    ],
    ids=["as the hub says it", "the same words twice", "answers lost"],
)
async def test_run_git_release_names_a_claim_that_the_access_rules_keep(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], answer: str | None, reason: str
) -> None:
    """The gate in front of a release answers with an error that names no task.

    The claims that are still held show the refusal, also when no answer arrived. An
    error from before the releases is no reason, and the same words are told once, as
    text that no terminal takes for a command.
    """
    repo = git_repo(tmp_path / "repo")
    files = {"T": "README.md", "U": "more.md"}
    for name in files.values():
        (repo / name).write_text("changed\n", encoding="utf-8")
        git_run(repo, "add", name)
    git_run(repo, "commit", "-q", "-m", "changed")
    may_claim = AclPolicy([AclRule(CLAIM, "claim", "*"), AclRule(CLAIM, "path", "*")])

    def answer_otherwise(data: dict[str, Any]) -> None:
        if data.get("type") == MessageType.PRESENCE_UPDATE:
            data.update(type=MessageType.ERROR, payload="an error from before the releases")
        elif data.get("type") == MessageType.ERROR and answer is not None:
            data.update(type=MessageType.ERROR if answer else MessageType.CHAT, payload=answer)

    with contextlib.chdir(repo):
        async with running_hub(SynapseHub(acl_policy=may_claim, require_acl=True)) as (hub, uri):
            claim = partial(run_git_claim, uri=uri, name="me", auto_release_on="commit")
            for task, name in files.items():
                assert await claim(task_id=task, paths=[name]) == 0
            async with claim_proxy(ClaimProxy(uri, transform=answer_otherwise)) as proxied:
                capsys.readouterr()
                code = await run_git_release(uri=proxied, name="me", trigger="commit")
            out, told = capsys.readouterr()
            assert set(hub.state.claims) == set(files)
    assert code == RELEASE_REFUSED_EXIT_CODE
    assert "release requested" not in out
    for task in files:
        assert f"[me] The hub refused to release '{task}': {reason}\n" in told


async def test_run_git_release_local_identity_failure_is_noop() -> None:
    """An unresolved local repository never reaches the release mutation plane."""
    constructed = False

    def factory(*_args: object, **_kwargs: object) -> Any:
        nonlocal constructed
        constructed = True
        raise AssertionError("release client must not be constructed")

    assert (
        await run_git_release(
            uri="ws://unused",
            name="me",
            trigger="commit",
            runner=_release_runner("src/a.py\n"),
            agent_factory=factory,
        )
        == 0
    )
    assert not constructed
