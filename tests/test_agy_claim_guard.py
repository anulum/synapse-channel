# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Antigravity CLI (agy) live-claim guard regressions

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.agy_claim_guard import (
    AgyClaimGuardError,
    agy_allow_payload,
    agy_denial_payload,
    evaluate_hook_event,
    parse_hook_request,
)
from synapse_channel.file_claim_guard import MutationRequest
from synapse_channel.shell_claim_guard import ShellRequest


def _event(
    root: Path,
    path: Path | None = None,
    *,
    tool: str = "edit_file",
    command_line: str = "pytest -q",
) -> str:
    if tool == "run_command":
        args: dict[str, Any] = {
            "CommandLine": command_line,
            "WaitMsBeforeAsync": 5000,
            "toolSummary": "Run tests",
        }
    elif tool == "edit_file":
        args = {"Path": str(path), "Target": "a", "Replacement": "b"}
    else:
        args = {"Path": str(path), "Content": "b\n", "Append": False}
    return json.dumps(
        {
            "conversationId": "conv-1",
            "workspacePaths": [str(root)],
            "cwd": str(root),
            "hookEventName": "PreToolUse",
            "toolCall": {
                "id": "toolu_01",
                "name": tool,
                "args": args,
            },
        }
    )


def _runner(root: Path, branch: str = "main") -> Callable[[list[str]], str]:
    """Stub git: rev-parse, optional core.ignorecase probe, then ls-files."""

    def run(args: list[str]) -> str:
        if args[-4:] == ["rev-parse", "--show-toplevel", "--abbrev-ref", "HEAD"]:
            return f"{root}\n{branch}"
        if "core.ignorecase" in args:
            return "false"
        assert args[-3:] == ["ls-files", "-z", "--cached"]
        return ""

    return run


def _claim(
    root: Path,
    *,
    owner: str = "seat/one",
    paths: list[str] | None = None,
    branch: str = "main",
    status: str = "claimed",
) -> dict[str, Any]:
    return {
        "task_id": "TASK",
        "owner": owner,
        "status": status,
        "worktree": str(root),
        "paths": ["src"] if paths is None else paths,
        "git": {"branch": branch, "base": "main", "auto_release_on": "manual"},
    }


def test_parse_hook_request_accepts_edit_file(tmp_path: Path) -> None:
    request = parse_hook_request(_event(tmp_path, tmp_path / "src" / "a.py", tool="edit_file"))
    assert isinstance(request, MutationRequest)
    assert request.session_id == "conv-1"
    assert request.tool_use_id == "toolu_01"
    assert request.cwd == tmp_path
    assert request.file_paths == (tmp_path / "src" / "a.py",)
    assert request.allow_semantic_source is True


def test_parse_hook_request_accepts_write_file(tmp_path: Path) -> None:
    request = parse_hook_request(_event(tmp_path, tmp_path / "src" / "a.py", tool="write_file"))
    assert isinstance(request, MutationRequest)
    assert request.file_paths == (tmp_path / "src" / "a.py",)
    assert request.allow_semantic_source is False


def test_parse_hook_request_accepts_run_command_and_discards_command_line(tmp_path: Path) -> None:
    request = parse_hook_request(_event(tmp_path, tool="run_command", command_line="rm -rf /tmp/x"))
    assert isinstance(request, ShellRequest)
    assert request.session_id == "conv-1"
    assert request.tool_use_id == "toolu_01"
    assert request.cwd == tmp_path
    assert not hasattr(request, "command")


def test_parse_hook_request_rejects_non_pre_tool_use_event(tmp_path: Path) -> None:
    payload = json.loads(_event(tmp_path, tmp_path / "src" / "a.py"))
    payload["hookEventName"] = "PostToolUse"
    with pytest.raises(AgyClaimGuardError, match="only PreToolUse"):
        parse_hook_request(json.dumps(payload))


def test_parse_hook_request_rejects_unsupported_and_foreign_tools(tmp_path: Path) -> None:
    for tool in ("read_file", "Edit", "Write", "replace", "run_shell_command", "Bash"):
        with pytest.raises(AgyClaimGuardError, match="only write_file, edit_file, or run_command"):
            parse_hook_request(_event(tmp_path, tmp_path / "src" / "a.py", tool=tool))


def test_parse_hook_request_rejects_missing_path_and_command_line(tmp_path: Path) -> None:
    file_payload = json.loads(_event(tmp_path, tmp_path / "src" / "a.py", tool="edit_file"))
    file_payload["toolCall"]["args"] = {"Target": "a", "Replacement": "b"}
    with pytest.raises(AgyClaimGuardError, match=r"toolCall\.args\.Path"):
        parse_hook_request(json.dumps(file_payload))

    shell_payload = json.loads(_event(tmp_path, tool="run_command"))
    shell_payload["toolCall"]["args"] = {"toolSummary": "Missing command"}
    with pytest.raises(AgyClaimGuardError, match=r"toolCall\.args\.CommandLine"):
        parse_hook_request(json.dumps(shell_payload))


