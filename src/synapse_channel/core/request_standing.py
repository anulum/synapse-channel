# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a state change belongs to the connection that holds the name
"""Ask, before a state change, whether the request may still act for its sender.

The hub checks the name of a frame when it arrives. The change that the frame asks for
can wait much longer: changes run one after the other, and each waits for its journal
write. In this time another connection can take over the name, or an operator can revoke
it. The hub therefore asks again at the only moment that counts, inside the lock and
before the change.

**Invariant:** a frame begins a change of the state only while its connection holds the
sender's name.

A request that makes many changes one after the other, such as the handover of a mailbox,
asks before each of them with :func:`has_standing`. It ends there when the name is lost,
and records what it has done until then.

Changes of the hub itself, such as the release of abandoned claims, belong to no
connection. :func:`hub_change` marks them where a request sets them off.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from synapse_channel.core.errors import SynapseError

_HOLDS_NAME: ContextVar[Callable[[], bool] | None] = ContextVar("synapse_holds_name", default=None)


class RequestSupersededError(SynapseError, RuntimeError):
    """The connection of a waiting request no longer holds the name of its sender."""

    code = "request_superseded"


def has_standing() -> bool:
    """Return whether the running request may begin another change for its sender.

    Returns
    -------
    bool
        False once the connection of the request has lost the name. A change of the hub
        itself belongs to no connection and always may.
    """
    holds_name = _HOLDS_NAME.get()
    return holds_name is None or holds_name()


def require_standing() -> None:
    """Let a state change begin, or refuse it for a request whose connection lost its name.

    Raises
    ------
    RequestSupersededError
        When the running request has lost its name. Nothing was changed for it.
    """
    if not has_standing():
        raise RequestSupersededError("the connection lost its name while the request waited")


@contextmanager
def request_of(holds_name: Callable[[], bool]) -> Iterator[None]:
    """Carry out one frame; end it without an answer when its connection loses the name.

    The hub has already told such a connection why it lost the name, and has closed it.

    Parameters
    ----------
    holds_name : Callable[[], bool]
        Whether the connection of the frame still holds the name of the sender.

    Yields
    ------
    None
        The block that carries out the frame.
    """
    token = _HOLDS_NAME.set(holds_name)
    try:
        yield
    except RequestSupersededError:
        # Nothing was changed, and the hub has recorded the loss of the name.
        return
    finally:
        _HOLDS_NAME.reset(token)


@contextmanager
def hub_change() -> Iterator[None]:
    """Make a state change for the hub itself, whoever set it off.

    Yields
    ------
    None
        The block that makes the change.
    """
    token = _HOLDS_NAME.set(None)
    try:
        yield
    finally:
        _HOLDS_NAME.reset(token)
