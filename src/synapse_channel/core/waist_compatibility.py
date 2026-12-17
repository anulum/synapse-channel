# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — narrow-waist contract compatibility and critical-field enforcement
"""Validate narrow-waist contract identity, ``critical`` fields, enums, and N-1 tolerance.

Every cross-component narrow-waist contract shares one compatibility policy:

* **Identity.** A contract identifier has the form ``<name>.v<major>`` or
  ``<name>.v<major>.<minor>``, where the major version fixes the wire encoding
  and the minor version is informative.
* **Critical extensions.** The reserved top-level key ``"critical"`` is an
  optional array of unique, non-empty strings. A malformed ``"critical"`` key
  is always refused by name, and ``"critical"`` itself is never ignored. Any
  unknown field named in ``"critical"`` causes the reader to refuse the
  document by name; unknown fields not listed in ``"critical"`` are ignored so
  an N-1 reader tolerates additive minor extensions.
* **Explicit enum handling.** Unknown enum values are never silently coerced;
  a reader spec declares whether each enum field refuses unknown values or
  maps them to an explicit named fallback.
* **Restricted RFC 8785 encoding.** Signed or hashed waist documents serialise
  under :mod:`synapse_channel.core.aef_canonical`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from synapse_channel.core.aef_canonical import canonicalize_json
from synapse_channel.core.errors import SynapseError

CONTRACT_FIELD: Final[str] = "contract"
"""Reserved top-level field naming the waist contract and major version."""

CRITICAL_FIELD: Final[str] = "critical"
"""Reserved top-level field naming extension keys that a reader must understand."""

_CONTRACT_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?P<name>[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)*)\.v(?P<major>[1-9][0-9]*)"
    r"(?:\.(?P<minor>0|[1-9][0-9]*))?$"
)


class WaistCompatibilityError(SynapseError, ValueError):
    """Raised when a waist document violates contract identity, critical, or enum rules."""

    code = "waist_compatibility"


@dataclass(frozen=True)
class ContractIdentity:
    """Parsed narrow-waist contract version ``<name>.v<major>[.<minor>]``."""

    name: str
    major: int
    minor: int | None = None

    @property
    def major_id(self) -> str:
        """Return the ``<name>.v<major>`` contract identifier."""
        return f"{self.name}.v{self.major}"


@dataclass(frozen=True)
class EnumPolicy:
    """Explicit reader handling rule for one waist enum field.

    Attributes
    ----------
    allowed : frozenset[str]
        Recognised enum values for this reader version.
    fallback : str | None, default=None
        Named fallback value returned when an unknown string value arrives.
        When ``None``, unknown values are refused by name.
    """

    allowed: frozenset[str]
    fallback: str | None = None

    def __post_init__(self) -> None:
        """Validate that the policy declares non-empty allowed values and valid fallback."""
        if not self.allowed or any(not isinstance(item, str) or not item for item in self.allowed):
            raise WaistCompatibilityError("enum policy requires non-empty string allowed values")
        if self.fallback is not None and (not isinstance(self.fallback, str) or not self.fallback):
            raise WaistCompatibilityError("enum policy fallback must be a non-empty string")


@dataclass(frozen=True)
class WaistReaderSpec:
    """Compatibility specification for one narrow-waist contract reader."""

    contract_name: str
    major: int
    known_fields: frozenset[str]
    required_fields: frozenset[str] = frozenset()
    enum_policies: Mapping[str, EnumPolicy] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate contract metadata and field subsets."""
        if self.major < 1:
            raise WaistCompatibilityError("waist reader major version must be at least 1")
        parse_contract_version(f"{self.contract_name}.v{self.major}")
        if not self.required_fields.issubset(self.known_fields):
            missing = sorted(self.required_fields - self.known_fields)
            raise WaistCompatibilityError(
                f"required_fields must be in known_fields: {', '.join(missing)}"
            )


@dataclass(frozen=True)
class WaistReadResult:
    """Validated view of a waist document produced under a :class:`WaistReaderSpec`."""

    identity: ContractIdentity
    known: dict[str, object]
    ignored_unknown: tuple[str, ...]
    critical: tuple[str, ...]
    enum_resolutions: dict[str, str]


