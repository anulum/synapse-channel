# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — consult an external witness before the hub serves
"""Apply the startup witness decision on the hub command path."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from synapse_channel.cli_hub_startup import NO_RESTART_EXIT_CODE, HubStartup, HubStartupRefused
from synapse_channel.core.attention import AttentionEvidence
from synapse_channel.core.attention_store import default_attention_store, sync_evidence
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_store_format import read_journal_instance
from synapse_channel.core.startup_witness import (
    ALLOW_UNREACHABLE,
    REFUSE,
    read_filesystem_witness,
    startup_witness_decision,
)


def _record_unreachable(journal: EventStore, witness: str, head_seq: int, instance: str) -> None:
    """Journal the unreachable witness and raise one attention item."""
    seq = journal.append(
        EventKind.WITNESS_UNREACHABLE,
        {"witness": witness, "head_seq": head_seq, "journal_instance": instance},
        durable=True,
    )
    now = time.time()
    sync_evidence(
        default_attention_store(),
        source="hub",
        evidence=(
            AttentionEvidence(
                key="witness_unreachable",
                kind="stale_data",
                subject="external-witness",
                severity="warning",
                state="open",
                action="Restore reachability of the external witness before relying on this head",
                source_revision=str(seq),
                observed_at=now,
                expires_at=None,
            ),
        ),
        now=now,
    )


def enforce_startup_witness(ctx: HubStartup) -> None:
    """Refuse a rollback, or record an unreachable witness, before serving.

    Parameters
    ----------
    ctx : HubStartup
        The hub command after its journal has been opened. No witness path
        leaves startup unchanged.

    Raises
    ------
    HubStartupRefused
        When ``--witness`` is set without a database, or when a reachable
        receipt is strictly newer than the local head. An unreachable witness
        does not raise.
    """
    witness = getattr(ctx.args, "witness", None)
    if not witness:
        return
    journal = ctx.config.journal
    if journal is None:
        print("synapse hub: --witness requires --db", file=sys.stderr)
        raise HubStartupRefused()
    view = read_filesystem_witness(Path(str(witness)))
    record = read_journal_instance(journal.storage.connection)
    instance = "" if record is None else record.instance
    head_seq = int(journal.max_seq())
    decision, witnessed_seq = startup_witness_decision(head_seq, instance, view)
    if decision == REFUSE:
        print(
            "synapse hub: external witness seq "
            f"{witnessed_seq} is newer than head seq {head_seq}; refusing startup",
            file=sys.stderr,
        )
        raise HubStartupRefused(NO_RESTART_EXIT_CODE)
    if decision == ALLOW_UNREACHABLE:
        _record_unreachable(journal, str(witness), head_seq, instance)
