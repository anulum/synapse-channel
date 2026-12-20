# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — outbound capability helpers
"""Outbound capability-card helpers for the reusable client."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeAlias

from synapse_channel.client.agent_outbound_types import _OutboundAgent
from synapse_channel.core.protocol import MessageType

CapabilityContracts: TypeAlias = (
    tuple[Mapping[str, Any], ...] | list[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]]
)
"""Declarative task-class contracts: a sequence of contracts, or one mapping."""

__all__ = ["AgentCapabilityMixin"]


class AgentCapabilityMixin:
    """Send capability advertisement envelopes."""

    async def advertise(
        self: _OutboundAgent,
        *,
        description: str = "",
        skills: tuple[str, ...] | list[str] = (),
        task_classes: tuple[str, ...] | list[str] = (),
        model: str = "",
        contracts: CapabilityContracts | None = None,
        meta: dict[str, Any] | None = None,
        manifest_digest: str = "",
        persist: bool = False,
        dispatchable: bool | None = None,
        agent: str | None = None,
    ) -> None:
        """Advertise this agent's capability card to the hub.

        Parameters
        ----------
        description : str, default=""
            Human-readable capability summary.
        skills : tuple[str, ...] | list[str], default=()
            Free-form skill tags.
        task_classes : tuple[str, ...] | list[str], default=()
            Routing classes this agent can serve.
        model : str, default=""
            Backing model or runtime label.
        contracts : CapabilityContracts | None, default=None
            Declarative task-class contracts. Lists are forwarded as JSON arrays;
            mappings may either be one contract or a task-class keyed mapping.
        meta : dict[str, Any] | None, default=None
            Additional descriptive metadata.
        manifest_digest : str, default=""
            Digest of the package/tool manifest this advertisement describes.
        persist : bool, default=False
            When ``True``, register a persistent dispatch card (survives
            disconnect, 24h refresh TTL) instead of a live session card. The
            hub refuses this for identities that are not project-scoped seats.
        dispatchable : bool | None, default=None
            Opt the persistent registration in or out of automated dispatch;
            only meaningful with ``persist=True``.
        agent : str | None, default=None
            Register the card for this identity instead of the connection name;
            the hub only honours the connection's own identity or the identity
            whose ``-rx`` sidecar the connection is (a wake listener
            registering its seat).

        Raises
        ------
        ValueError
            If a signed card is asked to advertise another agent.
        """
        if not self.signing.has_capability_card_key:
            extra: dict[str, Any] = {}
            if agent:
                extra["agent"] = agent
            if description:
                extra["description"] = description
            if skills:
                extra["skills"] = list(skills)
            if task_classes:
                extra["task_classes"] = list(task_classes)
            if model:
                extra["model"] = model
            if contracts:
                extra["contracts"] = (
                    dict(contracts) if isinstance(contracts, Mapping) else list(contracts)
                )
            if meta:
                extra["meta"] = meta
            if manifest_digest:
                extra["manifest_digest"] = manifest_digest
            if persist:
                extra["persist"] = True
            if dispatchable is not None:
                extra["dispatchable"] = dispatchable
            await self.send_message(MessageType.ADVERTISE, target="System", **extra)
            return

        if agent is not None and agent != self.name:
            raise ValueError(
                "a signed capability card can only advertise its own identity; "
                "the 'agent' override is reserved for unsigned sidecar registrations"
            )
        extra = self.signing.signed_capability_fields(
            description=description,
            skills=skills,
            task_classes=task_classes,
            model=model,
            manifest_digest=manifest_digest,
            contracts=contracts,
            meta=meta,
        )
        if persist:
            extra["persist"] = True
        if dispatchable is not None:
            extra["dispatchable"] = dispatchable
        await self.send_message(MessageType.ADVERTISE, target="System", **extra)
