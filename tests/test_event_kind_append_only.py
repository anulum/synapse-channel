# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the durable event kinds are append-only
"""Guard that no durable event kind is removed, renamed or redefined (INV-RR-5).

Every journal row names its kind, so a removed kind would orphan the rows an older
release wrote, and a changed value would split one kind into two. A multi-hub follower
that keeps a kind it does not know exactly as served relies on the same rule: a hub that
predates the public view can then only send kinds every newer Core still knows.

The record in ``tests/fixtures/released_event_kinds.json`` holds every kind Core 0.99.70
released. A new kind is appended to it in the change that adds the kind.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from synapse_channel.core.journal import EventKind

_RECORD_PATH = Path(__file__).resolve().parent / "fixtures" / "released_event_kinds.json"
_RECORD_NAME = "tests/fixtures/released_event_kinds.json"


def _defined_kinds() -> dict[str, str]:
    """Return every durable kind constant ``EventKind`` defines, by name."""
    return {
        name: value
        for name, value in vars(EventKind).items()
        if name.isupper() and isinstance(value, str)
    }


def _recorded_kinds() -> dict[str, str]:
    """Return the recorded kinds after checking the record's own shape."""
    document = json.loads(_RECORD_PATH.read_text(encoding="utf-8"))
    assert set(document) == {"schema_version", "complete_at_release", "kinds"}
    assert document["schema_version"] == "synapse-event-kinds.v1"
    assert document["complete_at_release"] == "0.99.70"
    kinds = document["kinds"]
    assert isinstance(kinds, dict)
    assert list(kinds) == sorted(kinds), "keep the record sorted by name"
    assert all(isinstance(value, str) and value for value in kinds.values())
    assert len(set(kinds.values())) == len(kinds), "two recorded names share one value"
    return dict(kinds)


def removed_or_changed(recorded: Mapping[str, str], defined: Mapping[str, str]) -> list[str]:
    """Return one line for each recorded kind that is gone, renamed or redefined."""
    names_by_value: dict[str, list[str]] = {}
    for name, value in defined.items():
        names_by_value.setdefault(value, []).append(name)
    problems: list[str] = []
    for name, value in sorted(recorded.items()):
        if name in defined:
            if defined[name] != value:
                problems.append(
                    f"EventKind.{name} changed its value from {value!r} to {defined[name]!r}"
                )
        elif value in names_by_value:
            renamed = ", ".join(sorted(names_by_value[value]))
            problems.append(f"EventKind.{name} ({value!r}) was renamed to {renamed}")
        else:
            problems.append(f"EventKind.{name} ({value!r}) was removed")
    return problems


def unrecorded(recorded: Mapping[str, str], defined: Mapping[str, str]) -> list[str]:
    """Return one line for each defined kind the record does not hold yet."""
    return [
        f"EventKind.{name} ({defined[name]!r}) is not recorded: append it to {_RECORD_NAME}"
        for name in sorted(set(defined) - set(recorded))
    ]


def test_no_released_event_kind_is_removed_renamed_or_redefined() -> None:
    """Every recorded kind keeps its name and its value: deprecate a kind by keeping it."""
    problems = removed_or_changed(_recorded_kinds(), _defined_kinds())

    assert not problems, "EventKind is append-only (INV-RR-5):\n" + "\n".join(problems)


def test_every_defined_event_kind_is_recorded() -> None:
    """A kind added to ``EventKind`` is appended to the record in the same change."""
    problems = unrecorded(_recorded_kinds(), _defined_kinds())

    assert not problems, "\n".join(problems)


def test_the_guard_names_each_way_a_kind_can_break() -> None:
    """Removal, renaming, a changed value and an unrecorded kind each give their own line."""
    recorded = {"KEPT": "kept", "MOVED": "moved", "GONE": "gone", "REDEFINED": "old"}
    defined = {"KEPT": "kept", "MOVED_TO": "moved", "REDEFINED": "new", "ADDED": "added"}

    assert removed_or_changed(recorded, defined) == [
        "EventKind.GONE ('gone') was removed",
        "EventKind.MOVED ('moved') was renamed to MOVED_TO",
        "EventKind.REDEFINED changed its value from 'old' to 'new'",
    ]
    assert unrecorded(recorded, defined) == [
        f"EventKind.ADDED ('added') is not recorded: append it to {_RECORD_NAME}",
        f"EventKind.MOVED_TO ('moved') is not recorded: append it to {_RECORD_NAME}",
    ]
    assert removed_or_changed(recorded, recorded) == []
    assert unrecorded(recorded, recorded) == []
