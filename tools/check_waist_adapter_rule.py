# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — narrow-waist adapter-rule and schema compliance checker
"""Enforce the narrow-waist adapter rule across every waist JSON Schema file.

External protocol versions belong in top-chamber adapters, never inside a
narrow-waist schema. This checker scans every ``*.schema.json`` document under
``docs/contracts/waist`` (or ``--schemas-dir``) and refuses any ``const``,
``enum``, ``pattern``, or ``default`` keyword that embeds an external protocol
version (MCP, A2A, AG-UI, A2UI, SPIFFE, RFC 8693, OpenLineage, CloudEvents,
or FOCUS), a ``gen_ai.`` name, WIMSE, Cedar, or a protocol revision date.
A generic ISO date is not a revision, and a JSON Schema ``format`` of ``date``
is not inspected. Opaque ``adapter_ref`` fields remain permitted provided they
do not pin an external protocol version via those schema constraints.

``--manifest`` reads an adapter ``adapter.toml`` with the standard-library
TOML parser. The manifest must name the protocol, carry an ISO-8601
``verified_at``, an ``https://`` ``verification_source``, and a lowercase
64-hex ``verification_digest``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

JSON_SCHEMA_2020_12 = "https://json-schema.org/draft/2020-12/schema"
"""Required JSON Schema meta-schema URI for narrow-waist contracts."""

REQUIRED_WAIST_CONTRACTS = (
    "synapse.wire.v1",
    "synapse.transaction.v1",
    "synapse.spend.v1",
    "synapse.secret-broker.v1",
    "synapse.planning-event.v1",
    "synapse.evidence-bundle.v1",
    "synapse.signature-suite.v1",
)
"""Canonical waist contract schemas that must be present in the waist directory."""

INSPECTED_KEYWORDS = frozenset({"const", "enum", "pattern", "default"})
"""Schema keywords checked for forbidden external protocol version pins."""

_EXTERNAL_PROTOCOL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "MCP",
        re.compile(r"\bmcp\b.*(?:v?\d+\\?\.\d+|20\d{2}-\d{2}-\d{2})", re.IGNORECASE),
    ),
    (
        "A2A",
        re.compile(r"\ba2a\b.*(?:v?\d+\\?\.\d+|20\d{2}-\d{2}-\d{2})", re.IGNORECASE),
    ),
    (
        "AG-UI",
        re.compile(r"\bag[-_ ]?ui\b.*(?:v?\d+\\?\.\d+|20\d{2}-\d{2}-\d{2})", re.IGNORECASE),
    ),
    (
        "A2UI",
        re.compile(r"\ba2ui\b.*(?:v?\d+\\?\.\d+|20\d{2}-\d{2}-\d{2})", re.IGNORECASE),
    ),
    (
        "SPIFFE",
        re.compile(r"\bspiffe\b.*(?:v?\d+\\?\.\d+|://)", re.IGNORECASE),
    ),
    (
        "RFC 8693",
        re.compile(r"\brfc[-_ ]?8693\b", re.IGNORECASE),
    ),
    (
        "OpenLineage",
        re.compile(r"\bopenlineage\b.*(?:v?\d+\\?\.\d+|20\d{2}-\d{2}-\d{2})", re.IGNORECASE),
    ),
    (
        "CloudEvents",
        re.compile(r"\bcloudevents\b.*(?:v?\d+\\?\.\d+|20\d{2}-\d{2}-\d{2})", re.IGNORECASE),
    ),
    (
        "FOCUS",
        re.compile(r"\bfocus\b.*(?:v?\d+\\?\.\d+|20\d{2}-\d{2}-\d{2})", re.IGNORECASE),
    ),
    (
        "gen_ai",
        re.compile(r"gen_ai\.", re.IGNORECASE),
    ),
    (
        "WIMSE",
        re.compile(r"\bwimse\b", re.IGNORECASE),
    ),
    (
        "Cedar",
        re.compile(r"\bcedar\b", re.IGNORECASE),
    ),
    (
        "external protocol date version",
        re.compile(
            r"(?:^|[^0-9])(?:"
            r"2024-11-05|2025-03-26|2025-06-18|2025-11-25|2026-07-28"
            r")(?:$|[^0-9])"
        ),
    ),
)

_IDENTITY_FIELDS = ("name", "external_protocol", "external_version")
"""Manifest fields that name the adapter and the external protocol."""

_VERIFICATION_FIELDS = ("verified_at", "verification_source", "verification_digest")
"""Manifest fields that record when and from where the specification was checked."""

_DIGEST_RE = re.compile(r"(?:sha256:)?[0-9a-f]{64}\Z")
"""Lowercase SHA-256 digest, with an optional ``sha256:`` prefix."""

_ISO_DATE_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
"""Calendar date written as ``YYYY-MM-DD``."""


@dataclass(frozen=True)
class AdapterRuleViolation:
    """One narrow-waist schema violation."""

    path: Path
    pointer: str
    reason: str

    def render(self) -> str:
        """Return ``path:pointer: reason`` for CLI failure output."""
        return f"{self.path.as_posix()}:{self.pointer}: {self.reason}"


def _match_external_protocol(text: str) -> str | None:
    """Return the name of the forbidden external protocol version in ``text``, if any."""
    for label, pattern in _EXTERNAL_PROTOCOL_PATTERNS:
        if pattern.search(text) is not None:
            return label
    return None


def _check_keyword_value(
    path: Path,
    pointer: str,
    keyword: str,
    value: object,
) -> list[AdapterRuleViolation]:
    """Inspect a ``const``, ``enum``, ``pattern``, or ``default`` value for protocol versions."""
    violations: list[AdapterRuleViolation] = []
    if isinstance(value, str):
        hit = _match_external_protocol(value)
        if hit is not None:
            violations.append(
                AdapterRuleViolation(
                    path,
                    pointer,
                    f"{keyword} pins external protocol version ({hit}): {value!r}",
                )
            )
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            violations.extend(_check_keyword_value(path, f"{pointer}/{idx}", keyword, item))
    elif isinstance(value, dict):
        for key, item in value.items():
            violations.extend(_check_keyword_value(path, f"{pointer}/{key}", keyword, item))
    return violations


def _walk_schema_node(path: Path, pointer: str, node: object) -> list[AdapterRuleViolation]:
    """Recursively inspect every schema node for forbidden external protocol pins."""
    if isinstance(node, list):
        found: list[AdapterRuleViolation] = []
        for idx, item in enumerate(node):
            found.extend(_walk_schema_node(path, f"{pointer}/{idx}", item))
        return found
    if not isinstance(node, dict):
        return []
    found = []
    for key, value in node.items():
        child_pointer = f"{pointer}/{key}"
        if key in INSPECTED_KEYWORDS:
            found.extend(_check_keyword_value(path, child_pointer, key, value))
        else:
            found.extend(_walk_schema_node(path, child_pointer, value))
    return found


def inspect_schema_document(path: Path, document: object) -> list[AdapterRuleViolation]:
    """Validate one parsed waist JSON Schema document against the adapter and policy rules."""
    if not isinstance(document, dict):
        return [AdapterRuleViolation(path, "/", "schema document must be a JSON object")]
    violations: list[AdapterRuleViolation] = []
    if document.get("$schema") != JSON_SCHEMA_2020_12:
        violations.append(
            AdapterRuleViolation(
                path,
                "/$schema",
                f"$schema must be {JSON_SCHEMA_2020_12!r}",
            )
        )
    properties = document.get("properties")
    if (
        not isinstance(properties, dict)
        or "contract" not in properties
        or "critical" not in properties
    ):
        violations.append(
            AdapterRuleViolation(
                path,
                "/properties",
                "waist schema must declare top-level 'contract' and 'critical' properties",
            )
        )
    violations.extend(_walk_schema_node(path, "", document))
    return violations


def check_waist_schemas(
    schemas_dir: Path,
    *,
    require_all_contracts: bool = True,
) -> list[AdapterRuleViolation]:
    """Inspect every ``*.schema.json`` file in ``schemas_dir``."""
    if not schemas_dir.is_dir():
        return [AdapterRuleViolation(schemas_dir, "/", "waist schema directory does not exist")]
    files = sorted(schemas_dir.glob("*.schema.json"))
    violations: list[AdapterRuleViolation] = []
    if require_all_contracts:
        present = {path.name.removesuffix(".schema.json") for path in files}
        for contract in REQUIRED_WAIST_CONTRACTS:
            if contract not in present:
                violations.append(
                    AdapterRuleViolation(
                        schemas_dir / f"{contract}.schema.json",
                        "/",
                        f"missing required waist contract schema {contract!r}",
                    )
                )
    for schema_path in files:
        try:
            document = json.loads(schema_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            violations.append(AdapterRuleViolation(schema_path, "/", f"cannot parse JSON: {exc}"))
            continue
        violations.extend(inspect_schema_document(schema_path, document))
    return violations


def _is_https(value: str) -> bool:
    """Return whether ``value`` is an ``https://`` URL with a host."""
    return value.startswith("https://") and len(value) > len("https://")


