# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — rights checks for strict REMANENTIA recall
"""Decide whether served REMANENTIA hits may enter a participant's memory context.

REMANENTIA's ``POST /recall`` is advisory: it can still answer after a caller's
project identity, scope or source grant is removed, and its contract calls every
served event ``unqualified``. Strict recall therefore admits a hit only when, at
the time of the turn:

1. the recall was recorded, and ``GET /recall/events/{id}`` still serves the same
   binding, query and response, for a principal whose scope names the source;
2. the hit's typed identity (its kind and name) maps to exactly one
   operator-pinned original, and ``GET /recall/sources`` still returns bytes with
   the pinned SHA-256;
3. the hit's snippet occurs exactly once in that original's bytes, which fixes the
   byte range the hit is bound to.

A hit without a mapping or a unique range is dropped; a recall whose event or
pinned source is refused abstains. Hits never carry permission. The functions here
are pure; the HTTP client performs the requests.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import cast

from synapse_channel.participants.remanentia_dialects import RecalledEntry

RECALL_CONTRACT_VERSION = "source-bound-recall-v3"
RECALL_EVENT_KIND = "served_recall_v3"
BINDING_FIELDS = frozenset(
    {"recall_event_id", "original_query", "querying_by", "found", "source_snapshot_status"}
)
_EVENT_ID = re.compile(r"recall-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SOURCE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_SOURCE_VERSION = re.compile(r"sha256:[0-9a-f]{64}")
_KIND = re.compile(r"[a-z][a-z0-9_-]{0,31}")


@dataclass(frozen=True)
class OriginalSourceRef:
    """One operator-pinned REMANENTIA original source.

    Attributes
    ----------
    source_id : str
        The registry selector: 1-128 letters, digits, ``.``, ``_`` or ``-``.
    source_version : str
        ``sha256:`` and the lowercase hex digest of the original bytes. Core pins the
        version to the content digest, so the server is never the only witness.
    """

    source_id: str
    source_version: str

    def __post_init__(self) -> None:
        """Refuse selectors the client cannot pin or that would alter a URL."""
        if not isinstance(self.source_id, str) or _SOURCE_ID.fullmatch(self.source_id) is None:
            raise ValueError("memory source id must be 1-128 letters, digits, '.', '_' or '-'")
        if (
            not isinstance(self.source_version, str)
            or _SOURCE_VERSION.fullmatch(self.source_version) is None
        ):
            raise ValueError("memory source version must be sha256: and 64 lowercase hex digits")

    @property
    def digest(self) -> str:
        """Return the pinned lowercase hex SHA-256 of the original bytes."""
        return self.source_version.removeprefix("sha256:")


@dataclass(frozen=True)
class SourceMapping:
    """Bind one typed result identity to the single original it may come from.

    Attributes
    ----------
    kind : str
        The served entry kind, such as ``trace`` or ``semantic``.
    name : str
        The served entry name or path, compared exactly.
    source : OriginalSourceRef
        The pinned original.
    """

    kind: str
    name: str
    source: OriginalSourceRef

    def __post_init__(self) -> None:
        """Refuse an empty or control-bearing identity."""
        if not isinstance(self.kind, str) or _KIND.fullmatch(self.kind) is None:
            raise ValueError("memory source kind must be a lowercase word")
        if (
            not isinstance(self.name, str)
            or not self.name.strip()
            or any(ord(character) < 32 or ord(character) == 127 for character in self.name)
        ):
            raise ValueError("memory source name must be non-empty text without controls")

    @classmethod
    def parse(cls, text: str) -> SourceMapping:
        """Read ``KIND:NAME=SOURCE_ID@sha256:HEX`` as given on the command line.

        Parameters
        ----------
        text : str
            The operator's mapping; ``NAME`` may itself contain ``:`` or ``=``.

        Returns
        -------
        SourceMapping
            The validated mapping.

        Raises
        ------
        ValueError
            If a separator is missing or a part is invalid.
        """
        kind, colon, rest = text.partition(":")
        name, equals, reference = rest.rpartition("=")
        source_id, at, source_version = reference.partition("@")
        if not colon or not equals or not at:
            raise ValueError("memory source must be KIND:NAME=SOURCE_ID@sha256:HEX")
        return cls(kind=kind, name=name, source=OriginalSourceRef(source_id, source_version))


def source_index(mappings: tuple[SourceMapping, ...]) -> dict[tuple[str, str], OriginalSourceRef]:
    """Return the typed-identity index of the mappings, refusing a repeated identity.

    Parameters
    ----------
    mappings : tuple[SourceMapping, ...]
        The operator's mappings.

    Returns
    -------
    dict[tuple[str, str], OriginalSourceRef]
        The pinned original for each ``(kind, name)``.

    Raises
    ------
    ValueError
        If one identity is mapped twice, which would make its source ambiguous.
    """
    index: dict[tuple[str, str], OriginalSourceRef] = {}
    for mapping in mappings:
        key = (mapping.kind, mapping.name)
        if key in index:
            raise ValueError("a memory source identity may be mapped only once")
        index[key] = mapping.source
    return index


def canonical_json(value: object) -> bytes:
    """Return sorted compact UTF-8 JSON, the form events are compared in.

    Parameters
    ----------
    value : object
        A decoded JSON value.

    Returns
    -------
    bytes
        The canonical bytes; an integer and a float stay distinct, as do booleans.
    """
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def recorded_binding(payload: dict[str, object], query: str) -> dict[str, object] | None:
    """Return the recall's public event binding when it can be trusted, else ``None``.

    Parameters
    ----------
    payload : dict[str, object]
        The decoded JSON response of ``POST /recall``.
    query : str
        The exact query of the request.

    Returns
    -------
    dict[str, object] | None
        The five-field binding of a recorded recall of ``query`` that found
        material; ``None`` for disabled, failed or uncertain recording or any other
        binding.
    """
    if payload.get("recall_contract") != RECALL_CONTRACT_VERSION:
        return None
    binding = payload.get("recall_binding")
    if payload.get("recall_recording") != "recorded" or not isinstance(binding, dict):
        return None
    fields = cast(dict[str, object], binding)
    event_id = fields.get("recall_event_id")
    querying_by = fields.get("querying_by")
    if (
        set(fields) != BINDING_FIELDS
        or not isinstance(event_id, str)
        or _EVENT_ID.fullmatch(event_id) is None
        or fields.get("original_query") != query
        or fields.get("found") is not True
        or not isinstance(querying_by, str)
        or not querying_by.strip()
        or not isinstance(fields.get("source_snapshot_status"), str)
    ):
        return None
    return fields


def event_matches(
    event: object,
    binding: dict[str, object],
    served: dict[str, object],
    source_ids: frozenset[str],
) -> bool:
    """Return whether a stored event is the recall just served, under current scope.

    Parameters
    ----------
    event : object
        The decoded JSON body of ``GET /recall/events/{id}``.
    binding : dict[str, object]
        The trusted binding of the ``POST /recall`` response.
    served : dict[str, object]
        The served response without its custody fields.
    source_ids : frozenset[str]
        The pinned source ids the admitted hits would come from.

    Returns
    -------
    bool
        ``True`` only for the expected event kind and contract, all five binding
        fields and the served response equal in canonical JSON (so ``1`` or ``1.0``
        never stands for ``true``), and a principal of the same querying identity
        whose scope names every source id.
    """
    if not isinstance(event, dict):
        return False
    stored = cast(dict[str, object], event)
    principal = stored.get("principal")
    if (
        stored.get("kind") != RECALL_EVENT_KIND
        or stored.get("contract_version") != RECALL_CONTRACT_VERSION
        or any(
            canonical_json(stored.get(key)) != canonical_json(binding[key])
            for key in BINDING_FIELDS
        )
        or canonical_json(stored.get("served_response")) != canonical_json(served)
        or not isinstance(principal, dict)
    ):
        return False
    scope = cast(dict[str, object], principal).get("source_ids")
    return (
        cast(dict[str, object], principal).get("querying_by") == binding["querying_by"]
        and isinstance(scope, list)
        and source_ids <= {value for value in scope if isinstance(value, str)}
    )


def pinned_bytes_match(source: OriginalSourceRef, body: bytes, header_digest: str | None) -> bool:
    """Return whether returned original bytes, and their header, match the pin.

    Parameters
    ----------
    source : OriginalSourceRef
        The pinned original.
    body : bytes
        The bytes ``GET /recall/sources`` returned.
    header_digest : str | None
        The response's ``X-Content-SHA256`` header, which must agree when present.

    Returns
    -------
    bool
        ``True`` when the bytes hash to the pinned digest and the header agrees.
    """
    digest = hashlib.sha256(body).hexdigest()
    return digest == source.digest and header_digest in (None, digest)


def bound_range(entry: RecalledEntry, original: bytes) -> tuple[int, int] | None:
    """Return the unique byte range of the entry's snippet in the original.

    Parameters
    ----------
    entry : RecalledEntry
        One served entry.
    original : bytes
        The verified bytes of the original its identity maps to.

    Returns
    -------
    tuple[int, int] | None
        ``(start, end)`` of the snippet's UTF-8 bytes when they occur exactly once;
        ``None`` when they are absent or repeated, which leaves the binding ambiguous.
    """
    snippet = entry.snippet.encode("utf-8")
    start = original.find(snippet)
    if not snippet or start < 0 or original.find(snippet, start + 1) >= 0:
        return None
    return start, start + len(snippet)
