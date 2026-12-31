# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — which target parts reach which mailbox
"""Decide whether one stored target part reaches one mailbox.

The rules are the ones the chat scan used. A personal mailbox matches its name
or its bare project. A role mailbox matches only its role. A glob part matches
with ``fnmatch``. A star audience is not directed, so it never becomes a hit.
A receive-only waiter (``-rx`` or ``-pane-rx``) is not a mailbox: its owner's
project would otherwise count the same chat twice. A release sidecar stays a
mailbox, because its owner rule leaves the name unchanged.
"""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Any

from synapse_channel.core.agent_liveness import waiter_owner
from synapse_channel.core.dead_letters import is_directed_target
from synapse_channel.core.hub_address import is_hub_qualified_name
from synapse_channel.core.protocol import send_target_part
from synapse_channel.core.role_mailbox import mailbox_role
from synapse_channel.core.waiter_identity import SEND_SIDECAR_SUFFIX


def is_waiter_sidecar(identity: str) -> bool:
    """Return whether ``identity`` is a receive-only waiter and not a mailbox.

    ``-rx`` and ``-pane-rx`` belong to their owner. A release sidecar compares
    equal to itself under the owner rule, so it is not one of these.
    """
    return waiter_owner(identity) != identity


def is_send_sidecar(identity: str) -> bool:
    """Return whether ``identity`` is a send-only ``-tx`` sidecar and not a mailbox.

    Both personal ``<seat>-tx`` and role-prefixed ``role:<seat>-tx`` keys are
    ephemeral sender identities whose mail routes to the owning mailbox.
    """
    candidate = mailbox_role(identity) or identity
    return candidate.endswith(SEND_SIDECAR_SUFFIX) and len(candidate) > len(SEND_SIDECAR_SUFFIX)


def is_non_mailbox_sidecar(identity: str) -> bool:
    """Return whether ``identity`` is a receive-only waiter or send-only ``-tx`` sidecar."""
    return is_waiter_sidecar(identity) or is_send_sidecar(identity)


def counts_at_all(payload: dict[str, Any]) -> bool:
    """Return whether a chat payload can contribute a mailbox hit."""
    if payload.get("channel"):
        return False
    return is_directed_target(str(payload.get("target") or "all"))


def parts(target: str) -> tuple[str, ...]:
    """Return the non-blank comma-separated parts of a target."""
    return tuple(part for raw in target.split(",") if (part := raw.strip()))


def identity_addresses(payload: dict[str, Any]) -> tuple[str, ...]:
    """Return exact local parts a chat introduces as mailbox names."""
    if not counts_at_all(payload):
        return ()
    return tuple(
        dict.fromkeys(
            owner
            for address in parts(str(payload.get("target") or "all"))
            if not is_glob(address)
            and not is_hub_qualified_name(address)
            and not is_non_mailbox_sidecar(owner := send_target_part(address))
        )
    )


def mention_names(target: str) -> tuple[str, ...]:
    """Return the parts of any chat's target that name a mailbox, first occurrence first.

    These are the parts the tracker remembers as mailboxes, whether or not the
    chat counts: a part that is not ``all``, not a glob and not hub-qualified.
    A channel chat and an audience target name mailboxes too. Literal ``-tx``
    send-sidecar targets map to their owning mailbox.
    """
    return tuple(
        dict.fromkeys(
            send_target_part(part)
            for part in parts(target)
            if part != "all" and not is_glob(part) and not is_hub_qualified_name(part)
        )
    )


def exact_addresses(identity: str) -> tuple[str, ...]:
    """Return the exact hit addresses that reach ``identity``."""
    if is_non_mailbox_sidecar(identity):
        return ()
    role = mailbox_role(identity)
    if role is not None:
        return (role, f"{role}{SEND_SIDECAR_SUFFIX}")
    project = identity.split("/", 1)[0]
    if project == identity:
        return (identity, f"{identity}{SEND_SIDECAR_SUFFIX}")
    return (
        identity,
        f"{identity}{SEND_SIDECAR_SUFFIX}",
        project,
        f"{project}{SEND_SIDECAR_SUFFIX}",
    )


def is_glob(address: str) -> bool:
    """Return whether a target part is a glob the scan still treated as directed."""
    return "?" in address or "[" in address or "*" in address


def any_reaches(addresses: tuple[str, ...], identity: str) -> bool:
    """Return whether any stored part reaches ``identity``."""
    return any(reaches(address, identity) for address in addresses)


def reaches(address: str, identity: str) -> bool:
    """Return whether one stored target part reaches one mailbox, as the scan did."""
    if is_non_mailbox_sidecar(identity):
        return False
    owner_address = send_target_part(address)
    role = mailbox_role(identity)
    if role is not None:
        return fnmatchcase(role, address) or fnmatchcase(role, owner_address)
    project = identity.split("/", 1)[0]
    return (
        fnmatchcase(identity, address)
        or fnmatchcase(project, address)
        or fnmatchcase(identity, owner_address)
        or fnmatchcase(project, owner_address)
    )
