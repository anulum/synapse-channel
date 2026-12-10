# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — external checkpoint witness consulted at hub start
"""Decide whether a hub may start from the newest external witness it can reach.

A reachable receipt for the same journal instance whose sequence is strictly
newer than the local head is a rollback and startup is refused. When the
configured witness cannot be reached, startup is allowed and the caller records
that the witness was unreachable. A witness that answers with no receipt, or
with a receipt that is not newer, does not block startup.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from synapse_channel.core.protocol import loads_document

ALLOW = "allow"
"""Startup may continue. The witness was reached and does not show a rollback."""

ALLOW_UNREACHABLE = "allow_unreachable"
"""Startup may continue, and the caller must record that the witness was unreachable."""

REFUSE = "refuse"
"""Startup must stop. A reachable receipt is strictly newer than the local head."""


@dataclass(frozen=True)
class WitnessReceipt:
    """One external receipt of a journal head.

    Parameters
    ----------
    root : str
        Witnessed root, opaque to the comparison.
    seq : int
        Witnessed head sequence.
    journal_instance : str
        Journal instance the receipt belongs to.
    """

    root: str
    seq: int
    journal_instance: str


@dataclass(frozen=True)
class WitnessView:
    """What one read of a witness found.

    Parameters
    ----------
    reachable : bool
        Whether the witness answered. ``False`` means it could not be reached.
    receipt : WitnessReceipt or None
        The newest receipt, or ``None`` when the witness answered with none.
    """

    reachable: bool
    receipt: WitnessReceipt | None


def startup_witness_decision(
    head_seq: int, journal_instance: str, view: WitnessView
) -> tuple[str, int]:
    """Return whether startup may continue.

    Parameters
    ----------
    head_seq : int
        The local journal's highest sequence.
    journal_instance : str
        The local journal instance.
    view : WitnessView
        The witness read for this start.

    Returns
    -------
    tuple[str, int]
        The decision and the sequence the operator message should name. A
        refusal names the witnessed sequence. Every other decision names the
        local head.
    """
    if not view.reachable:
        return ALLOW_UNREACHABLE, head_seq
    receipt = view.receipt
    if receipt is None:
        return ALLOW, head_seq
    if receipt.journal_instance == journal_instance and receipt.seq > head_seq:
        return REFUSE, receipt.seq
    return ALLOW, head_seq


def read_filesystem_witness(path: Path) -> WitnessView:
    """Read one filesystem witness directory.

    Parameters
    ----------
    path : pathlib.Path
        Directory expected to hold ``receipt.json``. A missing path cannot be
        reached. A directory with no receipt file was reached and holds nothing.

    Returns
    -------
    WitnessView
        The reachability and, when present, the receipt in that file.
    """
    if not path.exists() or not path.is_dir():
        return WitnessView(reachable=False, receipt=None)
    receipt_path = path / "receipt.json"
    if not receipt_path.is_file():
        return WitnessView(reachable=True, receipt=None)
    try:
        document = loads_document(receipt_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return WitnessView(reachable=False, receipt=None)
    if not isinstance(document, dict):
        return WitnessView(reachable=False, receipt=None)
    seq = document.get("seq")
    instance = document.get("journal_instance")
    root = document.get("root")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        return WitnessView(reachable=False, receipt=None)
    if not isinstance(instance, str) or not isinstance(root, str):
        return WitnessView(reachable=False, receipt=None)
    receipt = WitnessReceipt(root=root, seq=seq, journal_instance=instance)
    return WitnessView(reachable=True, receipt=receipt)
