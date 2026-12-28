# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the intent of a declared operation, as its approver reads it
"""Give back the exact text of the intent that an operation was declared with.

An approval names the SHA-256 of an intent. Whoever approves has to read the text
behind that digest, not a summary by the party that asks. The journal row of the
declaration keeps the intent, so the hub reads that row again when somebody asks,
writes the intent canonically (RFC 8785) and computes the digest once more. It gives
the text only when the digest is the declared one. Nothing is kept in memory.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from synapse_channel.core.aef_canonical import AefCanonicalizationError, canonical_json
from synapse_channel.core.journal import EventKind

if TYPE_CHECKING:
    from synapse_channel.core.persistence import EventStore

INTENT_ABSENT = "no_intent"
"""The operation was declared without an intent."""

INTENT_UNREADABLE = "row_unreadable"
"""The journal does not give back the row of the declaration, or no intent in it."""

INTENT_CHANGED = "digest_mismatch"
"""The intent in the row is not the one that was declared."""


@dataclass(frozen=True)
class DeclaredIntent:
    """The text of an intent, or why there is none.

    Attributes
    ----------
    text : str
        The canonical text; empty when it is refused.
    refusal : str, default=""
        :data:`INTENT_ABSENT`, :data:`INTENT_UNREADABLE` or :data:`INTENT_CHANGED`;
        empty when the text is given.
    """

    text: str
    refusal: str = ""


def read_declared_intent(store: EventStore, seq: int, digest: str | None) -> DeclaredIntent:
    """Read the intent of the declaration at ``seq`` and hold it to ``digest``.

    Parameters
    ----------
    store : EventStore
        The journal of the hub.
    seq : int
        Sequence of the declaration's row.
    digest : str | None
        SHA-256 of the intent as it was declared; ``None`` without an intent.

    Returns
    -------
    DeclaredIntent
        The text whose digest is ``digest``, or the reason why none is given.
    """
    if digest is None:
        return DeclaredIntent("", INTENT_ABSENT)
    rows = store.read_window(min_seq=seq, max_seq=seq, kinds=(EventKind.OPERATION_DECLARED,))
    document = rows[0].payload.get("intent") if rows else None
    if not isinstance(document, Mapping):
        return DeclaredIntent("", INTENT_UNREADABLE)
    try:
        canonical = canonical_json(dict(document))
    except AefCanonicalizationError:
        return DeclaredIntent("", INTENT_CHANGED)
    if hashlib.sha256(canonical).hexdigest() != digest:
        return DeclaredIntent("", INTENT_CHANGED)
    return DeclaredIntent(canonical.decode("utf-8"))
