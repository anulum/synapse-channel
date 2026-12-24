# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the current approval of an intent, judged from the journal's notes
"""Find the current approval of an intent digest among the notes of the hub journal.

An approval is a progress note of kind ``approval`` whose subject names the
digest, bare or as ``sha256:<hex>``. The latest such note decides: when it is
not ``approved``, the intent has no current approval. For an approved one the
hub also takes, from the same journal:

* whether it went through the verdict gate while the gate was off: a
  ``verdict_gate_bypass`` row by the same author on the same digest, after that
  author's previous note on it and before this one;
* why the verdict gate, evaluated now with the hub's own rules, would refuse
  it, using the approver's project namespace as the gate always does;
* the approver's kind, ``person`` or ``automated``: the ``approval_kind`` row
  the hub wrote when it admitted the note, matched as a bypass row is. A note
  without one, admitted before kinds were recorded, is ``automated``.

Nothing here writes. The caller reads under the hub's mutation lock, so the
notes cannot change between this reading and the answer it leads to.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from synapse_channel.core.approvals import STATE_APPROVED
from synapse_channel.core.operation_attempts import ApprovalFact
from synapse_channel.core.operation_levels import APPROVER_KINDS, KIND_AUTOMATED
from synapse_channel.core.verdict_hub import approval_refusal

if TYPE_CHECKING:
    from synapse_channel.core.decision_notes import DecisionNotes, SubjectRow
    from synapse_channel.core.verdict_hub import VerdictHubPolicy


def current_approval(
    notes: DecisionNotes, policy: VerdictHubPolicy, digest: str
) -> ApprovalFact | None:
    """Return the current approval of ``digest``, or ``None`` when it has none.

    Parameters
    ----------
    notes : DecisionNotes
        The deciding notes of the hub journal.
    policy : VerdictHubPolicy
        The hub's verdict rules; the gate is evaluated as if it were on.
    digest : str
        The intent digest, 64 lower-case hexadecimal characters.

    Returns
    -------
    ApprovalFact | None
        The latest approval note on the digest with its bypass and gate
        findings, or ``None`` when no note names the digest or the latest one
        is a request or a rejection.
    """
    rows = notes.about(digest)
    if not rows.decisions or rows.decisions[-1].value != STATE_APPROVED:
        return None
    *before, latest = rows.decisions
    earlier = max((row.seq for row in before if row.author == latest.author), default=0)

    def beside(found: list[SubjectRow]) -> list[str]:
        """Return what the rows say that the hub wrote for this approval alone."""
        return [
            row.value
            for row in found
            if earlier < row.seq < latest.seq and row.author == latest.author
        ]

    fixed = beside(rows.approver_kinds)
    refusal = approval_refusal(
        notes.recorded(),
        replace(policy, gate_enabled=True),
        f"sha256:{digest}",
        approver=latest.author,
    )
    reasons = () if refusal is None else refusal.reasons
    kind = fixed[-1] if fixed and fixed[-1] in APPROVER_KINDS else KIND_AUTOMATED
    return ApprovalFact(latest.seq, latest.author, bool(beside(rows.bypasses)), reasons, kind)
