# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — exact read-only lease confirmation
"""Confirm uncertain claims without replaying a lease mutation."""

from __future__ import annotations

import math
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.lifecycle import ALL_STATUSES, TERMINAL_STATUSES
from synapse_channel.core.protocol import MessageType

ReplyAwaiter = Callable[
    [Callable[[dict[str, Any]], bool], Callable[[], Awaitable[None]]],
    Awaitable[dict[str, Any] | None],
]
DEFAULT_CLAIM_REPLY_TIMEOUT = 30.0
MAX_CLAIM_REPLY_TIMEOUT = 300.0


def valid_claim_timeout(value: float) -> bool:
    """Return whether a caller supplied a finite, positive bounded deadline.

    Parameters
    ----------
    value : float
        Requested seconds per send/reply exchange.

    Returns
    -------
    bool
        Whether the value is finite, positive and at most 300 seconds.
    """
    return math.isfinite(value) and 0 < value <= MAX_CLAIM_REPLY_TIMEOUT


def _finite_number(value: object) -> float | None:
    """Read a finite wire timestamp without treating booleans as numbers."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


@dataclass(frozen=True)
class ClaimIntent:
    """Exact local scope that a grant or confirmation must prove.

    Attributes
    ----------
    task_id : str
        Normalised task id.
    owner : str
        Exact registered identity that holds the claim.
    worktree : str
        Canonical worktree root resolved on the requesting client.
    paths : tuple[str, ...]
        Ordered canonical display paths; empty means the whole worktree.
    path_identity : dict[str, object] | None
        Versioned filesystem comparison metadata, when supplied.
    git : dict[str, str] | None
        Exact branch, integration base and release policy metadata.

    Notes
    -----
    Fields mirror the resolved request; equality never broadens paths or drops
    Git metadata. An expired, terminal or unfenced lease cannot authorize work.
    """

    task_id: str
    owner: str
    worktree: str
    paths: tuple[str, ...]
    path_identity: dict[str, object] | None
    git: dict[str, str] | None

    def matches(self, claim: dict[str, Any], *, now: float) -> bool:
        """Check exact ownership, scope, metadata, fence and lease validity.

        Parameters
        ----------
        claim : dict[str, Any]
            Public grant or active-claim record returned by the trusted hub.
        now : float
            Conservative current timestamp used to refuse expired leases.

        Returns
        -------
        bool
            Whether this single record proves the exact live, nonterminal lease.
        """
        expiry = _finite_number(claim.get("lease_expires_at"))
        epoch = claim.get("epoch")
        status = claim.get("status")
        return (
            claim.get("task_id") == self.task_id
            and claim.get("owner") == self.owner
            and claim.get("worktree") == self.worktree
            and claim.get("paths") == list(self.paths)
            and claim.get("path_identity") == self.path_identity
            and claim.get("git") == self.git
            and isinstance(epoch, int)
            and not isinstance(epoch, bool)
            and epoch > 0
            and isinstance(status, str)
            and status in ALL_STATUSES - TERMINAL_STATUSES
            and expiry is not None
            and expiry > now
        )

    def replaced_paths(self, claim: dict[str, Any], *, now: float) -> tuple[str, ...]:
        """Name the paths whose file is the only difference to a live lease.

        A planned file that has been written since the grant, or one that an editor
        replaced as a whole, is another filesystem object under the same path. The
        lease is then still held, but it does not prove the object that lies there.
        A file that is gone stays an unknown outcome, and so does a record in which a
        path does not name its object.

        Parameters
        ----------
        claim : dict[str, Any]
            Active-claim record returned by the trusted hub.
        now : float
            Conservative current timestamp used to refuse expired leases.

        Returns
        -------
        tuple[str, ...]
            Paths with another object, in the order of the scope; empty when the
            record matches exactly or differs in anything else.
        """
        held = claim.get("path_identity")
        asked_rows = _object_rows(self.path_identity, len(self.paths))
        held_rows = _object_rows(held, len(self.paths))
        if asked_rows is None or held_rows is None:
            return ()
        rows = list(zip(asked_rows, held_rows, strict=True))
        adjusted = [old | {"object_id": new["object_id"]} for new, old in rows]
        if not self.matches(
            claim | {"path_identity": {**claim["path_identity"], "paths": adjusted}}, now=now
        ):
            return ()
        changed = [
            (path, new["object_id"])
            for path, (new, old) in zip(self.paths, rows, strict=True)
            if new["object_id"] != old["object_id"]
        ]
        return tuple(path for path, _ in changed) if all(key for _, key in changed) else ()


def _object_rows(identity: object, count: int) -> list[dict[str, Any]] | None:
    """Return one row for each path when every row names its object, else nothing."""
    rows = identity.get("paths") if isinstance(identity, dict) else None
    if not isinstance(rows, list) or len(rows) != count:
        return None
    if not all(isinstance(row, dict) and isinstance(row.get("object_id"), str) for row in rows):
        return None
    return rows


async def confirm_claim(
    agent: SynapseAgent,
    await_reply: ReplyAwaiter,
    intent: ClaimIntent,
    *,
    on_replaced: Callable[[tuple[str, ...]], None] | None = None,
) -> bool:
    """Read one correlated snapshot and persist only an exact live lease fence.

    Parameters
    ----------
    agent : SynapseAgent
        Ready authenticated client whose identity owns the requested lease.
    await_reply : ReplyAwaiter
        Bounded transport correlator; registers before sending the request.
    intent : ClaimIntent
        Exact resolved scope to confirm without claiming or renewing it.
    on_replaced : Callable[[tuple[str, ...]], None] | None, default=None
        Told the paths whose file was created or replaced since the grant, when
        nothing else keeps the lease from being confirmed.

    Returns
    -------
    bool
        Whether a fresh matching snapshot proves a currently live lease.
        Absence or mismatch remains unknown, never a denial or permission.
    """
    request_id = uuid.uuid4().hex
    reply = await await_reply(
        lambda data: (
            data.get("type") == MessageType.STATE_SNAPSHOT
            and data.get("target") == intent.owner
            and data.get("request_id") == request_id
        ),
        lambda: agent.send_message(
            MessageType.STATE_REQUEST,
            target="System",
            payload="claim confirmation",
            request_id=request_id,
        ),
    )
    if reply is None:
        return False
    snapshot = reply.get("snapshot")
    if not isinstance(snapshot, dict):
        return False
    generated_at = _finite_number(snapshot.get("generated_at"))
    claims = snapshot.get("active_claims")
    if generated_at is None or not isinstance(claims, list):
        return False
    matching = [
        claim
        for claim in claims
        if isinstance(claim, dict) and claim.get("task_id") == intent.task_id
    ]
    if len(matching) != 1:
        return False
    now = max(time.time(), generated_at)
    if not intent.matches(matching[0], now=now):
        replaced = intent.replaced_paths(matching[0], now=now)
        if replaced and on_replaced is not None:
            on_replaced(replaced)
        return False
    epoch = int(matching[0]["epoch"])
    return agent.lease_memory.remember_verified(agent.hub_id, intent.task_id, epoch)
