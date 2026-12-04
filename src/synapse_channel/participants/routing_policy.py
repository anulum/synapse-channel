# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — reviewed routing policy data
"""Read versioned owner policy for advisory model selection."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import cast

from synapse_channel.core.allowance_snapshot import VENDORS
from synapse_channel.core.errors import SynapseError
from synapse_channel.participants.model_catalogue import identifier

MODEL_BARS_SCHEMA = "synapse.model-bars.v1"
TASK_CLASSES_SCHEMA = "synapse.task-classes.v1"
KNOWN_VENDORS = frozenset(VENDORS.values())
_RISKS = frozenset({"low", "medium", "high"})
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_CLASS_FIELDS = frozenset(
    {
        "id",
        "title",
        "quality_bar",
        "min_headroom_percent",
        "default_effort",
        "review_effort_by_risk",
        "vendor_rule",
        "expected_input_tokens",
        "expected_output_tokens",
    }
)


class RoutingError(SynapseError, ValueError):
    """The recommendation inputs or request do not satisfy owner policy."""

    code = "model_routing"


class QualityBar(StrEnum):
    """Reviewed model quality, ordered from economy to frontier."""

    ECONOMY = "economy"
    STANDARD = "standard"
    REVIEWED_STRONG = "strong"
    FRONTIER = "frontier"

    def meets(self, required: QualityBar) -> bool:
        """Return whether this model meets the class's reviewed minimum."""
        order = tuple(QualityBar)
        return order.index(self) >= order.index(required)


