# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner-local guardrail rule policy
"""Validate and bind an immutable set of offline checks to canonical JSON."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Literal, cast

from synapse_channel.core.aef_canonical import AefCanonicalizationError, canonicalize_json
from synapse_channel.core.protocol import loads_document
from synapse_channel.guardrail_regex import lint_regex
from synapse_channel.guardrail_text import (
    MAX_INPUT_BYTES,
    GuardrailError,
    UnicodeForm,
    canonical_host,
    digest,
    normalize,
    utf8,
)

POLICY_SCHEMA = "synapse.guardrail-policy.v1"
MAX_POLICY_BYTES = 65_536
_IDENT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]{0,31}")
PII_ENTITIES = frozenset({"email", "phone", "card", "iban", "ip"})
_STRICTNESS = frozenset({"relaxed", "balanced", "strict"})
_COMMON = {"id", "kind", "action"}


class Action(StrEnum):
    """Effect of a match on a local decision."""

    FAIL = "fail"
    SANITIZE = "sanitize"
    FLAG = "flag"


@dataclass(frozen=True)
class Normalization:
    """Transform and bound the inspected text."""

    unicode: UnicodeForm = "NFKC"
    strip_zero_width: bool = True
    max_bytes: int = MAX_INPUT_BYTES

    def apply(self, text: str) -> str:
        """Apply the configured transformation to bounded text."""
        result = normalize(text, self.unicode, self.strip_zero_width)
        if len(utf8(result)) > self.max_bytes:
            raise GuardrailError("normalized input exceeds max_bytes")
        return result


@dataclass(frozen=True)
class _Rule:
    id: str
    action: Action


@dataclass(frozen=True)
class KeywordRule(_Rule):
    """Detect normalised case-folded terms at word boundaries."""

    kind: ClassVar[str] = "keywords"
    terms: tuple[str, ...]


@dataclass(frozen=True)
class RegexRule(_Rule):
    """Apply one validated, time-bounded regex pattern."""

    kind: ClassVar[str] = "regex"
    pattern: str


@dataclass(frozen=True)
class UrlRule(_Rule):
    """Allow selected URL schemes and canonical hosts."""

    kind: ClassVar[str] = "url"
    schemes: frozenset[str]
    hosts: frozenset[str]
    subdomains: bool
    userinfo: Literal["allow", "deny"]


@dataclass(frozen=True)
class SecretRule(_Rule):
    """Detect curated credential shapes and contextual entropy."""

    kind: ClassVar[str] = "secrets"
    strictness: str


@dataclass(frozen=True)
class PiiRule(_Rule):
    """Detect the selected contact or identifier entities."""

    kind: ClassVar[str] = "pii"
    entities: frozenset[str]


Check = KeywordRule | RegexRule | UrlRule | SecretRule | PiiRule


@dataclass(frozen=True)
class Policy:
    """A validated policy snapshot and the digest of its original document."""

    name: str
    normalization: Normalization
    checks: tuple[Check, ...]
    digest: str
    on_error: Literal["fail_closed", "fail_open"]


def _object(
    value: object, required: set[str], optional: frozenset[str] = frozenset()
) -> dict[str, object]:
    if not isinstance(value, dict) or not required <= value.keys() <= required | optional:
        raise GuardrailError("unexpected or missing policy fields")
    return cast(dict[str, object], value)


def _name(value: object) -> str:
    if not isinstance(value, str) or _IDENT.fullmatch(value) is None:
        raise GuardrailError("policy names and check IDs must be short identifiers")
    return value


def _string(value: object) -> str:
    if not isinstance(value, str):
        raise GuardrailError("check option must be a string")
    return value


def _bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise GuardrailError("check option must be a boolean")
    return value


def _options(value: object, *, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > 128 or (not value and not allow_empty):
        raise GuardrailError("check option must be a bounded list of strings")
    result = tuple(_string(item) for item in value)
    if any(not item.strip() or len(item) > 253 for item in result):
        raise GuardrailError("empty or oversized check option")
    return result


def _normalization(value: object) -> Normalization:
    options = _object(value, set(), frozenset({"unicode", "strip_zero_width", "max_bytes"}))
    form = _string(options.get("unicode", "NFKC"))
    if form not in {"NFKC", "NFC", "none"}:
        raise GuardrailError("invalid Unicode normalization form")
    limit = options.get("max_bytes", MAX_INPUT_BYTES)
    if type(limit) is not int or not 1 <= limit <= MAX_INPUT_BYTES:
        raise GuardrailError("max_bytes is outside the policy limit")
    return Normalization(
        cast(UnicodeForm, form), _bool(options.get("strip_zero_width", True)), limit
    )


def _url_rule(value: object, ident: str, action: Action) -> UrlRule:
    row = _object(value, _COMMON | {"schemes", "hosts"}, frozenset({"subdomains", "userinfo"}))
    schemes = frozenset(item.lower() for item in _options(row["schemes"]))
    if any(_SCHEME.fullmatch(item) is None for item in schemes):
        raise GuardrailError("invalid URL scheme")
    hosts = frozenset(canonical_host(item) for item in _options(row["hosts"], allow_empty=True))
    userinfo = _string(row.get("userinfo", "deny"))
    if userinfo not in {"allow", "deny"}:
        raise GuardrailError("invalid URL userinfo rule")
    return UrlRule(
        ident,
        action,
        schemes,
        hosts,
        _bool(row.get("subdomains", False)),
        cast(Literal["allow", "deny"], userinfo),
    )


def _check(value: object, normalizer: Normalization) -> Check:
    common = _object(
        value,
        _COMMON,
        frozenset(
            {
                "terms",
                "pattern",
                "schemes",
                "hosts",
                "subdomains",
                "userinfo",
                "strictness",
                "entities",
            }
        ),
    )
    ident = _name(common["id"])
    try:
        action = Action(_string(common["action"]))
    except ValueError:
        raise GuardrailError("unknown check action") from None
    match common["kind"]:
        case "keywords":
            row = _object(value, _COMMON | {"terms"})
            terms = tuple(
                normalize(item, normalizer.unicode, normalizer.strip_zero_width).casefold()
                for item in _options(row["terms"])
            )
            if any(not item.strip() for item in terms):
                raise GuardrailError("a normalized keyword is empty")
            return KeywordRule(ident, action, terms)
        case "regex":
            row = _object(value, _COMMON | {"pattern"})
            pattern = _string(row["pattern"])
            lint_regex(pattern, sanitize=action == Action.SANITIZE)
            return RegexRule(ident, action, pattern)
        case "url":
            return _url_rule(value, ident, action)
        case "secrets":
            row = _object(value, _COMMON, frozenset({"strictness"}))
            strictness = _string(row.get("strictness", "balanced"))
            if strictness not in _STRICTNESS:
                raise GuardrailError("invalid secret strictness")
            return SecretRule(ident, action, strictness)
        case "pii":
            row = _object(value, _COMMON | {"entities"})
            entities = frozenset(_options(row["entities"]))
            if entities - PII_ENTITIES:
                raise GuardrailError("unknown PII entity")
            return PiiRule(ident, action, entities)
        case _:
            raise GuardrailError("unknown local check kind")


def read_policy(raw: str | bytes) -> Policy:
    """Validate bounded JSON and preserve its RFC 8785 policy digest."""
    data = utf8(raw) if isinstance(raw, str) else raw
    if len(data) > MAX_POLICY_BYTES:
        raise GuardrailError("policy exceeds the local byte limit")
    try:
        canonical = canonicalize_json(data)
    except AefCanonicalizationError:
        raise GuardrailError("invalid policy JSON") from None
    root = _object(
        loads_document(canonical),
        {"schema", "name", "checks"},
        frozenset({"normalize", "on_error"}),
    )
    if root["schema"] != POLICY_SCHEMA:
        raise GuardrailError("unknown guardrail policy schema")
    name = _name(root["name"])
    normalization = _normalization(root.get("normalize", {}))
    if root.get("on_error", "fail_closed") not in ("fail_closed", "fail_open"):
        raise GuardrailError("invalid on_error mode")
    on_error = cast(Literal["fail_closed", "fail_open"], root.get("on_error", "fail_closed"))
    checks = root["checks"]
    if not isinstance(checks, list) or not 1 <= len(checks) <= 32:
        raise GuardrailError("policy needs one to 32 checks")
    rules = tuple(_check(check, normalization) for check in checks)
    if len({rule.id for rule in rules}) != len(rules):
        raise GuardrailError("duplicate check ID")
    return Policy(name, normalization, rules, digest(canonical), on_error)
