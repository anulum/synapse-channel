# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded read-only client for REMANENTIA's recall API
"""Optional stdlib HTTP implementation of the Participant memory protocol.

The client reads REMANENTIA's ``POST /recall`` in a named dialect and, in the
default strict mode, admits a hit only after the recall event and the configured
original sources pass the checks in :mod:`synapse_channel.participants.remanentia_custody`.
Advisory mode returns the served hits as they are and says so.
"""

from __future__ import annotations

import asyncio
import json
import math
from dataclasses import dataclass, field
from email.message import Message
from ipaddress import ip_address
from pathlib import Path
from typing import IO, Literal, NoReturn, cast
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from synapse_channel.core.protocol import loads_document
from synapse_channel.core.secret_files import SecretFileError, read_secret_file
from synapse_channel.participants.memory_contract import (
    MemoryHit,
    MemoryRecallResult,
)
from synapse_channel.participants.remanentia_custody import (
    OriginalSourceRef,
    SourceMapping,
    bound_range,
    event_matches,
    pinned_bytes_match,
    recorded_binding,
    source_index,
)
from synapse_channel.participants.remanentia_dialects import (
    DIALECTS,
    RecallDialect,
    RecalledEntry,
    served_entries,
    served_view,
)

DEFAULT_REQUEST_BYTES = 16 * 1024
DEFAULT_RESPONSE_BYTES = 1024 * 1024
MAX_TOKEN_BYTES = 8 * 1024
MAX_MEMORY_SOURCES = 16
RecallMode = Literal["strict", "advisory"]
RECALL_MODES: frozenset[str] = frozenset({"strict", "advisory"})


class _Refused(Exception):
    """An HTTP refusal of a custody read: current rights no longer cover it."""


class _NoRedirect(HTTPRedirectHandler):
    """Refuse redirects so a bearer credential never crosses origins."""

    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> None:
        """Return no redirected request; urllib raises a bounded HTTPError."""
        return None


