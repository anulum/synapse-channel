# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded signed registry schema
"""Validate registry data without starting or installing any executable."""

from __future__ import annotations

import base64
import binascii
import re

from synapse_channel.core.aef_canonical import IJSON_MAX_INTEGER

_IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}")
_SHA256 = re.compile(r"sha256:[0-9a-f]{64}")
_ENTRY_FIELDS = frozenset(
    {
        "name",
        "publisher",
        "summary",
        "source",
        "command_sha256",
        "cwd_policy",
        "env",
        "inherit_env",
        "parameters",
        "tools",
        "default_allowed",
    }
)


def object_fields(
    value: object,
    required: set[str] | frozenset[str],
    optional: set[str] | frozenset[str] = frozenset(),
) -> dict[str, object]:
    """Require an exact JSON object.

    Parameters
    ----------
    value : object
        Candidate JSON object.
    required : set[str] | frozenset[str]
        Required field names.
    optional : set[str] | frozenset[str], default=frozenset()
        Additional permitted names.

    Returns
    -------
    dict[str, object]
        Validated mapping copy.

    Raises
    ------
    ValueError
        Invalid object type, unknown or missing fields.
    """
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError("registry object required")
    if not required <= value.keys() or value.keys() - required - optional:
        raise ValueError("registry object fields are invalid")
    return {key: item for key, item in value.items()}


def text(value: object, *, identifier: bool = False) -> str:
    """Require bounded printable registry text.

    Parameters
    ----------
    value : object
        Candidate string.
    identifier : bool, default=False
        Require the bounded public identifier alphabet.

    Returns
    -------
    str
        Validated text.

    Raises
    ------
    ValueError
        Invalid type, length, control character or identifier.
    """
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise ValueError("registry text is invalid")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("registry text contains controls")
    if identifier and _IDENTIFIER.fullmatch(value) is None:
        raise ValueError("registry identifier is invalid")
    return value


def sequence(value: object, *, limit: int = 256) -> list[object]:
    """Require a bounded JSON array.

    Parameters
    ----------
    value : object
        Candidate array.
    limit : int, default=256
        Maximum number of elements.

    Returns
    -------
    list[object]
        Shallow array copy.

    Raises
    ------
    ValueError
        Invalid type or size.
    """
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError("registry array is invalid")
    return list(value)


def digest(value: object) -> str:
    """Require a complete versioned SHA-256 digest.

    Parameters
    ----------
    value : object
        Candidate digest with the sha256 prefix.

    Returns
    -------
    str
        Validated digest with its algorithm prefix.

    Raises
    ------
    ValueError
        Invalid digest type, length or alphabet.
    """
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError("registry SHA-256 is invalid")
    return value


def _source(value: object) -> None:
    source = object_fields(value, {"kind", "package", "version", "integrity", "launch"})
    kind = source["kind"]
    if kind not in ("npm", "pypi", "binary"):
        raise ValueError("registry source kind is unsupported")
    text(source["package"])
    version = text(source["version"])
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)+(?:[-+][A-Za-z0-9.-]+)?", version) is None:
        raise ValueError("registry source version must be pinned")
    integrity = text(source["integrity"])
    if kind == "npm":
        if not integrity.startswith("sha512-"):
            raise ValueError("registry npm integrity requires SHA-512")
        try:
            raw = base64.b64decode(integrity[7:], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("registry npm integrity is invalid") from exc
        if len(raw) != 64 or base64.b64encode(raw).decode("ascii") != integrity[7:]:
            raise ValueError("registry npm integrity is invalid")
    else:
        if not integrity.startswith("sha256:"):
            raise ValueError("registry source integrity requires SHA-256")
        digest(integrity)
    launch = sequence(source["launch"], limit=32)
    if not launch:
        raise ValueError("registry launch vector is empty")
    for arg in launch:
        text(arg)


def _tools(value: object) -> dict[str, str]:
    tools: dict[str, str] = {}
    for raw in sequence(value):
        tool = object_fields(raw, {"name", "descriptor_sha256", "risk"})
        name = text(tool["name"], identifier=True)
        digest(tool["descriptor_sha256"])
        risk = text(tool["risk"])
        if risk not in ("read", "write", "network") or name in tools:
            raise ValueError("registry tool risk or name is invalid")
        tools[name] = risk
    return tools


def _parameters(value: object) -> None:
    seen: set[str] = set()
    for raw in sequence(value, limit=32):
        parameter = object_fields(raw, {"name", "kind", "arg", "required"})
        name = text(parameter["name"], identifier=True)
        if name in seen or parameter["kind"] != "absolute-dir":
            raise ValueError("registry parameter is invalid")
        if parameter["arg"] != "{" + name + "}" or type(parameter["required"]) is not bool:
            raise ValueError("registry parameter binding is invalid")
        seen.add(name)


def validate_entry(value: object) -> dict[str, object]:
    """Validate one complete data-only registry entry.

    Parameters
    ----------
    value : object
        Candidate entry with package, launch and tool data.

    Returns
    -------
    dict[str, object]
        Validated entry; nothing is installed or executed.

    Raises
    ------
    ValueError
        Invalid fields, pins, defaults, risk or credential references.
    """
    entry = object_fields(value, _ENTRY_FIELDS, {"notes"})
    text(entry["name"], identifier=True)
    text(entry["publisher"])
    text(entry["summary"])
    if "notes" in entry:
        text(entry["notes"])
    _source(entry["source"])
    digest(entry["command_sha256"])
    if entry["cwd_policy"] != "empty-dir":
        raise ValueError("registry working-directory policy is invalid")
    env = entry["env"]
    if not isinstance(env, dict) or len(env) > 64:
        raise ValueError("registry environment must contain at most 64 references")
    for name, reference in env.items():
        text(name, identifier=True)
        if (
            not isinstance(reference, str)
            or not reference.startswith("ref:")
            or len(reference) <= 4
        ):
            raise ValueError("registry credentials require references")
        text(reference)
    if entry["inherit_env"] != []:
        raise ValueError("registry entries do not inherit environment variables")
    _parameters(entry["parameters"])
    tools = _tools(entry["tools"])
    allowed: set[str] = set()
    for raw in sequence(entry["default_allowed"]):
        name = text(raw, identifier=True)
        if name in allowed or tools.get(name) != "read":
            raise ValueError("registry default tools must be distinct read tools")
        allowed.add(name)
    return entry


def validate_document(value: object) -> dict[str, object]:
    """Validate the versioned registry structure.

    Parameters
    ----------
    value : object
        Candidate signed document.

    Returns
    -------
    dict[str, object]
        Structurally valid document, not yet authenticated.

    Raises
    ------
    ValueError
        Invalid schema, generation, entry or duplicate name.
    """
    document = object_fields(
        value, {"schema", "generation", "entries", "signature"}, {"next_trust_bundle"}
    )
    if document["schema"] != "synapse.mcp-registry.v1":
        raise ValueError("registry schema is unsupported")
    generation = document["generation"]
    if type(generation) is not int or not 0 < generation <= IJSON_MAX_INTEGER:
        raise ValueError("registry generation is invalid")
    entries = sequence(document["entries"], limit=128)
    if not entries:
        raise ValueError("registry entries must not be empty")
    names: set[str] = set()
    for raw in entries:
        entry = validate_entry(raw)
        name = text(entry["name"])
        if name in names:
            raise ValueError("registry entry names must be distinct")
        names.add(name)
    return document
