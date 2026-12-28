# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the notes that the hub's decisions rest on, read from the journal once
"""Keep the notes that decide, so that a decision does not read the whole journal again.

The hub judges a verdict, a correction, an approval and an operation attempt against every
earlier evidence, verdict, correction and approval note. The journal is their only source: a
request and the bounded in-memory board decide nothing. On a hub that has run for months these
notes lie among a million other events, and the hub serves nobody else while it reads.

:class:`DecisionNotes` therefore reads them once, when the hub starts, and before each decision
only what the journal gained since. A decision costs as much as the journal grew, not as much as
it holds. A note that compaction deletes while the hub runs stays known until the next start.

Only committed rows are kept. A reading inside an open write sees the rows of that write, which
may still be rolled back, so it reads the whole journal and keeps nothing. When the store hides
other rows than before, because their authentication failed, everything is read again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from synapse_channel.core.approvals import APPROVAL_NOTE_KIND, parse_approval_note
from synapse_channel.core.journal import EventKind
from synapse_channel.core.verdict_hub import subject_digest
from synapse_channel.core.verdict_records import VERDICT_RECORD_KINDS
from synapse_channel.core.verdict_staleness import RecordedNote

if TYPE_CHECKING:
    from synapse_channel.core.persistence import EventStore, StoredEvent

DECIDING_KINDS = (
    EventKind.LEDGER_PROGRESS,
    EventKind.VERDICT_GATE_BYPASS,
    EventKind.APPROVAL_KIND,
)
"""The event kinds among which the deciding notes lie."""


@dataclass(frozen=True)
class SubjectRow:
    """One journal row about the approval of one digest.

    Attributes
    ----------
    seq : int
        Journal sequence of the row.
    author : str
        Seat that decided, or whose approval the row describes.
    value : str, default=""
        State of the approval, or the approver's kind; empty for a gate bypass.
    """

    seq: int
    author: str
    value: str = ""


@dataclass
class SubjectRows:
    """Every row about the approval of one digest, in journal order.

    Attributes
    ----------
    decisions : list[SubjectRow], default=field(default_factory=list)
        Approval notes: requests, approvals and rejections.
    bypasses : list[SubjectRow], default=field(default_factory=list)
        Approvals that passed while the verdict gate was off.
    approver_kinds : list[SubjectRow], default=field(default_factory=list)
        The approver's kind, as the hub read it at admission.
    """

    decisions: list[SubjectRow] = field(default_factory=list)
    bypasses: list[SubjectRow] = field(default_factory=list)
    approver_kinds: list[SubjectRow] = field(default_factory=list)


@dataclass
class _Reading:
    """The deciding notes of one journal up to a sequence.

    Attributes
    ----------
    hidden : frozenset[int]
        Rows that the store hid from this reading because their authentication failed.
    through : int, default=0
        Sequence of the last event read.
    recorded : list[RecordedNote], default=field(default_factory=list)
        Evidence, verdict and correction notes in journal order.
    subjects : dict[str, SubjectRows], default=field(default_factory=dict)
        The rows about the approval of each digest.
    """

    hidden: frozenset[int]
    through: int = 0
    recorded: list[RecordedNote] = field(default_factory=list)
    subjects: dict[str, SubjectRows] = field(default_factory=dict)

    def extend(self, journal: EventStore) -> _Reading:
        """Add the events that the journal gained since, and return this reading."""
        for event in journal.iter_events(kinds=DECIDING_KINDS, after_seq=self.through):
            if event.kind == EventKind.LEDGER_PROGRESS:
                self._take_note(event)
            elif event.kind in DECIDING_KINDS:
                self._take_gate_row(event)
            self.through = event.seq
        return self

    def _take_note(self, event: StoredEvent) -> None:
        """Keep one progress note when a decision can rest on it."""
        kind, author, text = (str(event.payload.get(key) or "") for key in _NOTE_FIELDS)
        if kind in VERDICT_RECORD_KINDS:
            self.recorded.append(RecordedNote(seq=event.seq, author=author, kind=kind, text=text))
        approval = parse_approval_note(text) if kind == APPROVAL_NOTE_KIND else None
        rows = None if approval is None else self._rows(approval["subject"])
        if approval is not None and rows is not None:
            rows.decisions.append(SubjectRow(event.seq, author, approval["state"]))

    def _take_gate_row(self, event: StoredEvent) -> None:
        """Keep one row that the hub wrote beside an approval."""
        rows = self._rows(str(event.payload.get("subject") or ""))
        if rows is None:
            return
        author = str(event.payload.get("author") or "")
        if event.kind == EventKind.VERDICT_GATE_BYPASS:
            rows.bypasses.append(SubjectRow(event.seq, author))
        else:
            kind = str(event.payload.get("kind") or "")
            rows.approver_kinds.append(SubjectRow(event.seq, author, kind))

    def _rows(self, subject: str) -> SubjectRows | None:
        """Return the rows of the digest that ``subject`` names, or ``None`` when it names none."""
        digest = subject_digest(subject)
        return None if digest is None else self.subjects.setdefault(digest, SubjectRows())


class DecisionNotes:
    """The deciding notes of one journal, extended before every reading.

    Parameters
    ----------
    journal : EventStore | None
        The hub's journal; without one there are no notes.
    """

    def __init__(self, journal: EventStore | None) -> None:
        self._journal = journal
        self._kept = _Reading(frozenset())
        self._now()

    def recorded(self) -> list[RecordedNote]:
        """Return every evidence, verdict and correction note now in the journal, in order.

        Returns
        -------
        list[RecordedNote]
            A list of the caller's own; a later note does not change it.
        """
        return list(self._now().recorded)

    def about(self, digest: str) -> SubjectRows:
        """Return the approval rows now in the journal that name ``digest``.

        Parameters
        ----------
        digest : str
            A SHA-256 digest, 64 lower-case hexadecimal characters.

        Returns
        -------
        SubjectRows
            The rows in journal order, in lists of the caller's own; empty when none names
            the digest.
        """
        rows = self._now().subjects.get(digest, SubjectRows())
        return SubjectRows(*(list(one) for one in vars(rows).values()))

    def reason_of(self, note: SubjectRow) -> str | None:
        """Return the reason that an approval note gives, read from its journal row.

        Parameters
        ----------
        note : SubjectRow
            One of the ``decisions`` that :meth:`about` returned.

        Returns
        -------
        str | None
            The reason, empty when the note has none; ``None`` when the journal does not
            give the note back.
        """
        journal, seq = self._journal, note.seq
        kinds = (EventKind.LEDGER_PROGRESS,)
        rows = [] if journal is None else journal.read_window(min_seq=seq, max_seq=seq, kinds=kinds)
        parsed = parse_approval_note(str(rows[0].payload.get("text") or "")) if rows else None
        return None if parsed is None else parsed["reason"]

    def _now(self) -> _Reading:
        """Return what the journal holds now; keep it when every row of it is committed."""
        journal = self._journal
        if journal is None:
            return self._kept
        with journal.storage.lock:
            hidden = journal.row_quarantine
            if journal.storage.connection.in_transaction:
                return _Reading(hidden).extend(journal)
            if hidden != self._kept.hidden:
                self._kept = _Reading(hidden)
            return self._kept.extend(journal)


_NOTE_FIELDS = ("kind", "author", "text")
