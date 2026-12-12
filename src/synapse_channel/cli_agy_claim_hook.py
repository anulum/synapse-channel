# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Antigravity CLI (agy) PreToolUse claim-hook CLI and recipe
"""Run the Antigravity CLI claim guard or print a mergeable ``hooks.json`` fragment.

The recipe targets Antigravity CLI's ``hooks.json`` store (user
``~/.gemini/config/hooks.json``, workspace ``.agents/hooks.json``, or plugin
``hooks/hooks.json``): each top-level key names a hook entry whose
``PreToolUse`` list holds matcher groups with ``command`` handlers and a
``timeout`` in seconds. On guard pass the runtime prints ``{"decision": "ask"}``
so Synapse defers to Antigravity CLI's normal permission flow rather than
auto-approving with ``"allow"``.
"""

from __future__ import annotations

import argparse
from typing import Any

from synapse_channel.agy_claim_guard import (
    agy_allow_payload,
    agy_denial_payload,
    evaluate_hook_event,
)
from synapse_channel.claim_state import fetch_state_snapshot
from synapse_channel.cli_claim_hook_common import (
    add_claim_hook_arguments,
    hook_timeout,
    render_hook_command,
    run_json_claim_hook_command,
)
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.file_claim_guard import GuardVerdict

AGY_HOOK_NAME = "synapse-claim-guard"
"""Top-level named hook entry rendered for Antigravity CLI ``hooks.json``."""

AGY_TOOL_MATCHER = "^(write_file|edit_file|run_command)$"
"""Anchored matcher for Antigravity CLI's file and shell mutation tools."""


def render_hook_config(
    *,
    identity: str,
    uri: str,
    ready_timeout: float,
    token_file: str | None,
    synapse_bin: str | None,
) -> dict[str, Any]:
    """Return a token-safe Antigravity CLI ``hooks.json`` fragment for ``PreToolUse``."""
    return {
        AGY_HOOK_NAME: {
            "PreToolUse": [
                {
                    "matcher": AGY_TOOL_MATCHER,
                    "hooks": [
                        {
                            "type": "command",
                            "command": render_hook_command(
                                command="agy-claim-hook",
                                identity=identity,
                                uri=uri,
                                ready_timeout=ready_timeout,
                                token_file=token_file,
                                synapse_bin=synapse_bin,
                            ),
                            "timeout": hook_timeout(ready_timeout),
                        }
                    ],
                }
            ]
        }
    }


async def _evaluate(
    raw: str,
    *,
    identity: str,
    uri: str,
    token: str | None,
    timeout: float,
) -> GuardVerdict:
    return await evaluate_hook_event(
        raw,
        identity=identity,
        uri=uri,
        token=token,
        timeout=timeout,
        state_fetcher=fetch_state_snapshot,
    )


def _cmd_agy_claim_hook(args: argparse.Namespace) -> int:
    return run_json_claim_hook_command(
        args,
        provider="Antigravity CLI",
        config_renderer=render_hook_config,
        evaluator=_evaluate,
        failure_reason="Synapse claim verification failed; Antigravity CLI mutation denied.",
        payload_renderer=agy_denial_payload,
        allow_payload_renderer=agy_allow_payload,
    )


def add_parser(subparsers: _SubParsers) -> None:
    """Register the nested ``adapters agy-claim-hook`` command."""
    parser = subparsers.add_parser(
        "agy-claim-hook",
        help="Guard Antigravity CLI file edits and run_command with live Synapse claims.",
    )
    add_claim_hook_arguments(parser)
    parser.set_defaults(func=_cmd_agy_claim_hook)
