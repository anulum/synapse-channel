# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — fail-closed Antigravity CLI (agy) PreToolUse claim guard
"""Adapt Antigravity CLI (``agy``) ``PreToolUse`` events to live Synapse claims.

The hook contract below follows Antigravity CLI's built-in ``hooks.json``
reference (``agy-customizations/docs/hooks.md``, installed ``agy`` 1.5.17):

- The hook receives one camelCase JSON object on stdin:
  ``{"conversationId": …, "cwd": …, "hookEventName": "PreToolUse",
  "toolCall": {"id": …, "name": …, "args": …}}``.
- Covered mutation tools are ``"write_file"`` (``args.Path``), ``"edit_file"``
  (``args.Path``), and ``"run_command"`` (``args.CommandLine``).
- ``PreToolUse`` requires a ``"decision"`` field on stdout (``"allow"``,
  ``"deny"``, ``"ask"``, or ``"force_ask"``). When the Synapse claim check
  succeeds, this guard emits ``{"decision": "ask"}`` to defer to Antigravity
  CLI's ordinary permission flow — never ``"allow"``, which would auto-approve
  the tool call.
- Every denial or handled failure emits ``{"decision": "deny", "reason": …}``
  on exit zero.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from synapse_channel.claim_state import fetch_state_snapshot
from synapse_channel.core.protocol import loads_document
from synapse_channel.file_claim_guard import (
    FileClaimGuardError,
    GuardVerdict,
    MutationRequest,
    StateFetcher,
)
from synapse_channel.git.gitclaim import GitRunner, _default_git_runner
from synapse_channel.shell_claim_guard import (
    ProviderClaimRequest,
    ShellRequest,
    evaluate_provider_request,
)

SUPPORTED_TOOLS = frozenset({"write_file", "edit_file", "run_command"})
"""Antigravity CLI file-mutation and shell tools covered by this guard."""


class AgyClaimGuardError(FileClaimGuardError):
    """Antigravity CLI hook input is malformed or outside the guarded surface."""

    code = "agy_claim_guard"


def _required_string(data: Mapping[str, Any], key: str, *, location: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise AgyClaimGuardError(
            f"Antigravity CLI hook input needs a non-empty {location}.{key} string."
        )
    return value.strip()


def parse_hook_request(raw: str) -> ProviderClaimRequest:
    """Parse and validate one Antigravity CLI ``PreToolUse`` mutation event."""
    try:
        decoded = loads_document(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise AgyClaimGuardError("Antigravity CLI hook input is not valid JSON.") from exc
    if not isinstance(decoded, dict):
        raise AgyClaimGuardError("Antigravity CLI hook input must be a JSON object.")
    if _required_string(decoded, "hookEventName", location="input") != "PreToolUse":
        raise AgyClaimGuardError("Antigravity CLI claim guard accepts only PreToolUse events.")
    tool_call = decoded.get("toolCall")
    if not isinstance(tool_call, dict):
        raise AgyClaimGuardError("Antigravity CLI hook input needs a toolCall object.")
    tool_use_id = _required_string(tool_call, "id", location="toolCall")
    tool_name = _required_string(tool_call, "name", location="toolCall")
    if tool_name not in SUPPORTED_TOOLS:
        raise AgyClaimGuardError(
            "Antigravity CLI claim guard accepts only write_file, edit_file, or run_command calls."
        )
    tool_args = tool_call.get("args")
    if not isinstance(tool_args, dict):
        raise AgyClaimGuardError("Antigravity CLI hook input needs a toolCall.args object.")
    cwd = Path(_required_string(decoded, "cwd", location="input"))
    if not cwd.is_absolute():
        raise AgyClaimGuardError("Antigravity CLI hook cwd must be absolute.")
    session_id = _required_string(decoded, "conversationId", location="input")
    if tool_name == "run_command":
        _required_string(tool_args, "CommandLine", location="toolCall.args")
        return ShellRequest(session_id=session_id, tool_use_id=tool_use_id, cwd=cwd)
    return MutationRequest(
        session_id=session_id,
        tool_use_id=tool_use_id,
        cwd=cwd,
        file_paths=(Path(_required_string(tool_args, "Path", location="toolCall.args")),),
        allow_semantic_source=tool_name == "edit_file",
    )


async def evaluate_hook_event(
    raw: str,
    *,
    identity: str,
    uri: str,
    token: str | None,
    timeout: float,
    state_fetcher: StateFetcher = fetch_state_snapshot,
    git_runner: GitRunner = _default_git_runner,
) -> GuardVerdict:
    """Evaluate one raw Antigravity CLI event against the authoritative live claims."""
    try:
        request = parse_hook_request(raw)
    except AgyClaimGuardError as exc:
        return GuardVerdict(False, str(exc))
    return await evaluate_provider_request(
        request,
        provider="Antigravity CLI",
        identity=identity,
        uri=uri,
        token=token,
        timeout=timeout,
        state_fetcher=state_fetcher,
        git_runner=git_runner,
    )


def agy_allow_payload() -> dict[str, Any]:
    """Return ``{"decision": "ask"}`` to defer to Antigravity CLI's ordinary permission flow."""
    return {"decision": "ask"}


def agy_denial_payload(reason: str) -> dict[str, Any]:
    """Return the top-level ``decision``/``reason`` denial Antigravity CLI blocks on."""
    return {"decision": "deny", "reason": reason}