def _is_iso_date(value: object) -> bool:
    """Return whether ``value`` is a calendar date, not a time of day."""
    if isinstance(value, dt.datetime):
        return False
    if isinstance(value, dt.date):
        return True
    if not isinstance(value, str) or _ISO_DATE_TEXT.fullmatch(value) is None:
        return False
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _plain_name(value: object) -> bool:
    """Return whether ``value`` is a non-empty string without control characters."""
    if not isinstance(value, str) or not value.strip():
        return False
    return all(ord(character) >= 32 for character in value)


def _identity_problem(document: dict[str, object]) -> str | None:
    """Return why the adapter's name and protocol fields are unusable."""
    missing = [name for name in _IDENTITY_FIELDS if name not in document]
    if missing:
        return "adapter manifest is missing " + ", ".join(missing)
    for name in _IDENTITY_FIELDS:
        if not _plain_name(document[name]):
            return f"{name} must be a non-empty string"
    return None


def _field_problem(name: str, value: object) -> str | None:
    """Return why one present verification field is not acceptable."""
    if name == "verified_at" and not _is_iso_date(value):
        return "verified_at must be an ISO-8601 date"
    if name == "verification_source":
        if not isinstance(value, str) or not _is_https(value):
            return "verification_source must be an https URL"
    elif name == "verification_digest":
        if not isinstance(value, str) or _DIGEST_RE.fullmatch(value) is None:
            return "verification_digest must be 64 lowercase hex characters"
    return None


