# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner-local MCP guardrail tool
"""Expose rule-only guardrail checks to the local MCP client."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from time import time_ns
from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from synapse_channel.core.guardrail_record import GuardrailRecordError, parse_guardrail_task
from synapse_channel.core.secret_files import SecretFileError
from synapse_channel.guardrail_policy_file import load_guardrail_policy_file
from synapse_channel.guardrail_record_client import verdict_record
from synapse_channel.guardrail_text import MAX_INPUT_BYTES, GuardrailError
from synapse_channel.guardrails import evaluate

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from synapse_channel.mcp.bridge import SynapseHubBridge


def register_guardrail_tool(server: MCPServer, bridge: SynapseHubBridge) -> None:
    """Register one local tool. The authenticated HTTP face has no file input."""

    @server.tool()
    async def synapse_guardrail_check(
        policy: Annotated[
            str, Field(max_length=4096, description="Path to an owner-only guardrail policy.")
        ],
        text: Annotated[
            str, Field(max_length=MAX_INPUT_BYTES, description="Text to check against the policy.")
        ],
        record: Annotated[
            bool, Field(description="Ask the hub to record the content-free verdict.")
        ] = False,
        task_id: Annotated[
            str | None, Field(description="Exact task ID for a recorded verdict.")
        ] = None,
    ) -> str:
        """Check text without sending it to an external model or retaining it in the hub."""
        try:
            task = parse_guardrail_task(task_id)
            if task is not None and not record:
                raise GuardrailRecordError("task_id needs a recorded verdict")
            rules = load_guardrail_policy_file(Path(policy))
            verdict = await asyncio.to_thread(
                evaluate, rules, text, evaluated_at_ms=time_ns() // 1_000_000
            )
            response = verdict.to_payload()
            if record:
                response["recorded"] = await bridge.record_guardrail(verdict_record(verdict), task)
            return json.dumps(response)
        except (GuardrailError, GuardrailRecordError, SecretFileError, OSError, UnicodeError):
            return json.dumps({"error": "guardrail check could not validate its inputs"})
