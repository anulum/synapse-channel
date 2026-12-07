# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — which vendor account an allowance reader is signed in to
"""Reduce a reader's signed-in vendor account to a keyed fingerprint.

Only stable, non-secret identifiers are read, from the configuration scope
the reader actually uses: ``CLAUDE_CONFIG_DIR`` for Claude Code and the
inherited environment (such as ``CODEX_HOME``) for the Codex app-server.
Token files are never opened. The identifiers stay in memory and are
returned only as an HMAC under the owner's fingerprint key.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Final

from synapse_channel.core.allowance_fingerprint import FingerprintReason, account_fingerprint
from synapse_channel.core.allowance_snapshot import VENDORS, Reader
from synapse_channel.core.protocol import loads_document
from synapse_channel.participants.allowance_read import AllowanceReadError, read_codex_account

CLAUDE_CONFIG_LIMIT: Final = 16 * 1_048_576
"""Largest Claude Code global configuration file that is read."""

_UUID: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

AccountReader = Callable[[], Awaitable[dict[str, object]]]


def claude_config_path(environ: Mapping[str, str]) -> Path:
    """Return the Claude Code global configuration file for this environment."""
    directory = environ.get("CLAUDE_CONFIG_DIR")
    if directory:
        return Path(directory) / ".claude.json"
    return Path.home() / ".claude.json"


def _uuid(value: object) -> str | None:
    """Return a canonical lowercase UUID or nothing."""
    if not isinstance(value, str):
        return None
    lowered = value.lower()
    return lowered if _UUID.fullmatch(lowered) else None


def claude_identity(path: Path) -> tuple[str, ...] | None:
    """Read the signed-in account and organisation UUIDs from Claude Code's configuration."""
    try:
        with path.open("rb") as source:
            data = source.read(CLAUDE_CONFIG_LIMIT + 1)
    except OSError:
        return None
    if len(data) > CLAUDE_CONFIG_LIMIT:
        return None
    try:
        document = loads_document(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    account = document.get("oauthAccount") if isinstance(document, dict) else None
    if not isinstance(account, dict):
        return None
    account_id = _uuid(account.get("accountUuid"))
    if account_id is None:
        return None
    organisation = _uuid(account.get("organizationUuid"))
    return ("account:" + account_id, "organization:" + (organisation or "none"))


def codex_identity(
    result: Mapping[str, object],
) -> tuple[tuple[str, ...] | None, FingerprintReason]:
    """Reduce an ``account/read`` result to identity parts, or say why there are none."""
    account = result.get("account")
    if not isinstance(account, dict):
        return None, "identity_unavailable"
    if account.get("type") != "chatgpt":
        return None, "identity_unsupported"
    email = account.get("email")
    if not isinstance(email, str) or "@" not in email or len(email) > 320:
        return None, "identity_unavailable"
    workspace = account.get("workspaceName")
    workspace_text = workspace if isinstance(workspace, str) and workspace else "none"
    parts = ("type:chatgpt", "email:" + email.strip().casefold(), "workspace:" + workspace_text)
    return parts, "identity_unavailable"


async def reader_identity(
    reader: Reader,
    *,
    environ: Mapping[str, str],
    timeout: float,
    codex_account: AccountReader = read_codex_account,
) -> tuple[tuple[str, ...] | None, FingerprintReason]:
    """Return the identity parts of the account a reader uses, or the reason there are none."""
    if reader in {"claude-statusline", "claude-stream"}:
        identity = claude_identity(claude_config_path(environ))
        return identity, "identity_unavailable"
    if reader == "codex":
        try:
            async with asyncio.timeout(timeout):
                result = await codex_account()
        except (AllowanceReadError, OSError, TimeoutError, ValueError):
            return None, "identity_unavailable"
        return codex_identity(result)
    return None, "identity_unsupported"


async def sign_in_fingerprint(
    reader: Reader,
    key: bytes | None,
    *,
    environ: Mapping[str, str] | None = None,
    timeout: float,
    codex_account: AccountReader = read_codex_account,
) -> tuple[str | None, FingerprintReason | None]:
    """Return a reading's fingerprint, or no fingerprint and its stable reason.

    Without an owner key, no vendor identity is read at all.
    """
    if key is None:
        return None, "no_fingerprint_key"
    identity, reason = await reader_identity(
        reader,
        environ=os.environ if environ is None else environ,
        timeout=timeout,
        codex_account=codex_account,
    )
    if identity is None:
        return None, reason
    return account_fingerprint(key, VENDORS[reader], identity), None