def parse_contract_version(value: object) -> ContractIdentity:
    """Parse ``<name>.v<major>`` or ``<name>.v<major>.<minor>`` strictly."""
    if not isinstance(value, str):
        raise WaistCompatibilityError("contract field must be a string")
    match = _CONTRACT_RE.fullmatch(value)
    if match is None:
        raise WaistCompatibilityError(f"malformed contract version: {value!r}")
    minor_text = match.group("minor")
    return ContractIdentity(
        name=match.group("name"),
        major=int(match.group("major")),
        minor=int(minor_text) if minor_text is not None else None,
    )


def validate_critical_field(document: Mapping[str, object]) -> tuple[str, ...]:
    """Validate the reserved top-level ``critical`` array.

    An omitted ``critical`` key or an empty list returns ``()``. Any non-list,
    non-string element, empty or whitespace-only string, or duplicate entry is
    refused by name.
    """
    if CRITICAL_FIELD not in document:
        return ()
    raw = document[CRITICAL_FIELD]
    if not isinstance(raw, list):
        raise WaistCompatibilityError("critical field must be a JSON array of unique strings")
    seen: set[str] = set()
    ordered: list[str] = []
    for entry in raw:
        if not isinstance(entry, str) or not entry or entry != entry.strip():
            raise WaistCompatibilityError(
                f"critical field contains invalid entry {entry!r}: must be a non-empty string"
            )
        if entry in seen:
            raise WaistCompatibilityError(f"critical field contains duplicate entry {entry!r}")
        seen.add(entry)
        ordered.append(entry)
    return tuple(ordered)


def _resolve_enum_field(
    field_name: str,
    raw_value: object,
    policy: EnumPolicy,
) -> str:
    """Resolve one enum value according to ``policy``, never coercing silently."""
    if not isinstance(raw_value, str) or not raw_value:
        raise WaistCompatibilityError(f"enum field {field_name!r} must be a non-empty string")
    if raw_value in policy.allowed:
        return raw_value
    if policy.fallback is not None:
        return policy.fallback
    raise WaistCompatibilityError(f"unknown enum value {raw_value!r} for field {field_name!r}")


def read_waist_document(document: object, spec: WaistReaderSpec) -> WaistReadResult:
    """Read and validate ``document`` against ``spec`` under narrow-waist rules."""
    if not isinstance(document, Mapping):
        raise WaistCompatibilityError("waist document must be a JSON object")
    if CONTRACT_FIELD not in document:
        raise WaistCompatibilityError("waist document missing required 'contract' field")
    identity = parse_contract_version(document[CONTRACT_FIELD])
    if identity.name != spec.contract_name or identity.major != spec.major:
        expected_id = f"{spec.contract_name}.v{spec.major}"
        raise WaistCompatibilityError(
            f"unexpected contract {identity.major_id!r}; expected {expected_id}"
        )
    critical = validate_critical_field(document)
    understood = spec.known_fields | {CONTRACT_FIELD, CRITICAL_FIELD}
    for key in critical:
        if key not in understood:
            raise WaistCompatibilityError(f"unsupported critical field: {key!r}")
    for required in sorted(spec.required_fields):
        if required not in document:
            raise WaistCompatibilityError(f"waist document missing required field {required!r}")
    known: dict[str, object] = {}
    ignored_unknown: list[str] = []
    for key, value in document.items():
        if key in understood:
            known[key] = value
        else:
            ignored_unknown.append(str(key))
    enum_resolutions: dict[str, str] = {}
    for field_name, policy in sorted(spec.enum_policies.items()):
        if field_name in document:
            enum_resolutions[field_name] = _resolve_enum_field(
                field_name, document[field_name], policy
            )
    return WaistReadResult(
        identity=identity,
        known=known,
        ignored_unknown=tuple(sorted(ignored_unknown)),
        critical=critical,
        enum_resolutions=enum_resolutions,
    )


def canonicalize_waist_document(raw: str | bytes) -> bytes:
    """Canonicalize a waist JSON document under the restricted RFC 8785 AEF profile."""
    return canonicalize_json(raw)
