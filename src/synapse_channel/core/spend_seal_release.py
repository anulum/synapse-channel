# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — seal-based no-effect spend reservation release validation
"""Validate operation seals that prove an attempt can have no effect, releasing spend exposure.

A reservation bound to an ``attempt_id`` keeps counting against the pool bound even
after ``expires_at``. Only a settlement, an operator reconciliation, or a verified
operation seal for that exact ``attempt_id`` (where :func:`seal_mismatch` returns
``None``, regardless of ``stop_seq``) releases its remaining exposure. Legacy or
unbound grants carrying an empty ``attempt_id`` can never be released by seal.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_seals import SealRecord, decode_seal, seal_mismatch
from synapse_channel.core.spend_pool import SpendPoolError, token

if TYPE_CHECKING:
    from synapse_channel.core.persistence import EventStore

_RELEASE_FIELDS = frozenset({"pool_id", "reservation_id", "operation_id", "intent_sha256", "seal"})
_HEX64 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class SealReleaseRequest:
    """Validated request to release one attempt-bound reservation via its operation seal."""

    pool_id: str
    reservation_id: str
    operation_id: str
    intent_sha256: str
    seal: SealRecord

    def event_body(self) -> dict[str, Any]:
        """Return the durable spend-ledger event body for ``release_no_effect``."""
        body: dict[str, Any] = {
            "reservation_id": self.reservation_id,
            "attempt_id": self.seal.attempt_id,
            "operation_id": self.operation_id,
            "marker_ref": self.seal.marker_ref,
            "object_format": self.seal.object_format,
            "marker_object": self.seal.marker_object,
            "observation": self.seal.observation,
        }
        if self.seal.stop_seq is not None:
            body["stop_seq"] = self.seal.stop_seq
        return body


def parse_seal_release_request(document: object) -> SealReleaseRequest:
    """Validate ``document`` and verify the embedded operation seal cryptographically.

    Parameters
    ----------
    document : object
        Untrusted release request document.

    Returns
    -------
    SealReleaseRequest
        The verified request.

    Raises
    ------
    ValueError
        When any field is missing/malformed or ``seal_mismatch`` refuses the seal.
    """
    if not isinstance(document, Mapping) or set(document) != _RELEASE_FIELDS:
        raise ValueError("a seal release has exactly the documented fields")
    try:
        pool_id = token(document["pool_id"], "pool_id")
        reservation_id = token(document["reservation_id"], "reservation_id")
        operation_id = token(document["operation_id"], "operation_id")
    except SpendPoolError as exc:
        raise ValueError(str(exc)) from exc
    intent_sha256 = document["intent_sha256"]
    if not isinstance(intent_sha256, str) or _HEX64.fullmatch(intent_sha256) is None:
        raise ValueError("intent_sha256 must be a 64-character lowercase hex digest")
    seal = decode_seal(document["seal"])
    if seal_mismatch(seal, operation_id=operation_id, intent_sha256=intent_sha256) is not None:
        raise ValueError("seal does not match the attempt's sealed marker")
    return SealReleaseRequest(
        pool_id=pool_id,
        reservation_id=reservation_id,
        operation_id=operation_id,
        intent_sha256=intent_sha256,
        seal=seal,
    )


_SEAL_KEYS = (
    "attempt_id",
    "marker_ref",
    "object_format",
    "marker_object",
    "observation",
    "stop_seq",
)


def _extract_seal_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Extract the ``SealRecord`` fields written at top level on ``OPERATION_SEALED`` rows."""
    return {key: payload[key] for key in _SEAL_KEYS if key in payload}


def find_journal_seal_document(
    journal: EventStore,
    *,
    pool_id: str,
    reservation_id: str,
    attempt_id: str,
) -> dict[str, Any] | None:
    """Locate a valid kept ``OPERATION_SEALED`` row in ``journal`` for ``attempt_id``.

    Any kept seal for ``attempt_id`` whose :func:`seal_mismatch` against the
    declared operation's ``intent_sha256`` returns ``None`` qualifies, whether
    or not it carries a ``stop_seq``.
    """
    if not attempt_id:
        return None
    declared_intents: dict[str, str] = {}
    for event in journal.iter_events():
        if event.kind == EventKind.OPERATION_DECLARED:
            op_id = event.payload.get("operation_id")
            intent = event.payload.get("intent_sha256")
            if isinstance(op_id, str) and isinstance(intent, str):
                declared_intents[op_id] = intent
        elif event.kind == EventKind.OPERATION_SEALED:
            op_id = event.payload.get("operation_id")
            if not isinstance(op_id, str):
                continue
            intent_sha256 = declared_intents.get(op_id)
            if intent_sha256 is None:
                continue
            try:
                seal = decode_seal(_extract_seal_payload(event.payload))
            except ValueError:
                continue
            if seal.attempt_id != attempt_id:
                continue
            if seal_mismatch(seal, operation_id=op_id, intent_sha256=intent_sha256) is None:
                return {
                    "pool_id": pool_id,
                    "reservation_id": reservation_id,
                    "operation_id": op_id,
                    "intent_sha256": intent_sha256,
                    "seal": seal.to_payload(),
                }
    return None
