# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — provider-neutral file claim guard regressions

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from cli_e2e_helpers import git_repo, git_run
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import running_hub
from synapse_channel.claim_state import ClaimStateError, fetch_state_snapshot
from synapse_channel.codex_claim_guard import evaluate_hook_event
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.file_claim_guard import (
    ClaimRequest,
    FileClaimGuardError,
    GuardVerdict,
    MutationRequest,
    RepositoryTarget,
    decide_targets_from_snapshot,
    denial_payload,
    evaluate_mutation_request,
    requester_name,
    resolve_repository_targets,
)
from synapse_channel.git.gitclaim import run_git_claim
from synapse_channel.git.path_identity import resolve_claim_scope_identity
from synapse_channel.git.semantic_scope import semantic_scope_path


def _runner(root: Path, branch: str = "main") -> Callable[[list[str]], str]:
    def run(args: list[str]) -> str:
        if "ls-files" in args:
            return ""
        if "core.ignorecase" in args:
            return "false"
        return f"{root}\n{branch}"

    return run


def _claim(root: Path, paths: list[str]) -> dict[str, Any]:
    return {
        "task_id": "TASK",
        "owner": "seat/one",
        "status": "claimed",
        "worktree": str(root),
        "paths": paths,
        "git": {"branch": "main", "base": "main", "auto_release_on": "manual"},
    }


