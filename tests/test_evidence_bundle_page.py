# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the page of the evidence bundle says what the code does
"""A reader written from ``docs/evidence-bundle.md`` reads what the package exports."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import bundle_page_reader as page
from synapse_channel.core.acl import EVIDENCE, AclPolicy, AclRule
from synapse_channel.core.forensic_bundle import (
    LEVEL_AUTHORITATIVE,
    LEVEL_FULL,
    AnchorRef,
    ForensicBundleError,
    bundle_digest,
    export_forensic_bundle,
    verify_forensic_bundle,
)
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.signature_suite import SUITE_ED25519, SUITE_HYBRID, SuiteKey, TrustedKey

PAGE = Path(__file__).resolve().parent.parent / "docs" / "evidence-bundle.md"
POLICY = AclPolicy([AclRule(EVIDENCE, "evidence", "forensic-bundle-full", "OPS", "page")])
KEYS = {
    SUITE_ED25519: SuiteKey(SUITE_ED25519, bytes(32)),
    SUITE_HYBRID: SuiteKey(SUITE_HYBRID, bytes(32), bytes(range(32))),
}
ROWS = 11
"""Not a power of two, so the tree has branches of different length."""

pytestmark = pytest.mark.docs_contract


@pytest.fixture
def store(tmp_path: Path) -> Iterator[EventStore]:
    """Yield a journal with claims, releases and chats, one of them beyond ASCII."""
    journal = EventStore(tmp_path / "hub.db")
    for number in range(ROWS):
        kind = (EventKind.CLAIM, EventKind.CHAT, EventKind.RELEASE)[number % 3]
        payload = {
            "task_id": f"T{number}",
            "owner": "P/worker",
            "payload": "Šotek \u2028 \U0001f600",
        }
        journal.append(kind, payload, ts=1_700_000_000.0004 + number / 7, durable=True)
    yield journal
    journal.close()


def exported(store: EventStore, suite: str, level: str, **options: Any) -> dict[str, Any]:
    """Export the rows 3 to 9, so that the tree is larger than the range."""
    return export_forensic_bundle(
        store,
        scope="window:page",
        level=level,
        signing_key=KEYS[suite],
        from_seq=3,
        to_seq=9,
        operator="OPS/auditor",
        acl_policy=POLICY,
        **options,
    )


def table(heading: str) -> dict[str, list[str]]:
    """Return the first table after ``heading``: the names of a row and its other cells."""
    section = PAGE.read_text(encoding="utf-8").split(f"\n## {heading}\n", 1)[1]
    rows: dict[str, list[str]] = {}
    for line in section.split("\n## ", 1)[0].splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if line.startswith("| `"):
            rows.update(dict.fromkeys(re.findall(r"`([a-z_]+)`", cells[0]), cells[1:]))
    return rows


@pytest.mark.parametrize("suite", sorted(KEYS))
@pytest.mark.parametrize("level", [LEVEL_AUTHORITATIVE, LEVEL_FULL])
def test_the_reader_of_the_page_reads_every_export(
    store: EventStore, suite: str, level: str
) -> None:
    """Both levels and both suites are read, and the digest is the published one."""
    bundle = exported(store, suite, level)
    rows = page.read_rows(bundle, KEYS[suite].public_bytes())
    shown = [seq for seq in range(3, 10) if level == LEVEL_FULL or seq % 3 != 2]
    assert sorted(rows) == shown
    kept = {event.seq: event for event in store.read_all()}
    assert all(rows[seq]["row"] == kept[seq].payload for seq in shown)
    assert page.digest_of(bundle) == bundle_digest(bundle)


def test_the_tables_name_the_members_of_a_document(store: EventStore) -> None:
    """No member is missing on the page, and the page invents none."""
    anchors = (AnchorRef("rfc3161", "1", "opaque"),)
    full = exported(store, SUITE_ED25519, LEVEL_FULL, anchor_refs=anchors)
    assert set(table("Members")) == {*full, "critical"}
    entry, stub = table("Entries"), exported(store, SUITE_ED25519, LEVEL_AUTHORITATIVE)
    assert set(entry) == set(full["entries"][0])
    assert set(entry) - {"event_json"} == set(stub["entries"][2])


def test_the_page_says_which_members_are_required(store: EventStore) -> None:
    """Without a required member the bundle is refused by its name, without another not."""
    key = KEYS[SUITE_ED25519]
    trusted = {key.key_id(): TrustedKey(key.suite, key.public_bytes())}
    bundle = exported(store, SUITE_ED25519, LEVEL_FULL)
    for name, cells in table("Members").items():
        without = {member: bundle[member] for member in bundle if member != name}
        if cells[1] == "yes":
            with pytest.raises(ForensicBundleError, match=f"required (field )?'{name}'"):
                verify_forensic_bundle(without, trusted)
            continue
        assert cells[1] == "no", name
        if name == "cell_id":
            # It may be missing, but it is signed: taking it away changes the message.
            with pytest.raises(ForensicBundleError, match="signature verification failed"):
                verify_forensic_bundle(without, trusted)
        else:
            assert verify_forensic_bundle(without, trusted).entry_count == 7


def test_the_digest_leaves_out_what_the_page_says(store: EventStore) -> None:
    """An anchor and the signature do not change the digest; every signed member does."""
    plain = exported(store, SUITE_ED25519, LEVEL_FULL)
    anchors = (AnchorRef("rfc3161", "1", "opaque"),)
    anchored = {**plain, "anchor_refs": [anchor.as_dict() for anchor in anchors]}
    assert bundle_digest(anchored) == bundle_digest(plain) == page.digest_of(anchored)
    assert bundle_digest({**plain, "signature": {}}) == bundle_digest(plain)
    assert bundle_digest({**plain, "scope": "another"}) != bundle_digest(plain)
