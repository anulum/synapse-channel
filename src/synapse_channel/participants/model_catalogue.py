# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — sourced model prices and capability declarations
"""Validate and serialise the sourced model catalogue used by participant routing."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from types import MappingProxyType
from typing import cast
from urllib.parse import urlsplit

from synapse_channel.core.accounting import ModelPrice
from synapse_channel.core.errors import SynapseError

MODEL_CATALOGUE_SCHEMA = "synapse.model-catalog.v1"
MAX_PRICE_AGE_DAYS = 30
_SECONDS_PER_DAY = 86_400
_REQUIRED_ROW_FIELDS = frozenset(
    {"provider", "model", "currency", "input_per_1k", "output_per_1k", "source_url", "verified_at"}
)


class CatalogueError(SynapseError, ValueError):
    """The supplied catalogue or capability document is unusable."""

    code = "model_catalogue"


@dataclass(frozen=True)
class CatalogueRow:
    """A model quote with its publisher, UTC verification date and declared capabilities.

    Prices use the existing cost per 1,000 input and output tokens representation.
    The source URL is provenance retained for the operator and is never fetched by
    the catalogue reader.
    """

    provider: str
    model: str
    price: ModelPrice
    currency: str
    source_url: str
    verified_at: date
    tags: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        """Keep programmatic rows subject to the same source and numeric rules."""
        if re.fullmatch(r"[a-z0-9][a-z0-9_-]*", self.provider) is None:
            raise CatalogueError("provider must be a lowercase provider identifier")
        identifier(self.model, "model")
        if re.fullmatch(r"[A-Z]{3}", self.currency) is None:
            raise CatalogueError("currency must have three uppercase letters")
        _url(self.source_url)
        _date(self.verified_at.isoformat())
        _price(self.price.input_per_1k)
        _price(self.price.output_per_1k)
        for tag in self.tags:
            identifier(tag, "capability tag")

    @property
    def observed_at(self) -> float:
        """Return midnight UTC on the date the source was verified."""
        return datetime.combine(self.verified_at, time.min, UTC).timestamp()

    @property
    def valid_until(self) -> float:
        """Return the exclusive expiry of a verified quote in UNIX seconds."""
        return self.observed_at + MAX_PRICE_AGE_DAYS * _SECONDS_PER_DAY

    def to_payload(self) -> dict[str, object]:
        """Return the version-one row fields in their wire representation."""
        return {
            "provider": self.provider,
            "model": self.model,
            "currency": self.currency,
            "input_per_1k": self.price.input_per_1k,
            "output_per_1k": self.price.output_per_1k,
            "source_url": self.source_url,
            "verified_at": self.verified_at.isoformat(),
            "tags": sorted(self.tags),
        }


@dataclass(frozen=True)
class ModelCatalogue:
    """Immutable quotes indexed by exact provider and model identity."""

    rows: tuple[CatalogueRow, ...]
    _index: Mapping[tuple[str, str], CatalogueRow] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Build the lookup index and reject ambiguous duplicate rows."""
        index = {(row.provider, row.model): row for row in self.rows}
        if len(index) != len(self.rows):
            raise CatalogueError("duplicate provider and model in the catalogue")
        object.__setattr__(self, "_index", MappingProxyType(index))

    def find(self, provider: str, model: str) -> CatalogueRow | None:
        """Return the quote for an exact pair, without alias or provider fallback."""
        return self._index.get((provider, model))

    def invalid_dates(self, *, now: float) -> tuple[CatalogueRow, ...]:
        """Return rows that are expired or dated later than the supplied instant."""
        return tuple(row for row in self.rows if not row.observed_at <= now < row.valid_until)

    def to_payload(self) -> dict[str, object]:
        """Return the version-one catalogue for file storage or display."""
        return {"schema": MODEL_CATALOGUE_SCHEMA, "rows": [row.to_payload() for row in self.rows]}


def read_model_catalogue(payload: object) -> ModelCatalogue:
    """Validate a decoded version-one catalogue and preserve its row order."""
    obj = object_fields(payload, "catalogue")
    if obj.keys() != {"schema", "rows"} or obj["schema"] != MODEL_CATALOGUE_SCHEMA:
        raise CatalogueError(f"expected a {MODEL_CATALOGUE_SCHEMA} document with rows")
    rows = obj["rows"]
    if not isinstance(rows, list):
        raise CatalogueError("catalogue rows must be an array")
    return ModelCatalogue(tuple(_read_row(row) for row in rows))


def object_fields(payload: object, label: str) -> dict[str, object]:
    """Validate the object boundary before extracting its string-keyed fields."""
    if not isinstance(payload, dict) or not all(isinstance(key, str) for key in payload):
        raise CatalogueError(f"{label} must be an object with string keys")
    return cast(dict[str, object], payload)


def identifier(value: object, label: str) -> str:
    """Validate a nonempty literal identifier without whitespace or controls."""
    if (
        not isinstance(value, str)
        or not value
        or not value.isprintable()
        or any(ch.isspace() for ch in value)
    ):
        raise CatalogueError(f"{label} must be a nonempty identifier")
    return value


def _read_row(payload: object) -> CatalogueRow:
    """Parse one quote with strict required fields and lossless provenance."""
    obj = object_fields(payload, "catalogue row")
    if not _REQUIRED_ROW_FIELDS <= obj.keys() <= _REQUIRED_ROW_FIELDS | {"tags"}:
        raise CatalogueError("catalogue row fields do not match version one")
    return CatalogueRow(
        provider=identifier(obj["provider"], "provider"),
        model=identifier(obj["model"], "model"),
        price=ModelPrice(_price(obj["input_per_1k"]), _price(obj["output_per_1k"])),
        currency=identifier(obj["currency"], "currency"),
        source_url=identifier(obj["source_url"], "source URL"),
        verified_at=_date(obj["verified_at"]),
        tags=_tags(obj.get("tags", [])),
    )


def _price(value: object) -> float:
    """Require finite, nonnegative token prices without accepting booleans."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CatalogueError("token prices must be finite nonnegative numbers")
    try:
        price = float(value)
    except OverflowError as error:
        raise CatalogueError("token price is out of range") from error
    if not math.isfinite(price) or price < 0:
        raise CatalogueError("token prices must be finite nonnegative numbers")
    return price


def _url(value: object) -> str:
    """Validate explicit HTTPS provenance without embedded credentials."""
    text = identifier(value, "source URL")
    try:
        source = urlsplit(text)
        port = source.port
        if source.scheme == "https" and source.hostname and source.username is None and port != 0:
            return text
    except ValueError as error:
        raise CatalogueError("source URL must be an absolute HTTPS URL") from error
    raise CatalogueError("source URL must be an absolute HTTPS URL without user information")


def _date(value: object) -> date:
    """Read precisely a UTC calendar date in YYYY-MM-DD form."""
    text = identifier(value, "verification date")
    try:
        verified = date.fromisoformat(text)
        if text == verified.isoformat():
            return verified
    except ValueError as error:
        raise CatalogueError("verification date must be YYYY-MM-DD") from error
    raise CatalogueError("verification date must be YYYY-MM-DD")


def _tags(value: object) -> frozenset[str]:
    """Read capability identifiers supplied as an array."""
    if not isinstance(value, list):
        raise CatalogueError("capability tags must be an array")
    return frozenset(identifier(item, "capability tag") for item in value)
