# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — pure native-session UUID and routing-name policy
"""Validate native-session identity inputs without importing an MCP transport."""

from __future__ import annotations

import re
from typing import Final
from uuid import UUID

NATIVE_SESSION_PRODUCERS: Final[dict[str, tuple[str, str]]] = {
    "grok": ("Grok", "GROK_SESSION_ID"),
    "claude": ("Claude Code", "CLAUDE_CODE_SESSION_ID"),
}
"""Supported clients, their display names and their own UUID environment keys."""

NATIVE_CLIENTS: Final[tuple[str, ...]] = tuple(NATIVE_SESSION_PRODUCERS)
"""Supported native-session producer choices, in their existing order."""

_PREFIX = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}/[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")


def native_session_uuid(vendor: str, raw: str, *, error_type: type[ValueError] = ValueError) -> str:
    """Validate a producer's UUID without normalising or echoing input.

    Parameters
    ----------
    vendor : str
        Supported native client whose refusal names its own producer variable.
    raw : str
        Untrimmed identifier supplied by that client.
    error_type : type[ValueError], default=ValueError
        Caller-owned refusal class, preserving MCP's released exception identity.

    Returns
    -------
    str
        The identical canonical, nonzero UUID string.

    Raises
    ------
    ValueError
        If the client or identifier is invalid, using ``error_type`` when supplied.
    """
    producer = NATIVE_SESSION_PRODUCERS.get(vendor)
    if producer is None:
        raise error_type("synapse mcp: unsupported native client")
    client, variable = producer
    refusal = f"synapse mcp: {client} must supply a canonical {variable}"
    try:
        identifier = UUID(raw)
    except ValueError as exc:
        raise error_type(refusal) from exc
    if str(identifier) != raw or identifier.int == 0:
        raise error_type(refusal)
    return raw


def validate_native_prefix(prefix: str, *, error_type: type[ValueError] = ValueError) -> None:
    """Require a bounded two-component route before configuring a native client.

    Parameters
    ----------
    prefix : str
        Project and client components separated by one slash.
    error_type : type[ValueError], default=ValueError
        Exception class exposed by the calling adapter.

    Raises
    ------
    ValueError
        When either component is invalid or exceeds 80 characters.
    """
    if _PREFIX.fullmatch(prefix) is None:
        raise error_type("synapse mcp: native client requires a bounded project/client prefix")


def native_session_name(
    prefix: str, identifier: str, *, error_type: type[ValueError] = ValueError
) -> str:
    """Append a validated UUID to a bounded explicit project/client prefix.

    Parameters
    ----------
    prefix : str
        Two-component routing prefix with at most 80 characters per component.
    identifier : str
        Full UUID already validated by :func:`native_session_uuid`.
    error_type : type[ValueError], default=ValueError
        Caller-owned refusal class for an unusable prefix.

    Returns
    -------
    str
        The unchanged prefix and identifier joined by one hyphen.

    Raises
    ------
    ValueError
        If the prefix is invalid, using ``error_type`` when supplied.
    """
    validate_native_prefix(prefix, error_type=error_type)
    return f"{prefix}-{identifier}"
