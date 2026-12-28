# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — write the vectors of the settlement messages with a real hub
"""Write ``tests/fixtures/waist/settlement_v2_vectors.json`` from two journals of a real hub.

Every request, answer and row in the file went through a listening hub. The attempt ids,
times and digests are therefore new in each run, and the file is written once and kept::

    PYTHONPATH=src:tests python tests/_generate_settlement_vectors.py

``tests/test_settlement_vectors.py`` holds the kept file against the code. The signing key
has fixed seeds that stand here for everybody to read, so nothing may ever trust it.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any

import operation_attempt_scenario as scene
import settlement_scenario as settle
from synapse_channel.core.acl import EVIDENCE, AclPolicy, AclRule
from synapse_channel.core.forensic_bundle import LEVEL_FULL, export_forensic_bundle
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.signature_suite import SUITE_HYBRID, SuiteKey, trust_document

FIXTURE = Path(__file__).parent / "fixtures" / "waist" / "settlement_v2_vectors.json"
KEY = SuiteKey(SUITE_HYBRID, bytes(range(32)), bytes(range(32, 64)))
AUDITOR = "OPS/auditor"
DISCLOSURE = AclPolicy([AclRule(EVIDENCE, "evidence", "forensic-bundle-full", "OPS", "vectors")])
ADMIT = MessageType.OPERATION_ADMISSION
RETAIN = MessageType.OPERATION_CUSTODY
WITHDRAW = MessageType.OPERATION_CUSTODY_WITHDRAWAL
_DELIVERY = ("sender", "target", "timestamp", "hub_id")


class Exchanges:
    """The requests to one hub, each with its answer and the row it added."""

    def __init__(self, run: settle.Bench) -> None:
        self.run = run
        self.kept: list[dict[str, Any]] = []

    async def ask(
        self, name: str, caller: str, kind: str, expected: str, fields: dict[str, Any]
    ) -> str:
        """Send one request under its name as key; return the digest of the answer."""
        writes = kind != MessageType.OPERATION_SETTLEMENT
        answer = await self.run.ask(caller, kind, name if writes else "", **fields)
        assert answer["answer"] == expected, (name, answer)
        rows = {seq: {"kind": row_kind, "row": row} for seq, row_kind, row in self.run.rows()}
        self.kept.append(
            {
                "name": name,
                "caller": caller,
                "type": kind,
                "request": {**fields, "idem_key": name} if writes else fields,
                "answer": {key: answer[key] for key in answer if key not in _DELIVERY},
                "journal": rows.get(answer["seq"]),
            }
        )
        return str(answer.get("admission_sha256") or "")

    async def status(self, name: str) -> None:
        """Keep what the hub says about the attempt now."""
        named = {"operation_id": scene.OPERATION, "attempt_id": self.run.attempt}
        await self.ask(name, scene.CHECKER, MessageType.OPERATION_SETTLEMENT, "status", named)


async def kept_then_refused(run: settle.Bench) -> Exchanges:
    """Admit and retain a verified attempt, then correct the verdict and withdraw."""
    done = Exchanges(run)
    admitter, custodian = settle.ADMITTER, settle.CUSTODIAN
    await run.open()
    await done.ask("before-the-end", admitter, ADMIT, "attempt_not_ended", run.admission(1))
    await run.end()
    seen = await run.observe()
    right = run.admission(seen)
    old = run.admission(seen - 1)
    await done.ask("old-observation", admitter, ADMIT, "stale_state", old)
    await done.ask("by-the-executor", scene.WORKER, ADMIT, "actor_forbidden", right)
    claimed = {**right, "authenticated": True}
    await done.ask("unknown-field", admitter, ADMIT, "invalid_request", claimed)
    first = await done.ask("admitted", admitter, ADMIT, "recorded", right)
    another = run.custody("7" * 64)
    await done.ask("another-admission", custodian, RETAIN, "admission_digest_mismatch", another)
    await done.ask("retained", custodian, RETAIN, "recorded", run.custody(first))
    await done.ask("retained-again", custodian, RETAIN, "already_recorded", run.custody(first))
    await done.status("eligible")
    same = run.admission(seen, admission_index=1)
    await done.ask("same-verdict", admitter, ADMIT, "redundant_verdict", same)
    refused = {**same, "verdict": "refused", "reason": "evidence_incomplete"}
    second = await done.ask("corrected-to-refused", admitter, ADMIT, "recorded", refused)
    await done.status("refused-while-retained")
    wrong = run.about(admission_sha256=second, reason="the admission was corrected")
    await done.ask("later-admission", custodian, WITHDRAW, "admission_digest_mismatch", wrong)
    named = {**wrong, "admission_sha256": first}
    await done.ask("withdrawn", custodian, WITHDRAW, "recorded", named)
    await done.status("withdrawn-status")
    return done


async def unclear_then_verified(run: settle.Bench) -> Exchanges:
    """Refuse an attempt whose effect was unclear, then admit it after a new observation."""
    done = Exchanges(run)
    admitter, custodian = settle.ADMITTER, settle.CUSTODIAN
    await run.open()
    await run.end()
    unclear = run.admission(await run.observe("unknown"))
    await done.ask("unclear", admitter, ADMIT, "observation_not_decisive", unclear)
    refused = {**unclear, "verdict": "refused", "reason": "effect_unclear"}
    digest = await done.ask("refused", admitter, ADMIT, "recorded", refused)
    await done.ask("not-admitted", custodian, RETAIN, "no_admitted_row", run.custody(digest))
    seen = await run.observe()
    corrected = run.admission(seen, admission_index=1)
    digest = await done.ask("corrected-to-admitted", admitter, ADMIT, "recorded", corrected)
    third = {**refused, "observation_seq": seen, "admission_index": 2}
    await done.ask("third-verdict", admitter, ADMIT, "correction_limit_reached", third)
    nothing = run.about(admission_sha256=digest, reason="nothing is kept yet")
    await done.ask("nothing-kept", custodian, WITHDRAW, "no_retained_custody", nothing)
    await done.ask("retained", custodian, RETAIN, "recorded", run.custody(digest))
    await done.status("eligible")
    return done


async def _journal(name: str, folder: Path) -> dict[str, Any]:
    """Run one story on a hub of its own and return it with the bundle of its journal."""
    story = {"kept_then_refused": kept_then_refused, "unclear_then_verified": unclear_then_verified}
    store = EventStore(folder / f"{name}.db")
    try:
        async with settle.bench(store) as run:
            done = await story[name](run)
        bundle = export_forensic_bundle(
            store,
            scope=f"attempt:{scene.OPERATION}:{run.attempt}",
            level=LEVEL_FULL,
            signing_key=KEY,
            operator=AUDITOR,
            acl_policy=DISCLOSURE,
        )
    finally:
        store.close()
    return {"name": name, "attempt_id": run.attempt, "exchanges": done.kept, "bundle": bundle}


async def build() -> dict[str, Any]:
    """Return the whole document of vectors."""
    with tempfile.TemporaryDirectory() as folder:
        names = ("kept_then_refused", "unclear_then_verified")
        journals = [await _journal(name, Path(folder)) for name in names]
    return {
        "schema": "synapse.settlement-vectors.v1",
        "note": "The key is public, seeds included. Nothing may trust it.",
        "trust": json.loads(trust_document(KEY)),
        "journals": journals,
    }


if __name__ == "__main__":
    document = json.dumps(asyncio.run(build()), indent=1, sort_keys=True, ensure_ascii=False)
    FIXTURE.write_text(document + "\n", encoding="utf-8")
