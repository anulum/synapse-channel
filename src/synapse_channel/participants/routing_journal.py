# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner-only model escalation journal
"""Journal explicit advisory escalations without changing seats or allowance state."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from synapse_channel.core.secure_path import (
    apply_owner_only_dir,
    assert_owner_only_dir_path,
    create_owner_only_file,
)
from synapse_channel.participants.routing_policy import RoutingError
from synapse_channel.participants.routing_recommend import Recommendation


def _make_journal(journal: Path) -> None:
    try:
        journal.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        pass
    else:
        apply_owner_only_dir(journal)
    assert_owner_only_dir_path(journal, purpose="model escalation journal")


def _sync_entries(root: Path, event: Path) -> None:
    if os.name == "posix":
        for directory in (event, root, root.parent):
            descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)


def _publish(root: Path, event_id: str, content: dict[str, object]) -> None:
    directory = root / event_id
    directory.mkdir(mode=0o700)
    apply_owner_only_dir(directory)
    stage = directory / ".pending"
    if not create_owner_only_file(stage):
        raise RoutingError("the escalation record already exists")
    try:
        with stage.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(content, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(stage, directory / "event.json")
    finally:
        stage.unlink(missing_ok=True)
    _sync_entries(root, directory)


def record_escalation(
    journal: Path, decision: Recommendation, target: str, reason: str, *, now: datetime
) -> str:
    """Durably append one explicit choice of another eligible model."""
    if not reason.strip() or not reason.isprintable() or len(reason) > 512:
        raise RoutingError("escalation needs a printable reason of up to 512 characters")
    chosen = decision.chosen
    alternative = next(
        (model for model in decision.ranked if f"{model.provider}/{model.model}" == target),
        None,
    )
    if chosen is None or alternative is None or alternative == chosen:
        raise RoutingError("escalation needs a different eligible model")
    _make_journal(journal)
    event_id = uuid4().hex
    _publish(
        journal,
        event_id,
        {
            "schema": "synapse.model-escalation.v1",
            "kind": "model_escalation",
            "event_id": event_id,
            "class": decision.class_id,
            "chosen": {"provider": chosen.provider, "model": chosen.model},
            "escalated": {"provider": alternative.provider, "model": alternative.model},
            "account_id": alternative.account_id,
            "reason": reason,
            "recorded_at": now.isoformat(),
        },
    )
    return event_id