def _verification_problem(document: dict[str, object]) -> str | None:
    """Return why the manifest's verification record is missing or unusable."""
    missing = [name for name in _VERIFICATION_FIELDS if name not in document]
    if missing:
        return "adapter manifest is missing " + ", ".join(missing)
    for name in _VERIFICATION_FIELDS:
        problem = _field_problem(name, document[name])
        if problem is not None:
            return problem
    return None


def adapter_manifest_violations(path: Path, document: object) -> list[AdapterRuleViolation]:
    """Validate one parsed adapter manifest."""
    if not isinstance(document, dict):
        return [AdapterRuleViolation(path, "/", "adapter manifest must be a table")]
    violations: list[AdapterRuleViolation] = []
    identity = _identity_problem(document)
    if identity is not None:
        violations.append(AdapterRuleViolation(path, "/", identity))
    verification = _verification_problem(document)
    if verification is not None:
        violations.append(AdapterRuleViolation(path, "/", verification))
    return violations


def load_adapter_manifest(path: Path) -> list[AdapterRuleViolation]:
    """Read ``path`` as TOML and validate the adapter manifest."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [AdapterRuleViolation(path, "/", f"cannot read adapter manifest: {exc}")]
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return [AdapterRuleViolation(path, "/", f"cannot parse TOML: {exc}")]
    return adapter_manifest_violations(path, document)


def _finish(violations: list[AdapterRuleViolation]) -> int:
    """Print ``violations`` and return 0 when the list is empty."""
    for violation in violations:
        print(violation.render(), file=sys.stderr)
    if violations:
        print(f"waist adapter rule: FAIL ({len(violations)} violation(s))", file=sys.stderr)
        return 1
    print("waist adapter rule: PASS")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the narrow-waist adapter-rule check and return 0 on pass or 1 on violation."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--schemas-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "docs" / "contracts" / "waist",
    )
    parser.add_argument("--manifest", type=Path, action="append", default=[])
    arguments = parser.parse_args(argv)
    violations = check_waist_schemas(arguments.schemas_dir)
    for manifest in arguments.manifest:
        violations.extend(load_adapter_manifest(manifest))
    return _finish(violations)


if __name__ == "__main__":
    raise SystemExit(main())
