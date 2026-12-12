# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — dashboard HTTP contracts
"""Static callback signatures for snapshot fetches, frames and HTTP responses."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Coroutine
    from http import HTTPStatus
    from typing import Protocol

    from synapse_channel.dashboard import DashboardSnapshot
    from synapse_channel.observed_peers import ObservedPeerSpec

    class SnapshotFetcher(Protocol):
        """Existing asynchronous snapshot entrypoint, bound without changing it."""

        def __call__(
            self,
            *,
            uri: str,
            name: str,
            token: str | None,
            ready_timeout: float = 5.0,
            response_timeout: float = 2.0,
            observed_peers: tuple[ObservedPeerSpec, ...] = (),
            observed_token: str | None = None,
            observed_timeout: float = 10.0,
            observed_pins: dict[str, str] | None = None,
        ) -> Coroutine[object, object, DashboardSnapshot]:
            """Collect the owner's exact live-hub snapshot under its deadlines."""
            ...

    class FrameSender(Protocol):
        """Encode one existing live-transport frame through the owning stream."""

        def __call__(
            self,
            kind: str,
            *,
            channel: str | None = None,
            status: str | None = None,
            data: object | None = None,
            detail: str | None = None,
        ) -> None:
            """Write and flush one complete NDJSON frame."""
            ...

    class ResponseWriter(Protocol):
        """Write a prepared response through the owner's hardened HTTP boundary."""

        def __call__(self, status: HTTPStatus, body: bytes, *, content_type: str) -> None:
            """Write one status, body and media type."""
            ...

    class TaggedResponseWriter(Protocol):
        """Write a prepared response that may carry extra headers, such as an ``ETag``."""

        def __call__(
            self,
            status: HTTPStatus,
            body: bytes,
            *,
            content_type: str,
            extra_headers: tuple[tuple[str, str], ...] = (),
        ) -> None:
            """Write one status, body, media type and any extra headers."""
            ...