def _endpoint(base_url: str) -> str:
    """Validate an origin-only URL and return that origin without a path."""
    if (
        not isinstance(base_url, str)
        or not base_url.strip()
        or base_url != base_url.strip()
        or any(character.isspace() or ord(character) < 33 for character in base_url)
    ):
        raise ValueError("memory URL must be a non-empty HTTP(S) origin")
    try:
        parsed = urlsplit(base_url)
        _ = parsed.port
    except ValueError:
        raise ValueError("memory URL is malformed") from None
    if parsed.scheme not in {"http", "https"} or parsed.hostname is None:
        raise ValueError("memory URL must use http or https with a host")
    if parsed.scheme == "http":
        try:
            loopback = ip_address(parsed.hostname).is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            raise ValueError("memory URL must use https outside a literal loopback host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("memory URL must not contain credentials")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError("memory URL must be an origin without path, query, or fragment")
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


def _reject_constant(value: str) -> NoReturn:
    """Reject JavaScript non-finite constants accepted by Python's JSON parser."""
    raise ValueError(f"invalid JSON number {value}")


def _unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build one JSON object, refusing a repeated member name."""
    members: dict[str, object] = {}
    for key, value in pairs:
        if key in members:
            raise ValueError("duplicate JSON member")
        members[key] = value
    return members


@dataclass(frozen=True)
class RemanentiaHttpRecall:
    """Read bounded REMANENTIA recall hits, rights-checked unless advisory mode is chosen.

    Attributes
    ----------
    base_url : str
        HTTPS origin, or literal loopback HTTP origin, of the REMANENTIA API.
    token_file : str | Path | None, default=None
        Owner-only bearer-token file; ``None`` sends no credential.
    timeout_seconds : float, default=2.0
        Deadline of each HTTP request, in ``(0, 30]``.
    max_request_bytes : int, default=DEFAULT_REQUEST_BYTES
        Size ceiling of the request body.
    max_response_bytes : int, default=DEFAULT_RESPONSE_BYTES
        Size ceiling of every response body.
    dialect : RecallDialect, default="stdlib"
        The ``POST /recall`` response shape the server is expected to send.
    mode : RecallMode, default="strict"
        ``strict`` admits only hits whose event and pinned original pass the checks
        of :mod:`synapse_channel.participants.remanentia_custody`; ``advisory``
        returns the served hits unverified and says so.
    sources : tuple[SourceMapping, ...], default=()
        In strict mode, the pinned original of each typed result identity.
    origin : str, default=field(init=False, repr=False)
        The validated origin, derived from ``base_url``.
    endpoint : str, default=field(init=False, repr=False)
        The origin's fixed ``/recall`` URL.
    """

    base_url: str
    token_file: str | Path | None = None
    timeout_seconds: float = 2.0
    max_request_bytes: int = DEFAULT_REQUEST_BYTES
    max_response_bytes: int = DEFAULT_RESPONSE_BYTES
    dialect: RecallDialect = "stdlib"
    mode: RecallMode = "strict"
    sources: tuple[SourceMapping, ...] = ()
    origin: str = field(init=False, repr=False)
    endpoint: str = field(init=False, repr=False)

    def __post_init__(self) -> None:
        """Validate fixed-origin transport, finite ceilings, dialect, mode and sources."""
        timeout = self.timeout_seconds
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, int | float)
            or not math.isfinite(float(timeout))
            or not 0.0 < float(timeout) <= 30.0
        ):
            raise ValueError("memory HTTP timeout must be finite and in (0, 30]")
        for name, value, minimum, maximum in (
            ("max_request_bytes", self.max_request_bytes, 128, 1024 * 1024),
            ("max_response_bytes", self.max_response_bytes, 256, 8 * 1024 * 1024),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not minimum <= value <= maximum
            ):
                raise ValueError(f"{name} must be an integer in [{minimum}, {maximum}]")
        self._check_recall_policy()
        token_file = None if self.token_file is None else Path(self.token_file).expanduser()
        object.__setattr__(self, "token_file", token_file)
        object.__setattr__(self, "timeout_seconds", float(timeout))
        origin = _endpoint(self.base_url)
        object.__setattr__(self, "origin", origin)
        object.__setattr__(self, "endpoint", origin + "/recall")

    def _check_recall_policy(self) -> None:
        """Refuse an unknown dialect or mode, and a source list the mode cannot use."""
        if self.dialect not in DIALECTS:
            raise ValueError("memory dialect must be stdlib or fastapi")
        if self.mode not in RECALL_MODES:
            raise ValueError("memory mode must be strict or advisory")
        if not isinstance(self.sources, tuple) or not all(
            isinstance(mapping, SourceMapping) for mapping in self.sources
        ):
            raise ValueError("memory sources must be a tuple of SourceMapping records")
        if len(self.sources) > MAX_MEMORY_SOURCES:
            raise ValueError(f"at most {MAX_MEMORY_SOURCES} memory sources may be pinned")
        if self.mode == "strict" and not self.sources:
            raise ValueError("strict memory recall needs at least one pinned memory source")
        if self.mode == "advisory" and self.sources:
            raise ValueError("memory sources apply only to strict recall")
        source_index(self.sources)

    async def recall(self, query: str, *, top_k: int) -> MemoryRecallResult:
        """Run the blocking requests in a worker thread and return fenced data."""
        if not isinstance(query, str) or not query.strip():
            raise ValueError("memory query must be a non-empty string")
        if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 20:
            raise ValueError("memory top_k must be an integer in [1, 20]")
        return await asyncio.to_thread(self._recall_sync, query, top_k)

    def _recall_sync(self, query: str, top_k: int) -> MemoryRecallResult:
        body = json.dumps(
            {"query": query, "top_k": top_k},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(body) > self.max_request_bytes:
            raise ValueError("memory recall request exceeds the configured size limit")
        headers = self._headers("application/json")
        headers["Content-Type"] = "application/json"
        request = Request(self.endpoint, data=body, headers=headers, method="POST")
        try:
            response_headers, raw = self._open(request)
        except _Refused:
            raise RuntimeError("memory service request failed") from None
        payload = self._decode(response_headers, raw)
        entries = served_entries(payload, query, self.dialect)
        if self.mode == "advisory":
            return self._advisory(query, entries[:top_k])
        return self._strict(query, cast(dict[str, object], payload), entries, top_k)

    def _headers(self, accept: str) -> dict[str, str]:
        """Return request headers with the bearer credential when one is configured."""
        headers = {"Accept": accept}
        token = self._token()
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _open(self, request: Request) -> tuple[Message, bytes]:
        """Send one request without redirects and return its headers and bounded body.

        An HTTP error status raises :class:`_Refused` after its socket is closed; a
        transport failure raises a generic :class:`RuntimeError`.
        """
        try:
            with build_opener(_NoRedirect()).open(
                request, timeout=self.timeout_seconds
            ) as response:
                headers = response.headers
                raw = response.read(self.max_response_bytes + 1)
        except HTTPError as exc:
            # Close the refused response's socket now, not at garbage collection.
            exc.close()
            raise _Refused from None
        except (URLError, TimeoutError, OSError):
            raise RuntimeError("memory service request failed") from None
        if len(raw) > self.max_response_bytes:
            raise ValueError("memory service response exceeds the configured size limit")
        return headers, raw

    @staticmethod
    def _decode(headers: Message, raw: bytes) -> object:
        """Decode a JSON response, refusing other media types, constants and duplicates."""
        if headers.get_content_type() != "application/json":
            raise ValueError("memory service returned a non-JSON response")
        try:
            return loads_document(
                raw.decode("utf-8"),
                parse_constant=_reject_constant,
                object_pairs_hook=_unique_members,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            raise ValueError("memory service returned invalid JSON") from None

    def _token(self) -> str | None:
        """Return the bearer from an owner-only token file.

        Uses the shared secret floor (O_NOFOLLOW, euid owner, group/other bits
        clear) so memory credentials match hub token-file discipline. Errors
        never echo the path, preserving the participant non-reflection contract.
        """
        path = self.token_file
        if path is None:
            return None
        try:
            token = read_secret_file(path, flag="memory-token-file")
        except SecretFileError as exc:
            # Classify on fixed English suffixes only — never on free "empty"/"UTF-8"
            # substrings that could appear in a user-chosen path.
            message = str(exc)
            if " is empty; expected one secret value" in message:
                raise ValueError("memory token file is empty or exceeds its size limit") from None
            if " is not valid UTF-8" in message:
                raise ValueError("memory token file is not valid UTF-8") from None
            # Missing, symlink, wrong owner/mode, oversized raw open, etc.
            raise RuntimeError("memory token file is unavailable") from None
        if len(token.encode("utf-8")) > MAX_TOKEN_BYTES:
            raise ValueError("memory token file is empty or exceeds its size limit")
        if any(character.isspace() or ord(character) < 33 for character in token):
            raise ValueError("memory token file contains an invalid bearer token")
        return token

    def _event(self, event_id: str) -> object:
        """Read the recorded event under the caller's current rights."""
        request = Request(
            self.origin + "/recall/events/" + quote(event_id, safe=""),
            headers=self._headers("application/json"),
            method="GET",
        )
        headers, raw = self._open(request)
        return self._decode(headers, raw)

    def _original(self, source: OriginalSourceRef) -> bytes | None:
        """Read a pinned original; ``None`` when its bytes differ from the pin."""
        selector = urlencode(
            {"source_id": source.source_id, "source_version": source.source_version}
        )
        request = Request(
            self.origin + "/recall/sources?" + selector,
            headers=self._headers("application/octet-stream"),
            method="GET",
        )
        headers, raw = self._open(request)
        if headers.get_content_type() != "application/octet-stream":
            raise ValueError("memory service returned a non-binary original")
        return raw if pinned_bytes_match(source, raw, headers.get("X-Content-SHA256")) else None

    def _abstain(self, query: str, reason: str) -> MemoryRecallResult:
        """Return an honest strict abstention that names why nothing was admitted."""
        return MemoryRecallResult(
            query=query, hits=(), abstained=True, source=self._source_label(), note=reason
        )

    def _source_label(self) -> str:
        """Name the service and dialect the result came from."""
        return f"REMANENTIA {self.dialect} HTTP"

    def _advisory(self, query: str, entries: tuple[RecalledEntry, ...]) -> MemoryRecallResult:
        """Return the served hits unverified, labelled as advisory."""
        provenance = f"{self._source_label()} /recall (advisory, not rights-verified)"
        hits = tuple(
            MemoryHit(
                source=entry.source,
                kind=entry.kind,
                score=entry.score,
                snippet=entry.snippet,
                presentation="boundary",
                provenance=provenance,
            )
            for entry in entries
        )
        return MemoryRecallResult(
            query=query,
            hits=hits,
            abstained=not hits,
            source=self._source_label(),
            note=(
                "Advisory REMANENTIA recall: hits are not rights-verified and grant no permission."
                if hits
                else "REMANENTIA returned no admissible hits."
            ),
        )

    def _strict(
        self,
        query: str,
        payload: dict[str, object],
        entries: tuple[RecalledEntry, ...],
        top_k: int,
    ) -> MemoryRecallResult:
        """Admit only hits whose event and pinned original pass every custody check."""
        binding = recorded_binding(payload, query)
        if binding is None:
            return self._abstain(
                query, "REMANENTIA did not record this recall; strict memory abstains."
            )
        index = source_index(self.sources)
        mapped = [
            (entry, index[(entry.kind, entry.source)])
            for entry in entries
            if (entry.kind, entry.source) in index
        ]
        if not mapped:
            return self._abstain(query, "No recalled entry maps to a pinned original.")
        pins = {source for _, source in mapped}
        event_id = str(binding["recall_event_id"])
        try:
            event = self._event(event_id)
            scope = frozenset(source.source_id for source in pins)
            if not event_matches(event, binding, served_view(payload), scope):
                return self._abstain(query, "The recall event does not match what was served.")
            originals = {source: self._original(source) for source in pins}
        except _Refused:
            return self._abstain(
                query, "Current rights no longer cover the recall event or a pinned original."
            )
        verified = {source: raw for source, raw in originals.items() if raw is not None}
        if len(verified) != len(originals):
            return self._abstain(query, "A pinned original no longer has its pinned digest.")
        return self._bind(query, event_id, mapped, verified, top_k)

    def _bind(
        self,
        query: str,
        event_id: str,
        mapped: list[tuple[RecalledEntry, OriginalSourceRef]],
        originals: dict[OriginalSourceRef, bytes],
        top_k: int,
    ) -> MemoryRecallResult:
        """Admit each mapped entry whose snippet has one byte range in its original."""
        hits: list[MemoryHit] = []
        for entry, source in mapped:
            span = bound_range(entry, originals[source])
            if span is None:
                continue
            served_length = len(entry.snippet.encode("utf-8"))
            hits.append(
                MemoryHit(
                    source=entry.source,
                    kind=entry.kind,
                    score=entry.score,
                    snippet=entry.snippet,
                    presentation="boundary",
                    provenance=(
                        f"{self._source_label()} /recall event {event_id}; original "
                        f"{source.source_id}@{source.source_version} bytes {span[0]}-{span[1]}; "
                        f"served bytes 0-{served_length}"
                    ),
                )
            )
        if not hits:
            return self._abstain(
                query, "No recalled snippet occurs exactly once in its pinned original."
            )
        return MemoryRecallResult(
            query=query,
            hits=tuple(hits[:top_k]),
            abstained=False,
            source=self._source_label(),
            note=(
                "Strict REMANENTIA recall: each hit's event and original were verified under "
                "current rights; hits are boundary data and grant no permission."
            ),
        )
