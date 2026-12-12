# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Codex mutation claim-hook CLI and recipe
"""Run the Codex claim guard or print a mergeable ``hooks.json`` fragment."""

from __future__ import annotations

import argparse
from typing import Any

from synapse_channel.claim_state import fetch_state_snapshot
from synapse_channel.cli_claim_hook_common import (
    add_claim_hook_arguments,
    render_json_hook_config,
    run_json_claim_hook_command,
)
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.codex_claim_guard import evaluate_hook_event
from synapse_channel.file_claim_guard import GuardVerdict


def render_hook_config(
    *,
    identity: str,
    uri: str,
    ready_timeout: float,
    token_file: str | None,
    synapse_bin: str | None,
) -> dict[str, Any]:
    """Return a token-safe Codex ``hooks.json`` fragment for file edits and Bash."""
    return render_json_hook_config(
        command="codex-claim-hook",
        event="PreToolUse",
        matcher="Edit|Write|Bash",
        identity=identity,
        uri=uri,
        ready_timeout=ready_timeout,
        token_file=token_file,
        synapse_bin=synapse_bin,
        status_message="Verifying Synapse file claims",
    )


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


def _cmd_codex_claim_hook(args: argparse.Namespace) -> int:
    return run_json_claim_hook_command(
        args,
        provider="Codex",
        config_renderer=render_hook_config,
        evaluator=_evaluate,
        failure_reason="Synapse claim verification failed; Codex mutation denied.",
    )


def add_parser(subparsers: _SubParsers) -> None:
    """Register the nested ``adapters codex-claim-hook`` command."""
    parser = subparsers.add_parser(
        "codex-claim-hook",
        help="Guard Codex apply_patch and Bash calls with live Synapse claims.",
    )
    add_claim_hook_arguments(parser)
    parser.set_defaults(func=_cmd_codex_claim_hook)