def test_parse_hook_request_rejects_missing_ids_and_relative_cwd(tmp_path: Path) -> None:
    no_conv = json.loads(_event(tmp_path, tmp_path / "src" / "a.py"))
    del no_conv["conversationId"]
    with pytest.raises(AgyClaimGuardError, match=r"input\.conversationId"):
        parse_hook_request(json.dumps(no_conv))

    no_id = json.loads(_event(tmp_path, tmp_path / "src" / "a.py"))
    del no_id["toolCall"]["id"]
    with pytest.raises(AgyClaimGuardError, match=r"toolCall\.id"):
        parse_hook_request(json.dumps(no_id))

    rel_cwd = json.loads(_event(tmp_path, tmp_path / "src" / "a.py"))
    rel_cwd["cwd"] = "relative/path"
    with pytest.raises(AgyClaimGuardError, match="cwd must be absolute"):
        parse_hook_request(json.dumps(rel_cwd))


@pytest.mark.parametrize(
    ("tool", "section", "key", "blank_value", "pattern"),
    [
        ("edit_file", "args", "Path", "   ", r"toolCall\.args\.Path"),
        ("write_file", "args", "Path", "\t\n ", r"toolCall\.args\.Path"),
        ("run_command", "args", "CommandLine", "   ", r"toolCall\.args\.CommandLine"),
        ("edit_file", "root", "conversationId", "   ", r"input\.conversationId"),
        ("edit_file", "toolCall", "id", "  \t ", r"toolCall\.id"),
        ("edit_file", "root", "cwd", "   ", r"input\.cwd"),
    ],
)
def test_parse_hook_request_rejects_whitespace_only_required_fields(
    tmp_path: Path,
    tool: str,
    section: str,
    key: str,
    blank_value: str,
    pattern: str,
) -> None:
    payload = json.loads(_event(tmp_path, tmp_path / "src" / "a.py", tool=tool))
    if section == "root":
        payload[key] = blank_value
    elif section == "toolCall":
        payload["toolCall"][key] = blank_value
    else:
        payload["toolCall"]["args"][key] = blank_value
    with pytest.raises(AgyClaimGuardError, match=pattern):
        parse_hook_request(json.dumps(payload))


def test_parse_hook_request_rejects_invalid_json_and_malformed_shapes() -> None:
    with pytest.raises(AgyClaimGuardError, match="not valid JSON"):
        parse_hook_request("{not-json")

    payloads: tuple[object, ...] = (
        [],
        {"hookEventName": "PreToolUse"},
        {"hookEventName": "PreToolUse", "toolCall": "not-a-dict"},
        {
            "hookEventName": "PreToolUse",
            "cwd": "/repo",
            "conversationId": "conv-1",
            "toolCall": {"id": "t1", "name": "edit_file", "args": None},
        },
    )
    for payload in payloads:
        with pytest.raises(AgyClaimGuardError):
            parse_hook_request(json.dumps(payload))


@pytest.mark.asyncio
async def test_evaluate_hook_event_allows_live_covering_claim(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()

    async def snapshot(**_kwargs: object) -> dict[str, Any]:
        return {"active_claims": [_claim(tmp_path)]}

    verdict = await evaluate_hook_event(
        _event(tmp_path, tmp_path / "src" / "module.py"),
        identity="seat/one",
        uri="ws://hub",
        token=None,
        timeout=0.1,
        state_fetcher=snapshot,
        git_runner=_runner(tmp_path),
    )
    assert verdict.allowed


@pytest.mark.asyncio
async def test_evaluate_hook_event_denies_unclaimed_file_and_wrong_owner(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()

    async def empty_snapshot(**_kwargs: object) -> dict[str, Any]:
        return {"active_claims": []}

    denied = await evaluate_hook_event(
        _event(tmp_path, tmp_path / "src" / "module.py"),
        identity="seat/one",
        uri="ws://hub",
        token=None,
        timeout=0.1,
        state_fetcher=empty_snapshot,
        git_runner=_runner(tmp_path),
    )
    assert not denied.allowed
    assert "claim" in denied.reason.lower()

    async def other_owner(**_kwargs: object) -> dict[str, Any]:
        return {"active_claims": [_claim(tmp_path, owner="seat/two")]}

    wrong = await evaluate_hook_event(
        _event(tmp_path, tmp_path / "src" / "module.py"),
        identity="seat/one",
        uri="ws://hub",
        token=None,
        timeout=0.1,
        state_fetcher=other_owner,
        git_runner=_runner(tmp_path),
    )
    assert not wrong.allowed
    assert "ambiguous" in wrong.reason


@pytest.mark.asyncio
async def test_evaluate_hook_event_denies_malformed_input_before_query() -> None:
    async def must_not_run(**_kwargs: object) -> dict[str, Any]:
        raise AssertionError("malformed input must not query the hub")

    verdict = await evaluate_hook_event(
        "not-json",
        identity="seat/one",
        uri="ws://hub",
        token=None,
        timeout=0.1,
        state_fetcher=must_not_run,
    )
    assert not verdict.allowed
    assert "not valid JSON" in verdict.reason


def test_agy_allow_and_denial_payloads_use_native_decision_shapes() -> None:
    """Pass emits ``ask`` (never auto-approving ``allow``); deny emits ``deny``/``reason``."""
    assert agy_allow_payload() == {"decision": "ask"}
    assert agy_denial_payload("claim required") == {
        "decision": "deny",
        "reason": "claim required",
    }
