# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the four requests about the settlement of an attempt
"""Decode the requests that admit, retain, withdraw and read a settlement.

The fields of each request are a closed set. A field that a request does not
know is refused as a missing one is, so a caller learns that the hub did not
understand it instead of believing that it did.

No field states who the caller is, whether it is authenticated or which intent
the attempt was opened for. The hub knows all three itself.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from synapse_channel.core.errors import SynapseError

VERDICT_ADMITTED = "admitted"
VERDICT_REFUSED = "refused"
ADMISSION_VERDICTS = frozenset({VERDICT_ADMITTED, VERDICT_REFUSED})

MAX_KEY = 256
"""Longest ``idem_key``, in characters."""

MAX_WITHDRAWAL_REASON = 512
"""Longest reason of a withdrawal, in characters."""

MAX_INTEGER = 2**53 - 1
"""Largest integer that every reader of the row's canonical bytes keeps exactly."""

ENVELOPE_FIELDS = frozenset(
    {"sender", "target", "type", "payload", "timestamp", "auth", "signature", "token"}
)
"""What the connection adds to every frame; these fields say nothing about a settlement."""

_TASK = re.compile(r"[^\x00-\x1f\x7f]{1,256}")
_OPERATION_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_CANDIDATE = re.compile(r"commit:[0-9a-f]{40}")
_CUSTODY_ID = re.compile(r"result-[0-9a-f]{32}")
_REFUSAL_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}")


class SettlementRequestError(SynapseError, ValueError):
    """Raised when a settlement request is malformed."""

    code = "settlement_request"


@dataclass(frozen=True)
class AdmissionRequest:
    """One decoded ``operation_admission`` frame."""

    task_id: str
    operation_id: str
    attempt_id: str
    observation_seq: int
    admission_index: int
    parent_generation: int
    verdict: str
    reason: str
    evidence_bundle_sha256: str
    statement_sha256: str
    idem_key: str


@dataclass(frozen=True)
class CustodyRequest:
    """One decoded ``operation_custody`` frame."""

    task_id: str
    operation_id: str
    attempt_id: str
    admission_sha256: str
    candidate_id: str
    custody_id: str
    manifest_sha256: str
    request_sha256: str
    idem_key: str


@dataclass(frozen=True)
class WithdrawalRequest:
    """One decoded ``operation_custody_withdrawal`` frame."""

    task_id: str
    operation_id: str
    attempt_id: str
    admission_sha256: str
    reason: str
    idem_key: str


@dataclass(frozen=True)
class SettlementQuery:
    """One decoded ``operation_settlement`` frame, which changes nothing."""

    operation_id: str
    attempt_id: str


def _closed(data: Mapping[str, Any], fields: tuple[str, ...]) -> None:
    """Refuse a frame that lacks a field of the request or carries another one."""
    given = {key for key in data if key not in ENVELOPE_FIELDS}
    missing = [name for name in fields if name not in given]
    if missing:
        raise SettlementRequestError(f"the request lacks {', '.join(missing)}")
    if len(given) != len(fields):
        raise SettlementRequestError("the request carries a field that it does not know")


def _matched(data: Mapping[str, Any], label: str, form: re.Pattern[str], description: str) -> str:
    """Return the text field ``label`` when the whole of it has the form."""
    value = data[label]
    if not isinstance(value, str) or form.fullmatch(value) is None:
        raise SettlementRequestError(f"{label} must be {description}")
    return value


def _digest(data: Mapping[str, Any], label: str) -> str:
    return _matched(data, label, _HEX64, "64 lower-case hexadecimal digits")


