# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — pure native-session identity contract
"""Exercise native identity policy and the hook's optional-package boundary."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.native_session_identity import (
    NATIVE_CLIENTS,
    native_session_name,
    native_session_uuid,
)

SESSION = "01a14c68-36c8-7100-9755-b2f7e673ad78"


@pytest.mark.parametrize("client", ["grok", "claude"])
def test_canonical_session_ids_are_preserved(client: str) -> None:
    """Accept the full producer UUID without normalising its representation."""
    assert native_session_uuid(client, SESSION) == SESSION


@pytest.mark.parametrize(
    "client,label,variable",
    [
        ("grok", "Grok", "GROK_SESSION_ID"),
        ("claude", "Claude Code", "CLAUDE_CODE_SESSION_ID"),
    ],
)
@pytest.mark.parametrize(
    "identifier",
    [
        "",
        "secret-not-a-uuid",
        "0" * 32,
        "00000000-0000-0000-0000-000000000000",
        SESSION.upper(),
        " " + SESSION,
        SESSION + " ",
        "{" + SESSION + "}",
    ],
)
def test_noncanonical_ids_use_the_producer_refusal(
    client: str, label: str, variable: str, identifier: str
) -> None:
    """Refuse malformed or normalisable input without including its contents."""
    with pytest.raises(ValueError) as failure:
        native_session_uuid(client, identifier)
    assert str(failure.value) == f"synapse mcp: {label} must supply a canonical {variable}"


def test_unsupported_producer_has_the_existing_refusal() -> None:
    """A different client's identifier cannot supply an unknown producer."""
    with pytest.raises(ValueError, match="^synapse mcp: unsupported native client$"):
        native_session_uuid("unknown", SESSION)


@pytest.mark.parametrize("prefix", ["PROJECT/worker", "a" * 80 + "/" + "b" * 80])
def test_derived_names_preserve_the_full_prefix_and_uuid(prefix: str) -> None:
    """Retain both maximum-length prefix components and the complete identifier."""
    assert native_session_name(prefix, SESSION) == f"{prefix}-{SESSION}"


@pytest.mark.parametrize(
    "prefix",
    [
        "plain",
        "P/with/slash",
        "P/../bad",
        "P/secret\n",
        "P/" + "a" * 81,
        "a" * 81 + "/worker",
        "/worker",
        "P/",
        "P/.worker",
    ],
)
def test_invalid_prefixes_keep_the_existing_refusal(prefix: str) -> None:
    """Reject unscoped, injected, traversal and oversized routing prefixes."""
    with pytest.raises(ValueError) as failure:
        native_session_name(prefix, SESSION)
    assert str(failure.value) == (
        "synapse mcp: native client requires a bounded project/client prefix"
    )


def test_hook_and_pure_identity_run_without_loading_mcp(tmp_path: Path) -> None:
    """Run the real hook denial path in a clean process without an MCP import."""
    program = """
import asyncio
import json
import sys
from synapse_channel.native_session_identity import native_session_name, native_session_uuid
from synapse_channel import cli_claude_claim_hook as hook
from synapse_channel.claude_claim_guard import evaluate_hook_event
identifier = native_session_uuid("claude", "01a14c68-36c8-7100-9755-b2f7e673ad78")
name = native_session_name("PROJECT/worker", identifier)
verdict = asyncio.run(evaluate_hook_event(
    "{}", identity=name, uri="ws://127.0.0.1:1", token=None, timeout=0.1
))
loaded = sorted(name for name in sys.modules if name == "mcp" or name.startswith("mcp.")
                or name == "synapse_channel.mcp" or name.startswith("synapse_channel.mcp."))
print(json.dumps({
    "identity": name,
    "allowed": verdict.allowed,
    "hook_adapter_loaded": hook.__name__ == "synapse_channel.cli_claude_claim_hook",
    "optional_modules": loaded,
}))
"""
    result = subprocess.run(
        [sys.executable, "-c", program],
        cwd=tmp_path,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "identity": f"PROJECT/worker-{SESSION}",
        "allowed": False,
        "hook_adapter_loaded": True,
        "optional_modules": [],
    }


def test_native_client_choices_keep_the_public_help_order() -> None:
    """Keep the native client choices in the order displayed by the MCP CLI."""
    assert NATIVE_CLIENTS == ("grok", "claude")


def test_malformed_uuid_keeps_its_cause_in_the_pure_api_and_mcp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preserve the parser exception for callers inspecting a malformed native UUID."""
    from synapse_channel.mcp.native_session import NativeSessionError, native_stdio_session

    with pytest.raises(ValueError) as pure:
        native_session_uuid("claude", "malformed")
    assert type(pure.value.__cause__) is ValueError
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "malformed")
    with ExitStack() as cleanup, pytest.raises(NativeSessionError) as wrapped:
        cleanup.enter_context(native_stdio_session("P/claude", (), "claude"))
    assert type(wrapped.value.__cause__) is ValueError
