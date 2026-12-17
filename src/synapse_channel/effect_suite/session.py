# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — one connected identity of the suite, asking and waiting for answers
"""Connect one identity to the suite's hub and wait for the frames that answer it.

A wait matches only frames that arrived after the request was sent, and ends
by its deadline. Nothing here polls: every arriving frame wakes the waiters.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import Any

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.connect_failures import (
    closed_after_ready,
    describe_connect_failure,
    is_name_conflict_close,
)
from synapse_channel.core.errors import SynapseError

ANSWER_SECONDS = 30.0
"""Seconds a session waits for one answer of the hub."""


class SuiteSessionError(SynapseError, RuntimeError):
    """The hub did not welcome a suite identity, or did not answer it in time."""

    code = "effect_suite_session"


Match = Callable[[dict[str, Any]], bool]


class HubSession:
    """One identity connected to the hub, collecting every frame it is sent.

    Parameters
    ----------
    name : str
        The identity, ``project/agent``.
    uri : str
        The hub's WebSocket address.
    answer_seconds : float, default=ANSWER_SECONDS
        The deadline of each wait.

    Attributes
    ----------
    answer_seconds : float
        The deadline of each wait, read when the wait starts. A caller may
        change it between waits, for example to give an answer the hub must
        send a generous deadline and an answer that must not come a short one.
    """

    def __init__(self, name: str, uri: str, *, answer_seconds: float = ANSWER_SECONDS) -> None:
        self.name = name
        self.frames: list[dict[str, Any]] = []
        self._arrived = asyncio.Event()
        self.answer_seconds = answer_seconds
        self.agent = SynapseAgent(name, self._collect, uri=uri, verbose=False)
        self._task: asyncio.Task[None] | None = None

    async def _collect(self, frame: dict[str, Any]) -> None:
        self.frames.append(frame)
        self._arrived.set()

    async def __aenter__(self) -> HubSession:
        """Connect; retry a retiring same-name socket, refuse any other failure in time."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(float(self.answer_seconds), 0.0)
        error = f"the hub did not welcome {self.name}{self._in_time()}"
        conflicted = False
        while True:
            self._task = asyncio.create_task(self.agent.connect())
            welcomed = await self.agent.wait_until_ready(timeout=max(deadline - loop.time(), 0.0))
            if welcomed and not await closed_after_ready(
                self.agent, timeout=max(deadline - loop.time(), 0.0)
            ):
                return self
            close_code, close_reason = self.agent.last_close_code, self.agent.last_close_reason
            # A retry that runs out of time records no close. The conflict that
            # caused the retry stays the reported refusal.
            if welcomed and (close_code is not None or close_reason or not conflicted):
                error = describe_connect_failure(
                    self.name, self.agent.uri, close_code=close_code, close_reason=close_reason
                )
            await self.__aexit__(None, None, None)
            pause = min(0.05, deadline - loop.time())
            if not is_name_conflict_close(close_code, close_reason) or pause <= 0.0:
                raise SuiteSessionError(error)
            conflicted = True
            await asyncio.sleep(pause)
            self.frames.clear()
            self._arrived.clear()
            self.agent = SynapseAgent(self.name, self._collect, uri=self.agent.uri, verbose=False)

    async def __aexit__(self, *_exc: object) -> None:
        """Stop the connection task started when the session was entered."""
        self.agent.running = False
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    def mark(self) -> int:
        """Return the number of frames seen so far; later waits look only past it."""
        return len(self.frames)

    async def wait_after(self, mark: int, match: Match, *, what: str) -> dict[str, Any]:
        """Return the first frame after ``mark`` that ``match`` accepts.

        Parameters
        ----------
        mark : int
            Frame position after which frames are considered.
        match : Match
            Predicate a frame must satisfy.
        what : str
            Description of the expected frame, used in the timeout error.

        Returns
        -------
        dict[str, Any]
            The first accepted frame.

        Raises
        ------
        SuiteSessionError
            When no such frame arrives within :attr:`answer_seconds`.
        """
        try:
            return await asyncio.wait_for(self._first(mark, match), self.answer_seconds)
        except TimeoutError as exc:
            raise SuiteSessionError(f"{self.name} did not receive {what}{self._in_time()}") from exc

    def _in_time(self) -> str:
        return f" within {self.answer_seconds:g} seconds"

    async def _first(self, mark: int, match: Match) -> dict[str, Any]:
        return (await self._some(mark, match, 1))[0]

    async def _some(self, mark: int, match: Match, count: int) -> list[dict[str, Any]]:
        while True:
            self._arrived.clear()
            found = [frame for frame in self.frames[mark:] if match(frame)]
            if len(found) >= count:
                return found[:count]
            await self._arrived.wait()

    async def wait_count(
        self, mark: int, match: Match, count: int, *, what: str
    ) -> list[dict[str, Any]]:
        """Return the first ``count`` frames after ``mark`` that ``match`` accepts, in order.

        Parameters
        ----------
        mark : int
            Frame position after which frames are considered.
        match : Match
            Predicate each frame must satisfy.
        count : int
            Number of frames to return.
        what : str
            Description of the expected frames, used in the timeout error.

        Returns
        -------
        list[dict[str, Any]]
            The accepted frames, in order.

        Raises
        ------
        SuiteSessionError
            When fewer arrive within :attr:`answer_seconds`.
        """
        try:
            return await asyncio.wait_for(self._some(mark, match, count), self.answer_seconds)
        except TimeoutError as exc:
            raise SuiteSessionError(
                f"{self.name} did not receive {count} of {what}{self._in_time()}"
            ) from exc

    async def after(
        self, send: Callable[[], Awaitable[None]], match: Match, *, what: str
    ) -> dict[str, Any]:
        """Run ``send`` and return the first later frame that ``match`` accepts."""
        mark = self.mark()
        await send()
        return await self.wait_after(mark, match, what=what)

    async def ask(self, msg_type: str, match: Match, *, what: str, **fields: Any) -> dict[str, Any]:
        """Send one frame and return the first later frame that ``match`` accepts."""
        return await self.after(
            lambda: self.agent.send_message(msg_type, target="System", **fields), match, what=what
        )