class Effort(StrEnum):
    """Supported effort steps in ascending order."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"

    def shifted(self, distance: int) -> Effort:
        """Move by a bounded number of steps on the effort scale."""
        steps = tuple(Effort)
        return steps[max(0, min(steps.index(self) + distance, len(steps) - 1))]


class AccountKind(StrEnum):
    """Owner classification of a routing account."""

    SUBSCRIPTION = "subscription"
    HOSTED_API = "hosted_api"


@dataclass(frozen=True)
class TaskClass:
    """Minimum quality, allowance and vendor policy for a new task."""

    id: str
    title: str
    quality_bar: QualityBar
    min_headroom_percent: Decimal
    default_effort: Effort
    vendor_rule: str
    expected_input_tokens: int
    expected_output_tokens: int
    review_effort_by_risk: Mapping[str, Effort] = field(default_factory=dict)
    runner: str | None = None
    hosted_api_accounts: frozenset[str] = frozenset()


@dataclass(frozen=True)
class RoutingPolicy:
    """Task classes and explicit registration and account references."""

    classes: Mapping[str, TaskClass]
    account_kinds: Mapping[str, AccountKind]


def _object(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise RoutingError(f"{field} must be an object")
    return cast(dict[str, object], value)


def _id(value: object) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise RoutingError("routing policy identifiers must be short opaque names")
    return value


def _ids(value: object) -> frozenset[str]:
    if not isinstance(value, list):
        raise RoutingError("routing policy references must be an array")
    result = frozenset(_id(item) for item in value)
    if len(result) != len(value):
        raise RoutingError("routing policy references must be unique")
    return result


def _number(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | Decimal):
        raise RoutingError("minimum headroom must be a decimal percentage")
    percentage = Decimal(value)
    if not percentage.is_finite() or not 0 <= percentage <= 100:
        raise RoutingError("minimum headroom must be between 0 and 100")
    return percentage


def _tokens(value: object) -> int:
    if type(value) is not int or value <= 0:
        raise RoutingError("expected token counts must be positive integers")
    return value


def _vendor_rule(value: object) -> str:
    if not isinstance(value, str):
        raise RoutingError("invalid vendor rule")
    if value in {"any", "not_author_vendor"}:
        return value
    if value.startswith("pinned:") and value.removeprefix("pinned:") in KNOWN_VENDORS:
        return value
    raise RoutingError("the vendor rule must use a known vendor")


def _review_efforts(value: object) -> Mapping[str, Effort]:
    fields = _object(value, "review efforts")
    if fields.keys() - _RISKS:
        raise RoutingError("review efforts must use low, medium or high risk")
    return MappingProxyType(
        {risk: Effort(identifier(effort, "review effort")) for risk, effort in fields.items()}
    )


def _task_class(value: object) -> TaskClass:
    obj = _object(value, "task class")
    if not _CLASS_FIELDS <= obj.keys() <= _CLASS_FIELDS | {"runner", "hosted_api_accounts"}:
        raise RoutingError("task class fields do not match version one")
    title = obj["title"]
    if not isinstance(title, str) or not title.strip() or not title.isprintable():
        raise RoutingError("a task class needs a printable title")
    return TaskClass(
        id=_id(obj["id"]),
        title=title,
        quality_bar=QualityBar(identifier(obj["quality_bar"], "quality bar")),
        min_headroom_percent=_number(obj["min_headroom_percent"]),
        default_effort=Effort(identifier(obj["default_effort"], "default effort")),
        vendor_rule=_vendor_rule(obj["vendor_rule"]),
        expected_input_tokens=_tokens(obj["expected_input_tokens"]),
        expected_output_tokens=_tokens(obj["expected_output_tokens"]),
        review_effort_by_risk=_review_efforts(obj["review_effort_by_risk"]),
        runner=None if obj.get("runner") is None else _id(obj["runner"]),
        hosted_api_accounts=_ids(obj.get("hosted_api_accounts", [])),
    )


def validate_classes(
    classes: Iterable[TaskClass], seat_refs: frozenset[str]
) -> dict[str, TaskClass]:
    """Index unique classes and refuse removing a class referenced by a seat."""
    index = {}
    for cls in classes:
        if cls.id in index:
            raise RoutingError("duplicate task class")
        index[cls.id] = cls
    if seat_refs - index.keys():
        raise RoutingError("a seat refers to an unregistered task class")
    return index


def read_task_classes(payload: object) -> RoutingPolicy:
    """Read classes, seat references, deterministic runners and owner account kinds."""
    obj = _object(payload, "task classes")
    if (
        obj.keys() != {"schema", "classes", "seat_refs", "runners", "accounts"}
        or obj["schema"] != TASK_CLASSES_SCHEMA
    ):
        raise RoutingError("invalid task classes version-one document")
    rows = obj["classes"]
    if not isinstance(rows, list):
        raise RoutingError("task classes must be an array")
    runners = _ids(obj["runners"])
    kinds = {
        _id(key): AccountKind(identifier(value, "account kind"))
        for key, value in _object(obj["accounts"], "routing account kinds").items()
    }
    classes = validate_classes((_task_class(row) for row in rows), _ids(obj["seat_refs"]))
    for cls in classes.values():
        if cls.runner is not None and cls.runner not in runners:
            raise RoutingError("a task class names an unregistered deterministic runner")
        if any(kinds.get(account) != AccountKind.HOSTED_API for account in cls.hosted_api_accounts):
            raise RoutingError("a hosted API choice must name a registered hosted account")
    return RoutingPolicy(MappingProxyType(classes), MappingProxyType(kinds))


def read_model_bars(payload: object) -> Mapping[tuple[str, str], QualityBar]:
    """Read exact reviewed bars independently of vendor capability tags."""
    obj = _object(payload, "model bars")
    if obj.keys() != {"schema", "rows"} or obj["schema"] != MODEL_BARS_SCHEMA:
        raise RoutingError("invalid model bars version-one document")
    rows = obj["rows"]
    if not isinstance(rows, list):
        raise RoutingError("model bars must be an array")
    result = {}
    for item in rows:
        row = _object(item, "model bar")
        if row.keys() != {"provider", "model", "bar"}:
            raise RoutingError("invalid reviewed model bar")
        key = (identifier(row["provider"], "provider"), identifier(row["model"], "model"))
        if key in result:
            raise RoutingError("duplicate reviewed model bar")
        result[key] = QualityBar(identifier(row["bar"], "model bar"))
    return MappingProxyType(result)
