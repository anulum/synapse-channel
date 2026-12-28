# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — what one governed run may do, written before the run
"""Check the registration record of one governed run (``synapse.run-registration.v1``).

The record names the change, the persons, the original documents and the limits of a
run before anything happens. A task takes it as its intake document, and the hub keeps
the SHA-256 of its canonical form. Whoever judges or keeps the result compares its own
part with the same bytes, so the hub refuses a record that a later reader could not use:
one with a missing field, an unknown one or a value of another form.

The contract is closed. Unlike the other shared contracts it ignores no unknown field,
because a field that nobody reads would look like a limit that somebody enforces.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from synapse_channel.core.aef_canonical import IJSON_MAX_INTEGER

RUN_REGISTRATION_CONTRACT: Final[str] = "synapse.run-registration.v1"
"""Contract identifier of the registration record of one governed run."""

RUN_ROLES: Final[tuple[str, ...]] = (
    "producer",
    "executor",
    "reviewer",
    "approver",
    "observer",
    "admission",
    "custodian",
)
"""The duties of a run; the record names one hub identity for each of them."""

RUN_ATTEMPTS_LIMIT: Final[int] = 2
"""The most attempts that a record may allow."""

__all__ = [
    "RUN_ATTEMPTS_LIMIT",
    "RUN_REGISTRATION_CONTRACT",
    "RUN_ROLES",
    "run_registration_fault",
]

_Check = Callable[[object], bool]
_Fields = Mapping[str, _Check]
_Shape = Mapping[str, _Check | _Fields]

_TEXT_LIMIT = 256


def _matching(pattern: str) -> _Check:
    """Return a check for text of at most 256 characters that has the whole pattern."""
    compiled = re.compile(pattern)

    def check(value: object) -> bool:
        return (
            isinstance(value, str)
            and len(value) <= _TEXT_LIMIT
            and compiled.fullmatch(value) is not None
        )

    return check


def _between(least: int, most: int) -> _Check:
    """Return a check for a whole number in a closed range; a truth value is none."""

    def check(value: object) -> bool:
        return type(value) is int and least <= value <= most

    return check


def _exactly(text: str) -> _Check:
    """Return a check for one fixed text."""

    def check(value: object) -> bool:
        return isinstance(value, str) and value == text

    return check


_text = _matching(r"(?s:.+)")
_digest = _matching(r"[0-9a-f]{64}")
_commit = _matching(r"[0-9a-f]{40}|[0-9a-f]{64}")
_identity = _matching(r"[^/\s]+/[^/\s]+")

_RECORD: Final[_Shape] = {
    "contract": _exactly(RUN_REGISTRATION_CONTRACT),
    "run_id": _text,
    "level": _exactly("cooperative"),
    "hub_id": _text,
    "trust_root": {"sha256": _digest, "expires_at_ms": _between(1, IJSON_MAX_INTEGER)},
    "task_id": _text,
    "plan_item": _text,
    "plan": {
        "changeset_jcs_sha256": _digest,
        "definition_sha256": _digest,
        "attestation_sha256": _digest,
        "changeset_sha256": _digest,
    },
    "operation_id": _text,
    "intent_sha256": _digest,
    "rules": _text,
    "candidate": {"id": _commit, "sha256": _digest},
    "acceptance": {"id": _text, "sha256": _digest},
    "procedure": {"id": _text, "version": _text, "sha256": _digest},
    "roles": dict.fromkeys(RUN_ROLES, _identity),
    "custody": {
        "contract_version": _text,
        "workflow_id": _text,
        "tenant_id": _text,
        "project_id": _text,
        "principal_id": _text,
        "max_request_bytes": _between(1, IJSON_MAX_INTEGER),
    },
    "limits": {"attempts": _between(1, RUN_ATTEMPTS_LIMIT)},
}


def run_registration_fault(record: Mapping[str, Any]) -> str | None:
    """Return what makes ``record`` no registration of a run, or ``None`` when it is one.

    Parameters
    ----------
    record : Mapping[str, Any]
        The document, read from JSON.

    Returns
    -------
    str | None
        A sentence part that names the place by the contract's own field names, for
        example ``roles.reviewer is missing``. A name that the contract does not know is
        not repeated, because it is text of the caller.
    """
    return _fault(record, _RECORD, "")


def _fault(value: object, shape: _Shape, place: str) -> str | None:
    """Return the first fault of one object against its shape."""
    if not isinstance(value, Mapping):
        return f"{place} must be an object"
    if not value.keys() <= shape.keys():
        return f"{place or 'it'} holds a field that the contract does not name"
    for name, wanted in shape.items():
        at = f"{place}.{name}" if place else name
        if name not in value:
            return f"{at} is missing"
        if isinstance(wanted, Mapping):
            inner = _fault(value[name], wanted, at)
            if inner is not None:
                return inner
        elif not wanted(value[name]):
            return f"{at} has a value that the contract does not allow"
    return None