def _text(data: Mapping[str, Any], label: str, limit: int) -> str:
    """Return a text of 1 to ``limit`` characters without control characters."""
    value = data[label]
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise SettlementRequestError(f"{label} must be text of 1 to {limit} characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise SettlementRequestError(f"{label} cannot contain control characters")
    return value


def _integer(data: Mapping[str, Any], label: str, least: int) -> int:
    value = data[label]
    if isinstance(value, bool) or not isinstance(value, int) or not least <= value <= MAX_INTEGER:
        raise SettlementRequestError(f"{label} must be an integer of {least} or more")
    return value


def _named_attempt(data: Mapping[str, Any]) -> tuple[str, str]:
    operation_id = _matched(
        data, "operation_id", _OPERATION_ID, "an operation id of 1 to 128 characters"
    )
    return operation_id, _matched(data, "attempt_id", _HEX32, "32 lower-case hexadecimal digits")


def _task(data: Mapping[str, Any]) -> str:
    return _matched(data, "task_id", _TASK, "text of 1 to 256 characters")


def _verdict(data: Mapping[str, Any]) -> tuple[str, str]:
    """Return the verdict and its reason; only a refusal has one."""
    verdict, reason = data["verdict"], data["reason"]
    if not isinstance(verdict, str) or verdict not in ADMISSION_VERDICTS:
        raise SettlementRequestError("verdict must be admitted or refused")
    if verdict == VERDICT_ADMITTED:
        if reason != "":
            raise SettlementRequestError("an admitted attempt has the empty reason")
        return verdict, ""
    return verdict, _matched(
        data, "reason", _REFUSAL_REASON, "one lower-case word of 1 to 64 characters"
    )


def decode_admission_request(data: Mapping[str, Any]) -> AdmissionRequest:
    """Decode and validate one ``operation_admission`` frame.

    Parameters
    ----------
    data : Mapping[str, Any]
        Untrusted frame.

    Returns
    -------
    AdmissionRequest
        The decoded request. A malformed frame raises
        :class:`SettlementRequestError` with a sentence that names the field.
    """
    _closed(data, tuple(AdmissionRequest.__dataclass_fields__))
    operation_id, attempt_id = _named_attempt(data)
    verdict, reason = _verdict(data)
    return AdmissionRequest(
        task_id=_task(data),
        operation_id=operation_id,
        attempt_id=attempt_id,
        observation_seq=_integer(data, "observation_seq", 1),
        admission_index=_integer(data, "admission_index", 0),
        parent_generation=_integer(data, "parent_generation", 0),
        verdict=verdict,
        reason=reason,
        evidence_bundle_sha256=_digest(data, "evidence_bundle_sha256"),
        statement_sha256=_digest(data, "statement_sha256"),
        idem_key=_text(data, "idem_key", MAX_KEY),
    )


def decode_custody_request(data: Mapping[str, Any]) -> CustodyRequest:
    """Decode and validate one ``operation_custody`` frame.

    Parameters
    ----------
    data : Mapping[str, Any]
        Untrusted frame.

    Returns
    -------
    CustodyRequest
        The decoded request. A malformed frame raises
        :class:`SettlementRequestError` with a sentence that names the field.
    """
    _closed(data, tuple(CustodyRequest.__dataclass_fields__))
    operation_id, attempt_id = _named_attempt(data)
    return CustodyRequest(
        task_id=_task(data),
        operation_id=operation_id,
        attempt_id=attempt_id,
        admission_sha256=_digest(data, "admission_sha256"),
        candidate_id=_matched(
            data, "candidate_id", _CANDIDATE, "commit: and 40 lower-case hexadecimal digits"
        ),
        custody_id=_matched(
            data, "custody_id", _CUSTODY_ID, "result- and 32 lower-case hexadecimal digits"
        ),
        manifest_sha256=_digest(data, "manifest_sha256"),
        request_sha256=_digest(data, "request_sha256"),
        idem_key=_text(data, "idem_key", MAX_KEY),
    )


def decode_withdrawal_request(data: Mapping[str, Any]) -> WithdrawalRequest:
    """Decode and validate one ``operation_custody_withdrawal`` frame.

    Parameters
    ----------
    data : Mapping[str, Any]
        Untrusted frame.

    Returns
    -------
    WithdrawalRequest
        The decoded request. A malformed frame raises
        :class:`SettlementRequestError` with a sentence that names the field.
    """
    _closed(data, tuple(WithdrawalRequest.__dataclass_fields__))
    operation_id, attempt_id = _named_attempt(data)
    return WithdrawalRequest(
        task_id=_task(data),
        operation_id=operation_id,
        attempt_id=attempt_id,
        admission_sha256=_digest(data, "admission_sha256"),
        reason=_text(data, "reason", MAX_WITHDRAWAL_REASON),
        idem_key=_text(data, "idem_key", MAX_KEY),
    )


def decode_settlement_query(data: Mapping[str, Any]) -> SettlementQuery:
    """Decode and validate one ``operation_settlement`` frame.

    Parameters
    ----------
    data : Mapping[str, Any]
        Untrusted frame.

    Returns
    -------
    SettlementQuery
        The decoded request. A malformed frame raises
        :class:`SettlementRequestError` with a sentence that names the field.
    """
    _closed(data, tuple(SettlementQuery.__dataclass_fields__))
    operation_id, attempt_id = _named_attempt(data)
    return SettlementQuery(operation_id=operation_id, attempt_id=attempt_id)
