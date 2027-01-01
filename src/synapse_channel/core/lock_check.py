# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — local ownership checks between supervised renewals
"""Answer one fenced ownership question on the hub's serial state actor."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from synapse_channel.core.protocol import MessageType
from synapse_channel.core.release_sidecar import is_release_sidecar
from synapse_channel.core.scoping import normalise_paths

if TYPE_CHECKING:
    from synapse_channel.core.handlers.query_contexts import SnapshotsContext
    from synapse_channel.core.state import SynapseState


def _question(value: object, session: str | None) -> dict[str, Any] | None:
    """Keep a missing, ambiguous or stale question distinct from a lost lock."""
    if (
        not session
        or not isinstance(value, dict)
        or value.keys() != {"task_id", "epoch", "paths", "session"}
    ):
        return None
    task, epoch, paths = value["task_id"], value["epoch"], value["paths"]
    if (
        value["session"] != session
        or not isinstance(task, str)
        or not task
        or task != task.strip()
        or type(epoch) is not int
        or epoch <= 0
        or not isinstance(paths, list)
        or not all(isinstance(path, str) for path in paths)
    ):
        return None
    return value


def _held(state: SynapseState, sender: str, question: dict[str, Any]) -> bool:
    """Require the original local ownership generation and unexpired scope."""
    task = question["task_id"]
    claim = state.claims.get(task)
    return (
        claim is not None
        and claim.owner == sender
        and not claim.via_peer
        and question["epoch"] in (claim.epoch, claim.ownership_epoch)
        and claim.paths == normalise_paths(question["paths"], state.max_paths_per_claim)
        and not state.protected_task_held(task)
        and claim.lease_expires_at > time.time()
    )


async def answer_lock_check(
    hub: SnapshotsContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Check a single lock without taking, renewing, forwarding or journalling it.

    Registration has already accounted for presence and independently due
    expiries. Bind the answer to the current socket inside the actor, using
    its read path without a persistence or publication callback. Echo only
    the caller's coordinates, even if another agent now owns the task.

    Parameters
    ----------
    hub : SnapshotsContext
        Authenticated snapshot and state read services.
    sender : str
        Registered name of this connection.
    data : dict[str, Any]
        State request carrying the initial generation and process session.
    websocket : Any
        Sole destination of the answer.
    """
    request_id = data.get("request_id")
    if not isinstance(request_id, str) or not 0 < len(request_id) <= 128:
        request_id = None

    def read(state: SynapseState) -> dict[str, Any] | None:
        if (
            request_id is None
            or data.get("target") != "System"
            or "release_confirmation" in data
            or is_release_sidecar(sender)
            or hub.clients.bound_agent(websocket) != sender
            or hub.clients.agent_sockets.get(sender) is not websocket
        ):
            return None
        question = _question(data["lock_check"], hub.lock_check_session)
        if question is None:
            return None
        return {
            "session": question["session"],
            "task_id": question["task_id"],
            "epoch": question["epoch"],
            "held": hub.permits_lock_check(sender, question) and _held(state, sender, question),
        }

    result = await hub.state_mutations.run(hub.state, read)
    await hub.send_json(
        websocket,
        hub.system(
            "Lock check",
            msg_type=MessageType.STATE_SNAPSHOT,
            target=sender,
            request_id=request_id,
            lock_check=result,
        ),
    )