def test_multi_target_resolution_deduplicates_and_requires_every_path(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    request = MutationRequest(
        session_id="session",
        tool_use_id="tool",
        cwd=tmp_path,
        file_paths=(Path("src/a.py"), Path("src/b.py"), Path("./src/a.py")),
    )
    targets = resolve_repository_targets(request, provider="Provider", runner=_runner(tmp_path))
    assert [target.relative_path for target in targets] == ["src/a.py", "src/b.py"]

    allowed = decide_targets_from_snapshot(
        {"active_claims": [_claim(tmp_path, ["src/a.py", "src/b.py"])]},
        identity="seat/one",
        targets=targets,
    )
    assert allowed.allowed

    denied = decide_targets_from_snapshot(
        {"active_claims": [_claim(tmp_path, ["src/a.py"])]},
        identity="seat/one",
        targets=targets,
    )
    assert not denied.allowed
    assert "src/b.py" in denied.reason
    assert denied.reason_code == "GUARD_NO_CLAIM"


def test_real_hardlink_target_requires_its_own_display_claim(tmp_path: Path) -> None:
    repo = git_repo(tmp_path / "repo")
    owned = repo / "owned.py"
    alias = repo / "alias.py"
    owned.write_text("VALUE = 1\n", encoding="utf-8")
    alias.hardlink_to(owned)
    git_run(repo, "add", "owned.py", "alias.py")
    git_run(repo, "commit", "-q", "-m", "hardlink fixture")
    root, displays, identity = resolve_claim_scope_identity(repo, ["owned.py"])
    claim = _claim(root, [displays[0]])
    claim["path_identity"] = identity.as_dict()
    request = MutationRequest("session", "tool", root, (Path("alias.py"),))

    targets = resolve_repository_targets(request, provider="Provider")
    verdict = decide_targets_from_snapshot(
        {"active_claims": [claim]},
        identity="seat/one",
        targets=targets,
    )

    assert not verdict.allowed
    assert "alias.py" in verdict.reason


def test_resolution_rejects_empty_paths_and_relative_cwd(tmp_path: Path) -> None:
    """Reject missing or unresolvable inputs before querying the repository."""
    empty = MutationRequest("session", "tool", tmp_path, ())
    with pytest.raises(RuntimeError, match="no mutation paths"):
        resolve_repository_targets(empty, provider="Provider")

    relative = MutationRequest("session", "tool", Path("relative"), (Path("file.py"),))
    with pytest.raises(RuntimeError, match="cwd must be absolute"):
        resolve_repository_targets(relative, provider="Provider")

    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    invalid = MutationRequest("session", "tool", tmp_path, (Path("loop/file.py"),))
    with pytest.raises(RuntimeError, match="not a valid path"):
        resolve_repository_targets(invalid, provider="Provider")


def test_precise_edit_can_use_one_unambiguous_symbol_claim(tmp_path: Path) -> None:
    source = "src/a.py"
    target = RepositoryTarget(tmp_path.resolve(), "main", source)
    owner_scope = semantic_scope_path(source, "owned")
    other_scope = semantic_scope_path(source, "other")

    denied = decide_targets_from_snapshot(
        {"active_claims": [_claim(tmp_path, [owner_scope])]},
        identity="seat/one",
        targets=(target,),
    )
    assert not denied.allowed
    assert "claim required" in denied.reason
    assert denied.reason_code == "GUARD_NO_CLAIM"

    allowed = decide_targets_from_snapshot(
        {"active_claims": [_claim(tmp_path, [owner_scope])]},
        identity="seat/one",
        targets=(target,),
        allow_semantic_source=True,
    )
    assert allowed.allowed

    competing = _claim(tmp_path, [other_scope])
    competing["owner"] = "seat/two"
    ambiguous = decide_targets_from_snapshot(
        {"active_claims": [_claim(tmp_path, [owner_scope]), competing]},
        identity="seat/one",
        targets=(target,),
        allow_semantic_source=True,
    )
    assert not ambiguous.allowed
    assert "ambiguous" in ambiguous.reason
    assert ambiguous.reason_code == "GUARD_OWNERSHIP_AMBIGUOUS"


def test_requester_pool_is_stable_and_bounded(tmp_path: Path) -> None:
    names = {
        requester_name(MutationRequest("session", f"tool-{index}", tmp_path, (Path("a"),)), "owner")
        for index in range(100)
    }
    assert len(names) <= 16
    request = MutationRequest("session", "tool", tmp_path, (Path("a"),))
    assert requester_name(request, "owner") == requester_name(request, "owner")
    assert all(name.startswith("claim-hook/") for name in names)


@pytest.mark.asyncio
async def test_evaluation_converts_authoritative_state_failure_to_denial(tmp_path: Path) -> None:
    recorded: list[dict[str, Any]] = []

    async def unavailable(**_kwargs: object) -> dict[str, Any]:
        raise ClaimStateError("hub unavailable")

    async def record(**kwargs: Any) -> bool:
        recorded.append(kwargs)
        return True

    verdict = await evaluate_mutation_request(
        MutationRequest("session", "tool", tmp_path, (Path("new.py"),)),
        provider="Provider",
        identity="seat/one",
        uri="ws://hub",
        token=None,
        timeout=0.1,
        state_fetcher=unavailable,
        git_runner=_runner(tmp_path),
        denial_recorder=record,
    )
    assert not verdict.allowed
    assert verdict.reason == "hub unavailable"
    assert verdict.reason_code == "GUARD_STATE_UNREACHABLE"
    assert recorded[0]["reason_code"] == "GUARD_STATE_UNREACHABLE"
    assert recorded[0]["paths"] == ("new.py",)


@pytest.mark.asyncio
async def test_evaluation_propagates_precise_semantic_permission(tmp_path: Path) -> None:
    source = "src/a.py"
    scope = semantic_scope_path(source, "run")

    async def snapshot(**_kwargs: object) -> dict[str, Any]:
        return {"active_claims": [_claim(tmp_path, [scope])]}

    verdict = await evaluate_mutation_request(
        MutationRequest(
            "session",
            "tool",
            tmp_path,
            (Path(source),),
            allow_semantic_source=True,
        ),
        provider="Provider",
        identity="seat/one",
        uri="ws://hub",
        token=None,
        timeout=0.1,
        state_fetcher=snapshot,
        git_runner=_runner(tmp_path),
    )
    assert verdict.allowed


@pytest.mark.asyncio
async def test_evidence_failure_never_weakens_the_guard_denial(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async def snapshot(**_kwargs: object) -> dict[str, Any]:
        return {"active_claims": []}

    async def broken_recorder(**_kwargs: object) -> bool:
        raise RuntimeError("evidence transport unavailable")

    verdict = await evaluate_mutation_request(
        MutationRequest("session", "tool", tmp_path, (Path("new.py"),)),
        provider="Provider",
        identity="seat/one",
        uri="ws://hub",
        token="token",
        timeout=0.1,
        state_fetcher=snapshot,
        git_runner=_runner(tmp_path),
        denial_recorder=broken_recorder,
    )

    assert not verdict.allowed
    assert verdict.reason_code == "GUARD_NO_CLAIM"
    assert "new.py" in verdict.reason
    assert "RuntimeError" in caplog.text
    assert "evidence transport unavailable" not in caplog.text


async def test_a_target_name_that_cannot_be_a_claim_path_is_refused(tmp_path: Path) -> None:
    """A control character in a target name refuses the edit before any claim state is read."""
    repo = git_repo(tmp_path / "repo")
    verdict = await evaluate_mutation_request(
        MutationRequest("session", "tool", repo, (Path("bad\x01name.py"),)),
        provider="Provider",
        identity="seat/one",
        uri="ws://hub",
        token=None,
        timeout=0.1,
    )
    assert not verdict.allowed
    assert verdict.reason_code == "GUARD_TARGET_INVALID"
    assert verdict.reason == "claim paths must be bounded repository-relative paths"


def test_a_worktree_without_case_evidence_uses_gits_ignorecase_setting(tmp_path: Path) -> None:
    """With no letter to toggle in the root or its entries, Git's core.ignorecase decides."""
    root = tmp_path / "4567"
    root.mkdir()
    (root / "123").write_text("x\n", encoding="utf-8")
    request = MutationRequest("session", "tool", root, (Path("123"),))
    (target,) = resolve_repository_targets(request, provider="Provider", runner=_runner(root))
    assert target.path_identity is not None
    assert target.path_identity.case_sensitive is True


class _SessionOnly(ClaimRequest):
    """A provider with a session but no tool invocation identifier."""

    session_id = "provider-session"


class _ToolOnly(ClaimRequest):
    """A provider with a tool invocation but no session identifier."""

    tool_use_id = "provider-call"


@pytest.mark.parametrize(
    ("provider", "missing"),
    [(_SessionOnly, "tool_use_id"), (_ToolOnly, "session_id")],
)
def test_incomplete_provider_cannot_enter_the_requester_pool(
    provider: Callable[[], ClaimRequest], missing: str
) -> None:
    """Incomplete request implementations must fail before allocating a query identity."""
    with pytest.raises(TypeError, match=missing):
        requester_name(provider(), "seat/one")


async def test_snapshot_refuses_a_batch_spanning_replaced_worktrees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unchanged display root and branch cannot unite two distinct Git worktrees."""
    repo = git_repo(tmp_path / "work")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    request = MutationRequest("session", "edit", repo, (Path("README.md"), Path("new.py")))
    async with running_hub() as (_, uri):
        with monkeypatch.context() as checkout:
            checkout.chdir(repo)
            assert (
                await run_git_claim(
                    uri=uri,
                    name="seat/one",
                    task_id="BATCH",
                    paths=["README.md", "new.py"],
                    auto_release_on="manual",
                )
                == 0
            )
        snapshot = await fetch_state_snapshot(
            uri=uri, requester="batch-reader", token=None, timeout=HANG_GUARD_SECONDS
        )
        original = resolve_repository_targets(request, provider="codex")
        assert decide_targets_from_snapshot(snapshot, identity="seat/one", targets=original).allowed
        repo.rename(tmp_path / "previous")
        git_repo(repo)
        replacement = resolve_repository_targets(request, provider="codex")
        assert original[0].root == replacement[0].root
        assert original[0].branch == replacement[0].branch
        assert original[0].path_identity != replacement[0].path_identity
        with pytest.raises(FileClaimGuardError, match="inconsistent worktree identity"):
            decide_targets_from_snapshot(
                snapshot, identity="seat/one", targets=(original[0], replacement[1])
            )


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("directory", "mutation target must be a file path"),
        ("unborn", "not inside a readable Git worktree"),
        ("split-root", "invalid worktree or branch context"),
        ("different-root", "target escapes the claimed Git worktree"),
    ],
)
async def test_invalid_git_context_records_a_bounded_denial(
    tmp_path: Path, case: str, reason: str
) -> None:
    """Record one invalid-target refusal through Git and a real authenticated hub."""
    repo = tmp_path / ("two\u2028lines" if case == "split-root" else "work")
    if case == "unborn":
        repo.mkdir()
        git_run(repo, "init", "-q")
    else:
        git_repo(repo)
    if case == "different-root":
        other = tmp_path / "other"
        other.mkdir()
        git_run(repo, "config", "core.worktree", other.as_posix())
    target = repo if case == "directory" else repo / "private-name.py"
    token = "file-guard-test"
    db = tmp_path / "journal.db"
    with EventStore(db) as store:
        hub = SynapseHub(
            hub_id="file-guard", authenticator=TokenAuthenticator([token]), journal=store
        )
        async with running_hub(hub) as (_, uri):
            verdict = await evaluate_mutation_request(
                MutationRequest("session", "edit", repo, (target,)),
                provider="codex",
                identity="seat/one",
                uri=uri,
                token=token,
                timeout=30.0,
            )
    assert not verdict.allowed
    assert verdict.reason_code == "GUARD_TARGET_INVALID"
    assert reason in verdict.reason
    with EventStore(db) as reopened:
        (record,) = [e.payload for e in reopened.read_all() if e.kind == EventKind.GUARD_DENIAL]
    assert record["reason_code"] == verdict.reason_code
    assert record["path_count"] == 0
    assert str(target) not in str(record)
    assert target.name not in str(record)


async def test_live_owner_scope_and_task_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify fresh state, legacy displays, owner checks and a paused lease through the hub."""
    repo = git_repo(tmp_path / "scope")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    path = Path("future") / "child" / "new.py"
    request = MutationRequest("session", "edit", repo, (path, repo / path))
    (target,) = resolve_repository_targets(request, provider="codex")
    assert target.relative_path == path.as_posix()

    async with running_hub() as (hub, uri):
        result = await run_git_claim(
            uri=uri, name="owner", task_id="EDIT", paths=[path.as_posix()], auto_release_on="manual"
        )
        assert result == 0
        snapshot = await fetch_state_snapshot(
            uri=uri, requester="lease-reader", token=None, timeout=HANG_GUARD_SECONDS
        )
        display = RepositoryTarget(target.root, target.branch, target.relative_path)
        assert decide_targets_from_snapshot(snapshot, identity="owner", targets=(display,)).allowed
        with pytest.raises(FileClaimGuardError, match="must be unique"):
            decide_targets_from_snapshot(snapshot, identity="owner", targets=(target, target))

        async def evaluate(identity: str) -> GuardVerdict:
            """Request a fresh live decision after each lease transition."""
            return await evaluate_mutation_request(
                request,
                provider="codex",
                identity=identity,
                uri=uri,
                token=None,
                timeout=HANG_GUARD_SECONDS,
            )

        assert (await evaluate("owner")).allowed
        other = await evaluate("other")
        assert not other.allowed and other.reason_code == "GUARD_OWNERSHIP_AMBIGUOUS"
        assert hub.state.update_task("owner", "EDIT", status="working")[0]
        assert hub.state.update_task("owner", "EDIT", status="input_required")[0]
        paused = await evaluate("owner")
        assert not paused.allowed and paused.reason_code == "GUARD_NOT_EDITABLE"
        assert denial_payload(paused.reason)["hookSpecificOutput"] == {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": paused.reason,
        }


@pytest.mark.parametrize("tool", ["apply_patch", "Bash"])
async def test_provider_cannot_query_with_an_unencodable_call_id(
    tmp_path: Path, tool: str, caplog: pytest.LogCaptureFixture
) -> None:
    """An invalid Unicode identifier must produce a bounded denial for both provider tools."""
    repo = git_repo(tmp_path / "provider")
    event = json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "session_id": "session",
            "tool_use_id": "private-\ud800",
            "cwd": str(repo),
            "tool_name": tool,
            "tool_input": {"command": "*** Begin Patch\n*** Update File: README.md\n*** End Patch"},
        }
    )
    async with running_hub() as (_, uri):
        verdict = await evaluate_hook_event(
            event, identity="owner", uri=uri, token="guard-test", timeout=HANG_GUARD_SECONDS
        )
    assert not verdict.allowed
    assert verdict.reason == "Claim requester identifiers must be valid UTF-8."
    assert "private-" not in caplog.text
