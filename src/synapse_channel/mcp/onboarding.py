# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — identity-safe MCP bridge onboarding
"""Resolve an MCP bridge identity without trusting stray ambient state."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from synapse_channel.core.identifiers import is_valid_sender


@dataclass(frozen=True)
class McpIdentityResolution:
    """Resolved MCP bridge identity and any operator-visible safety note.

    Attributes
    ----------
    name : str
        Exact hub identity the bridge registers under.
    project : str
        Bare project namespace containing ``name``.
    source : str
        Resolution source: ``"flag"``, ``"env"``, or ``"cwd"``.
    note : str, default=""
        Non-fatal note explaining ignored ambient identity state.
    """

    name: str
    project: str
    source: str
    note: str = ""


def resolve_mcp_identity(
    explicit_name: str | None,
    *,
    env: Mapping[str, str] | None = None,
    cwd_basename: str | None = None,
    home_basename: str | None = None,
) -> McpIdentityResolution:
    """Return the exact bridge identity using the safe ``syn`` precedence.

    An explicit ``--name`` always wins. Without it, an agreeing
    ``SYN_PROJECT``/``SYN_IDENTITY`` pair supplies the exact identity; a project
    alone or the git/CWD project fallback becomes ``<project>/mcp``. A stray
    ambient identity is ignored visibly, and an implausible home/system fallback
    is refused instead of registering a shared accidental name.

    Parameters
    ----------
    explicit_name : str | None
        Value supplied through ``synapse mcp --name``.
    env : Mapping[str, str] | None, default=None
        Environment used for identity resolution. Defaults to ``os.environ``.
    cwd_basename : str | None, default=None
        Git-toplevel/CWD basename. Resolved lazily when omitted.
    home_basename : str | None, default=None
        Home-directory basename used to reject an accidental home identity.

    Returns
    -------
    McpIdentityResolution
        Exact bridge name, project, source, and optional safety note.

    Raises
    ------
    ValueError
        If an explicit name is blank or the fallback project is implausible.
    """
    values = os.environ if env is None else env
    if explicit_name is not None:
        name = explicit_name.strip()
        if not name:
            raise ValueError("synapse mcp: --name must not be blank")
        ambient = values.get("SYN_IDENTITY", "").strip()
        note = ""
        if ambient and ambient != name:
            note = f"explicit --name overrides ambient SYN_IDENTITY={ambient}"
        return McpIdentityResolution(
            name=name,
            project=name.split("/", 1)[0],
            source="flag",
            note=note,
        )

    # Lazy import avoids a parser-registration cycle: ergonomics imports the
    # top-level CLI, which imports this MCP command module during parser assembly.
    from synapse_channel import ergonomics

    resolved = ergonomics.resolve_identity(
        env=values,
        cwd_basename=(ergonomics.cwd_basename() if cwd_basename is None else cwd_basename),
        home_basename=(
            Path(values.get("HOME", str(Path.home()))).name
            if home_basename is None
            else home_basename
        ),
    )
    if not resolved.plausible:
        raise ValueError(
            "synapse mcp: cannot derive a safe project identity here; pass "
            "--name <project>/<client> or set an agreeing SYN_PROJECT and SYN_IDENTITY"
        )
    name = resolved.identity if resolved.identity != resolved.project else f"{resolved.project}/mcp"
    note = ""
    if resolved.ignored_ambient:
        note = (
            f"ignored ambient SYN_IDENTITY={resolved.ignored_ambient} because no agreeing "
            f"SYN_PROJECT opted into it; using {name}"
        )
    return McpIdentityResolution(
        name=name,
        project=resolved.project,
        source=resolved.source,
        note=note,
    )


_NAME_SUFFIX = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")


def suffixed_seat_identity(
    identity: McpIdentityResolution,
    suffix: str,
    *,
    env: Mapping[str, str] | None = None,
) -> McpIdentityResolution:
    """Return ``<SYN_IDENTITY>-<suffix>`` for a bridge named from the seat environment.

    A client that forwards the seat's ``SYN_PROJECT`` and ``SYN_IDENTITY`` but no
    session UUID of its own (Codex, through ``env_vars``) can still give each seat
    its own bridge name. The suffix keeps the bridge apart from the seat's own
    name, which short-lived commands of the same seat register.

    Parameters
    ----------
    identity : McpIdentityResolution
        The resolution ``resolve_mcp_identity`` returned without ``--name``.
    suffix : str
        One to 32 lowercase ASCII letters, digits or ``-``, starting with a
        letter or digit.
    env : Mapping[str, str] | None, default=None
        Environment the identity was resolved from. Defaults to ``os.environ``.

    Returns
    -------
    McpIdentityResolution
        The same resolution with the suffixed name and a note naming it.

    Raises
    ------
    ValueError
        If the suffix is malformed, if the name did not come from an agreeing
        ``SYN_PROJECT``/``SYN_IDENTITY`` pair, or if the result is not a valid
        hub identity.
    """
    values = os.environ if env is None else env
    if _NAME_SUFFIX.fullmatch(suffix) is None:
        raise ValueError("synapse mcp: --name-suffix must be 1-32 lowercase letters, digits or '-'")
    seat = values.get("SYN_IDENTITY", "").strip()
    if identity.source != "env" or not seat or identity.name != seat:
        raise ValueError(
            "synapse mcp: --name-suffix requires an agreeing SYN_PROJECT and SYN_IDENTITY"
        )
    name = f"{seat}-{suffix}"
    if not is_valid_sender(name):
        raise ValueError("synapse mcp: the suffixed name is not a valid hub identity")
    return replace(identity, name=name, note=f"name derived from SYN_IDENTITY with suffix {suffix}")
