# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — outbound ledger helpers
"""Outbound shared-ledger helpers for the reusable client."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from synapse_channel.client.agent_outbound_types import _OutboundAgent
from synapse_channel.core.ledger import progress_note_refusal
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.task_causality import TaskCausalParent

__all__ = ["AgentLedgerMixin"]


class AgentLedgerMixin:
    """Send task-board and progress-ledger envelopes."""

    async def post_task(
        self: _OutboundAgent,
        task_id: str,
        title: str,
        *,
        description: str = "",
        depends_on: tuple[str, ...] | list[str] = (),
        suggested_owner: str = "",
        project: str = "",
        default_project: str = "",
        expected_version: int | None = None,
        causal_parent: TaskCausalParent | None = None,
        idem_key: str | None = None,
        plan_item: str = "",
        intake_doc: Mapping[str, Any] | None = None,
    ) -> None:
        """Declare or re-declare a task on the shared plan.

        ``plan_item`` and ``intake_doc`` tie the task to an item of a plan and to the
        document that registered the work. The hub keeps the item and the digest of the
        document, and a later write changes neither.
        """
        extra: dict[str, Any] = {"task_id": task_id.strip(), "title": title}
        stated: dict[str, Any] = {
            "description": description,
            "depends_on": list(depends_on),
            "suggested_owner": suggested_owner,
            "project": project,
            "default_project": default_project,
            "idem_key": idem_key,
            "plan_item": plan_item,
        }
        extra.update((name, value) for name, value in stated.items() if value)
        if expected_version is not None:
            extra["expected_version"] = expected_version
        if causal_parent is not None:
            extra["causal_parent"] = causal_parent.to_dict()
        if intake_doc is not None:
            extra["intake_doc"] = dict(intake_doc)
        await self.send_message(MessageType.LEDGER_TASK, target="System", **extra)

    async def update_ledger_task(
        self: _OutboundAgent,
        task_id: str,
        *,
        status: str | None = None,
        suggested_owner: str | None = None,
        project: str | None = None,
        expected_version: int | None = None,
        causal_parent: TaskCausalParent | None = None,
        idem_key: str | None = None,
    ) -> None:
        """Change a plan task's planning status, suggested owner, or scope."""
        extra: dict[str, Any] = {"task_id": task_id.strip()}
        if status is not None:
            extra["status"] = status
        if suggested_owner is not None:
            extra["suggested_owner"] = suggested_owner
        if project is not None:
            extra["project"] = project
        if expected_version is not None:
            extra["expected_version"] = expected_version
        if causal_parent is not None:
            extra["causal_parent"] = causal_parent.to_dict()
        if idem_key:
            extra["idem_key"] = idem_key
        await self.send_message(MessageType.LEDGER_TASK_UPDATE, target="System", **extra)

    async def post_progress(
        self: _OutboundAgent,
        task_id: str,
        text: str,
        *,
        kind: str = "note",
        idem_key: str | None = None,
    ) -> None:
        """Append a structured progress note to the progress ledger.

        Parameters
        ----------
        task_id : str
            Task the note belongs to.
        text : str
            Note text; an over-long note is refused.
        kind : str, default="note"
            Kind of the note.
        idem_key : str | None, default=None
            Idempotency key; ``None`` or empty sends none.

        Raises
        ------
        ValueError
            When ``text`` is longer than the hub accepts
            (:data:`~synapse_channel.core.ledger.MAX_PROGRESS_NOTE_BYTES`); nothing
            is sent.
        """
        too_long = progress_note_refusal(text)
        if too_long is not None:
            raise ValueError(too_long)
        extra = {"task_id": task_id.strip(), "kind": kind}
        if idem_key:
            extra["idem_key"] = idem_key
        await self.send_message(
            MessageType.LEDGER_PROGRESS,
            target="System",
            payload=text,
            **extra,
        )
