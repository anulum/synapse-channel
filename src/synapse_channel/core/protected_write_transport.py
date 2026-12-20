# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — isolated protected wire ingress
"""Opt-in protected WebSocket ingress; no default hub dispatch registration.

The operator supplies an isolated listener, protected credentials and real
authority handlers. This class neither creates services nor executes writes.
"""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable, Mapping

from websockets.asyncio.server import ServerConnection
from websockets.exceptions import ConnectionClosed

from synapse_channel.core.message_auth import MessageReplayCache
from synapse_channel.core.message_auth_durable import (
    DurableMessageAuthReplayStore,
    SequenceFloorMode,
)
from synapse_channel.core.protected_write_proposal import ProtectedWriteProposalLimits
from synapse_channel.core.protected_write_request_session import ProtectedWriteRequestSession
from synapse_channel.core.protected_write_session_auth import (
    AuthenticatedProtectedRequest,
    ProtectedSessionEnrollment,
)


class ProtectedWriteTransport:
    """Bind each socket to a verified session and authenticate every request.

    Parameters
    ----------
    limits : ProtectedWriteProposalLimits
        Explicit wire representation bounds; also configure listener max_size.
    current_enrollments : Callable[[], Mapping[str, ProtectedSessionEnrollment]]
        Current operator-owned registry, not connection-time snapshots.
    replay_store : DurableMessageAuthReplayStore
        Open file-backed nonce ledger retained across listener restarts.
    sequence_floor_mode : SequenceFloorMode
        Explicit operator choice; never silently enable strict sequence floors.
    clock : Callable[[], float]
        Trusted server clock.
    dispatch : Callable[[AuthenticatedProtectedRequest], Awaitable[bytes]]
        Real authority handler. Mutations must use the authenticated hub actor
        boundary; reads must enforce their own ordered scope and state checks.
    reason_codes : frozenset[str]
        Enrolled response vocabulary.

    Raises
    ------
    ValueError
        If ``replay_store`` is in memory or opened from a ``file:`` URI rather
        than a file path, its replay window is not finite and positive,
        ``sequence_floor_mode`` is not a ``SequenceFloorMode``, or
        ``reason_codes`` is not a frozenset.

    Notes
    -----
    Handler output is validated for representation and request binding, not
    cryptographically certified here. Clients still verify authority signatures.
    Registry updates and mutations must share authority ordering.
    """

    def __init__(
        self,
        *,
        limits: ProtectedWriteProposalLimits,
        current_enrollments: Callable[[], Mapping[str, ProtectedSessionEnrollment]],
        replay_store: DurableMessageAuthReplayStore,
        sequence_floor_mode: SequenceFloorMode,
        clock: Callable[[], float],
        dispatch: Callable[[AuthenticatedProtectedRequest], Awaitable[bytes]],
        reason_codes: frozenset[str],
    ) -> None:
        if replay_store.path == ":memory:" or replay_store.path.startswith("file:"):
            raise ValueError("protected ingress requires an explicit file-backed replay ledger")
        if not math.isfinite(replay_store.window_seconds) or replay_store.window_seconds <= 0:
            raise ValueError("finite positive replay retention required")
        if not isinstance(sequence_floor_mode, SequenceFloorMode):
            raise ValueError("explicit sequence floor mode required")
        if type(reason_codes) is not frozenset:
            raise ValueError("immutable response reason codes required")
        self._limits = limits
        self._current_enrollments = current_enrollments
        self._clock = clock
        self._dispatch = dispatch
        self._reason_codes = reason_codes
        self._replay = MessageReplayCache(
            window_seconds=replay_store.window_seconds,
            max_entries=replay_store.max_entries,
            durable=replay_store,
            sequence_floor_mode=sequence_floor_mode,
        )

    def open_session(self) -> ProtectedWriteRequestSession:
        """Create one logical connection using the existing registry and replay ledger.

        Returns
        -------
        ProtectedWriteRequestSession
            Independent connection binding with the same actor-bound dispatch.
            This object stays inside the authority and is never deserialised.
        """
        return ProtectedWriteRequestSession(
            limits=self._limits,
            current_enrollments=self._current_enrollments,
            replay_cache=self._replay,
            clock=self._clock,
            dispatch=self._dispatch,
            reason_codes=self._reason_codes,
        )

    @property
    def max_wire_bytes(self) -> int:
        """Return the authority's immutable bound on request and result bytes."""
        return self._limits.json_limits.max_wire_bytes

    async def __call__(self, connection: ServerConnection) -> None:
        """Handle one socket without exposing request bodies or error details.

        Parameters
        ----------
        connection : ServerConnection
            Accepted socket on the separately isolated, bounded listener.
        """
        session = self.open_session()
        try:
            async for raw in connection:
                await connection.send(await session.exchange(raw))
        except ConnectionClosed:
            return
        except ValueError:
            await connection.close(code=1008, reason="protected request refused")
        except Exception:
            # A dispatch/storage failure is not a positive or effective receipt.
            # Exact recovery disposition remains in the authority journal.
            await connection.close(code=1011, reason="protected service unavailable")
