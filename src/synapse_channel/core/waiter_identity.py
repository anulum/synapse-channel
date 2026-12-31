# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — canonical waiter-sidecar identity conventions
"""Canonical naming and ownership rules for waiter sidecars."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from synapse_channel.core.agent_liveness import PANE_WAITER_SUFFIX, WAITER_SUFFIX
from synapse_channel.core.agent_liveness import waiter_owner as _core_waiter_owner
from synapse_channel.core.wake_capability import WAKE_PASSIVE, normalize_wake_capability

__all__ = [
    "DEFAULT_UNDELIVERED_RECEIPT_TTL_SECONDS",
    "EPHEMERAL_SEND_PREFIX",
    "PANE_WAITER_SUFFIX",
    "SEND_SIDECAR_SUFFIX",
    "WAITER_SUFFIX",
    "is_ephemeral_send_name",
    "is_send_sidecar_name",
    "is_waiter",
    "legacy_project_scoped_terminal_sidecar",
    "pane_waiter_name",
    "presence_holders",
    "seat_owner",
    "split_roster",
    "waiter_name",
    "waiter_owner",
]


def is_waiter(name: str) -> bool:
    """Return whether ``name`` follows the waiter-sidecar convention."""
    return name.endswith(WAITER_SUFFIX) and len(name) > len(WAITER_SUFFIX)


def waiter_owner(name: str) -> str:
    """Return the identity a waiter wakes; leave a non-waiter unchanged."""
    return _core_waiter_owner(name)


SEND_SIDECAR_SUFFIX = "-tx"
"""Suffix of the send-only sidecar a seat uses for one-shot sends."""

EPHEMERAL_SEND_PREFIX = "send-"
"""Prefix of an anonymous one-shot ``synapse send`` process identity."""

DEFAULT_UNDELIVERED_RECEIPT_TTL_SECONDS = 7 * 86_400.0
"""Default waiting bound (seven days) for undelivered delivery-receipt notices."""


def is_send_sidecar_name(name: str) -> bool:
    """Return whether ``name`` ends with the ``-tx`` send-sidecar suffix."""
    return name.endswith(SEND_SIDECAR_SUFFIX) and len(name) > len(SEND_SIDECAR_SUFFIX)


def is_ephemeral_send_name(name: str) -> bool:
    """Return whether ``name`` is an anonymous one-shot ``send-<pid>`` identity."""
    if not name.startswith(EPHEMERAL_SEND_PREFIX):
        return False
    suffix = name[len(EPHEMERAL_SEND_PREFIX) :]
    return bool(suffix) and suffix.isascii() and suffix.isdigit()


def seat_owner(name: str) -> str:
    """Return the seat a name speaks for: ``<seat>-tx`` and waiter sidecars map to the seat.

    A seat that sends through ``<seat>-tx`` and waits through ``<seat>-rx`` acts under its
    own name. Any other name is returned unchanged, as :func:`waiter_owner` leaves it.
    """
    if is_send_sidecar_name(name):
        return name[: -len(SEND_SIDECAR_SUFFIX)]
    return waiter_owner(name)


def waiter_name(owner: str) -> str:
    """Return the conventional durable mailbox sidecar name for ``owner``."""
    return f"{owner}{WAITER_SUFFIX}"


def pane_waiter_name(owner: str) -> str:
    """Return the distinct provider pane-bridge sidecar name for ``owner``."""
    return f"{owner}{PANE_WAITER_SUFFIX}"


def legacy_project_scoped_terminal_sidecar(connect_name: str, for_name: str) -> str | None:
    """Return the exact terminal identity behind an old broad project arm."""
    owner = waiter_owner(connect_name)
    if owner != connect_name and owner.startswith(f"{for_name}/terminal-"):
        return owner
    return None


def split_roster(roster: Iterable[str]) -> tuple[list[str], list[str]]:
    """Split an online roster into sorted agent and waiter identities."""
    agents: list[str] = []
    waiters: list[str] = []
    for name in roster:
        (waiters if is_waiter(name) else agents).append(name)
    return sorted(agents), sorted(waiters)


def presence_holders(
    online: Iterable[str], wake_capabilities: Mapping[str, object] | None
) -> frozenset[str]:
    """Return the connected names that only hold presence.

    A presence holder (``synapse listen``, which the ``synapse-presence@`` unit
    runs) receives frames and never acts on them, and says so by declaring the
    wake capability ``passive``. A waiter sidecar is passive too, but it stands
    for its owner, so it is never a presence holder. A name that declared no
    capability, or a hub that reports none, makes no holder.

    Parameters
    ----------
    online : Iterable[str]
        Every connected name.
    wake_capabilities : Mapping[str, object] | None
        The ``who`` answer's ``wake_capabilities``: each name's declared capability.

    Returns
    -------
    frozenset[str]
        The non-waiter names that declared ``passive``.
    """
    declared = wake_capabilities or {}
    return frozenset(
        name
        for name in online
        if not is_waiter(name) and normalize_wake_capability(declared.get(name)) == WAKE_PASSIVE
    )
