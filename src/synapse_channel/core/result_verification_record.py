# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the result-verification record, owned by the core
"""The record that keeps communication, effect and result apart.

The record type lives in the core because the hub validates and journals
verification records (operation records). The verifiers that produce it read
the world and stay in :mod:`synapse_channel.result_verification`, which
re-exports this type unchanged.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

SCHEMA = "synapse.result-verification.v1"
"""Version 1 of the result-verification record (operation-wide)."""

SCHEMA_V2 = "synapse.result-verification.v2"
"""Version 2 of the result-verification record (attempt-scoped)."""

_ATTEMPT_ID = re.compile(r"[0-9a-f]{32}")
EFFECTS = frozenset({"observed", "absent", "unknown"})
RESULTS = frozenset({"verified", "not_verified", "not_checked"})


def is_valid_verification_attempt_id(value: object) -> bool:
    """Return whether ``value`` is a valid 32-hex lower-case attempt identifier."""
    return isinstance(value, str) and _ATTEMPT_ID.fullmatch(value) is not None


def parse_journal_verification_scope(payload: Mapping[str, Any]) -> tuple[bool, str | None]:
    """Classify one journalled ``operation_verified`` row as v1, v2, or malformed.

    A row with neither ``schema`` nor ``attempt_id`` is v1 (``(True, None)``).
    A row with ``schema == SCHEMA_V2`` and a valid 32-hex lower-case
    ``attempt_id`` is v2 (``(True, attempt_id)``). Any other combination —
    including a v2 schema without an id, an id without a schema, a malformed id,
    or any other schema — is malformed (``(False, None)``) and skipped.
    """
    has_schema = "schema" in payload
    has_attempt = "attempt_id" in payload
    if not has_schema and not has_attempt:
        return True, None
    attempt_id = payload.get("attempt_id")
    if (
        has_schema
        and has_attempt
        and payload.get("schema") == SCHEMA_V2
        and isinstance(attempt_id, str)
        and _ATTEMPT_ID.fullmatch(attempt_id) is not None
    ):
        return True, attempt_id
    return False, None


@dataclass(frozen=True, slots=True)
class ResultVerification:
    """One verifier's account of communication, effect and result, kept apart."""

    operation_id: str
    verifier: str
    communication: str
    effect: str
    result: str
    observation: str
    evidence: Mapping[str, str] = field(default_factory=dict)
    attempt_id: str | None = None

    def __post_init__(self) -> None:
        """Refuse combinations that would blur the three facts or carry a bad attempt id."""
        if self.effect not in EFFECTS or self.result not in RESULTS:
            raise ValueError("unknown effect or result state")
        if self.result == "verified" and self.effect != "observed":
            raise ValueError("a result is verified only from an observed effect")
        if self.attempt_id is not None and not is_valid_verification_attempt_id(self.attempt_id):
            raise ValueError("attempt_id must be 32 lower-case hex digits")

    @property
    def verified(self) -> bool:
        """Return whether the requested result itself was verified."""
        return self.result == "verified"

    def to_json(self) -> dict[str, object]:
        """Return the JSON record: v1 when ``attempt_id`` is ``None``, else v2."""
        document: dict[str, object] = {
            "schema": SCHEMA if self.attempt_id is None else SCHEMA_V2,
            "operation_id": self.operation_id,
            "verifier": self.verifier,
            "communication": self.communication,
            "effect": self.effect,
            "result": self.result,
            "observation": self.observation,
            "evidence": dict(self.evidence),
        }
        if self.attempt_id is not None:
            document["attempt_id"] = self.attempt_id
        return document


def verification_from_json(document: object) -> ResultVerification:
    """Decode one ``synapse.result-verification.v1`` or ``v2`` record.

    A v1 record carries no ``attempt_id`` key. A v2 record carries
    ``attempt_id`` matching ``[0-9a-f]{32}``. Any other shape — a v1 record
    with ``attempt_id``, a v2 record without it, an invalid attempt id, or an
    unknown schema — is refused. The record's own rules apply (a ``verified``
    result needs an ``observed`` effect), and evidence values must be text.

    Parameters
    ----------
    document : object
        The decoded JSON record.

    Returns
    -------
    ResultVerification
        The validated record.

    Raises
    ------
    ValueError
        If the document is not a valid v1 or v2 record or a field has the wrong
        type. Rejected values are not echoed.
    """
    if not isinstance(document, Mapping):
        raise ValueError("a verification record must be a JSON object")
    schema = document.get("schema")
    if schema == SCHEMA:
        if "attempt_id" in document:
            raise ValueError(f"a {SCHEMA} record cannot carry attempt_id")
        attempt_id: str | None = None
    elif schema == SCHEMA_V2:
        raw_attempt = document.get("attempt_id")
        if not isinstance(raw_attempt, str) or _ATTEMPT_ID.fullmatch(raw_attempt) is None:
            raise ValueError(f"a {SCHEMA_V2} record requires a 32-hex lower-case attempt_id")
        attempt_id = raw_attempt
    else:
        raise ValueError(f"the record is not a {SCHEMA} or {SCHEMA_V2} record")
    texts: dict[str, str] = {}
    for key in ("operation_id", "verifier", "communication", "effect", "result", "observation"):
        value = document.get(key)
        if not isinstance(value, str) or not value:
            raise ValueError(f"verification record field {key} must be non-empty text")
        texts[key] = value
    evidence = document.get("evidence", {})
    if not isinstance(evidence, Mapping) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in evidence.items()
    ):
        raise ValueError("verification evidence must map text to text")
    return ResultVerification(
        texts["operation_id"],
        texts["verifier"],
        texts["communication"],
        texts["effect"],
        texts["result"],
        texts["observation"],
        dict(evidence),
        attempt_id,
    )
