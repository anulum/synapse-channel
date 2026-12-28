# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a governed attempt of a real hub that waits for its settlement
"""One attempt from the claim to the independent verification, and the seats that settle it.

It continues ``operation_attempt_scenario``: the worker of ``P`` claims, declares and
opens the attempt, and the checker of ``Q`` observes the effect. Two more seats act
here, each in a project of its own. The admitter of ``ADM`` holds
``operation-admit`` and the custodian of ``CUST`` holds ``operation-custody``. Every
seat presents a token that names it, because the hub settles for nobody else. The
token :data:`SHARED` admits any name, which proves none.
"""

from __future__ import annotations

import tempfile
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import operation_attempt_scenario as scene
from hub_e2e_helpers import AgentHandle, close_agents, connect_agent, running_hub
from synapse_channel.core.acl import OPERATION_ADMIT, OPERATION_CUSTODY, AclPolicy, AclRule
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.execution_outcome import OutcomeState
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.identity_keys import generate_signing_key, write_signing_key
from synapse_channel.core.journal import EventKind
from synapse_channel.core.message_auth import (
    EventSignatureKey,
    EventSignatureTrustBundle,
    MessageReplayCache,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.result_verification import verify_file_change

ADMITTER = "ADM/reviewer"
CUSTODIAN = "CUST/keeper"
SEATS = (scene.WORKER, scene.REVIEWER, scene.APPROVER, scene.CHECKER, ADMITTER, CUSTODIAN)
DESKS = ("ADM/desk", "CUST/desk", "Q/desk", "X/desk", "READ/approver")
"""Further seats that have a token and that a test connects itself."""
SHARED = "settlement-scenario"
CANDIDATE = "commit:" + "1" * 40
CUSTODY_ID = "result-" + "2" * 32
MANIFEST = "3" * 64
REQUEST = "4" * 64
BUNDLE = "5" * 64
STATEMENT = "6" * 64
SETTLEMENT_KINDS = (
    EventKind.OPERATION_ADMISSION,
    EventKind.OPERATION_CUSTODY,
    EventKind.OPERATION_FAIL_CLOSED,
)


def credential(seat: str) -> str:
    """Return the token that admits ``seat`` and nobody else."""
    return f"{SHARED}:{seat}"


def tokens() -> TokenAuthenticator:
    """Return the token of every seat, which names it, and the shared one."""
    named = {credential(seat): (seat,) for seat in (*SEATS, *DESKS)}
    return TokenAuthenticator({SHARED: (), **named})


def enrolled(folder: Path) -> EventSignatureTrustBundle:
    """Write a signing key for every seat to ``folder`` and return the keys as enrolled."""
    folder.mkdir()
    keys = {}
    for number, seat in enumerate(SEATS):
        private = generate_signing_key()
        write_signing_key(folder / f"{number}.pem", private)
        keys[seat] = EventSignatureKey.from_private_key(
            key_id=seat, private_key=private, senders=frozenset({seat})
        )
    return EventSignatureTrustBundle(
        keys=keys, replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=64)
    )


def policy(*more: AclRule) -> AclPolicy:
    """Return the grants of the attempt scenario, those of the two settlers, and ``more``."""
    return AclPolicy(
        [
            *scene.policy().rules,
            AclRule(OPERATION_ADMIT, "claim", "T*", "ADM", "the reviewer admits"),
            AclRule(OPERATION_CUSTODY, "claim", "T*", "CUST", "the keeper retains"),
            *more,
        ]
    )


@dataclass
class Bench:
    """A running hub, its journal, the connected seats and the attempt they made."""

    store: EventStore
    seats: dict[str, AgentHandle]
    uri: str
    hub: SynapseHub
    epoch: int = 0
    digest: str = ""
    attempt: str = ""

    async def open(self, effect: Mapping[str, Any] | None = None, **intent: Any) -> None:
        """Claim, declare, review and approve, and open the attempt; ``intent`` changes it.

        The operation writes a file unless ``effect`` names another effect and its target.
        """
        worker = self.seats[scene.WORKER]
        self.epoch = await scene.claim(worker)
        stated = scene.statement(**intent)
        self.digest = await scene.declare(worker, self.epoch, intent=stated, effect=effect)
        await scene.review(self.seats[scene.REVIEWER], self.digest)
        await scene.approve(self.seats[scene.APPROVER], self.digest)
        opened = await scene.attempt(worker, self.epoch, self.digest, "k1")
        self.attempt = str(opened["attempt_id"])
        assert len(self.attempt) == 32, opened

    async def end(self) -> None:
        """Let the executor report that its attempt is done."""
        report = scene.outcome(OutcomeState.CONFIRMED_DONE)
        kept = await scene.record(self.seats[scene.WORKER], **report)
        assert kept["status"] == "accepted", kept

    async def observe(self, effect: str = "observed") -> int:
        """Let the checker read a real file and return the place of its row.

        The file holds what was declared (``observed``), is missing (``absent``) or cannot
        be read as a file (``unknown``); the record is what the package's verifier says.
        """
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "result.txt"
            if effect == "observed":
                target.write_bytes(scene.TARGET)
            elif effect == "unknown":
                target.mkdir()
            seen = verify_file_change(
                target,
                scene.TARGET_SHA,
                operation_id=scene.OPERATION,
                communication="confirmed_done",
                attempt_id=self.attempt,
            )
        assert seen.effect == effect, seen
        fields = {"record": "verification", "verification": seen.to_json()}
        named = {"task_id": scene.TASK, "operation_id": scene.OPERATION}
        kept = await scene.record(self.seats[scene.CHECKER], **fields, **named)
        assert kept["status"] == "accepted", kept
        return int(kept["seq"])

    async def ask(self, seat: str, request: str, key: str = "", **fields: Any) -> dict[str, Any]:
        """Send one settlement request and return the hub's answer to it."""
        handle = self.seats[seat]
        sent = {"idem_key": key, **fields} if key else fields
        return await scene.answer(
            handle,
            lambda: handle.agent.send_message(request, **sent),
            lambda frame: (
                frame.get("type") == MessageType.OPERATION_SETTLEMENT_RESULT
                and frame.get("request_key") == key
            ),
        )

    def about(self, **changes: Any) -> dict[str, Any]:
        """Return the three names of the attempt; ``changes`` replace or add fields."""
        return {
            "task_id": scene.TASK,
            "operation_id": scene.OPERATION,
            "attempt_id": self.attempt,
            **changes,
        }

    def admission(self, seen: int, **changes: Any) -> dict[str, Any]:
        """Return the fields that admit the attempt after the observation at ``seen``."""
        fields: dict[str, Any] = {
            "verdict": "admitted",
            "reason": "",
            "observation_seq": seen,
            "admission_index": 0,
            "parent_generation": 0,
            "evidence_bundle_sha256": BUNDLE,
            "statement_sha256": STATEMENT,
        }
        return self.about(**(fields | changes))

    def custody(self, admission_sha256: str, **changes: Any) -> dict[str, Any]:
        """Return the fields that retain the result admitted by ``admission_sha256``."""
        fields: dict[str, Any] = {
            "admission_sha256": admission_sha256,
            "candidate_id": CANDIDATE,
            "custody_id": CUSTODY_ID,
            "manifest_sha256": MANIFEST,
            "request_sha256": REQUEST,
        }
        return self.about(**(fields | changes))

    async def status(self, seat: str = scene.CHECKER) -> dict[str, Any]:
        """Return the settlement of the attempt as ``seat`` reads it."""
        named = {"operation_id": scene.OPERATION, "attempt_id": self.attempt}
        return await self.ask(seat, MessageType.OPERATION_SETTLEMENT, **named)

    def rows(self) -> list[tuple[int, str, dict[str, Any]]]:
        """Return the settlement rows of the journal in their order."""
        kept = self.store.read_since(0, kinds=SETTLEMENT_KINDS)
        return [(row.seq, row.kind, dict(row.payload)) for row in kept]


@asynccontextmanager
async def bench(
    store: EventStore,
    *,
    grants: AclPolicy | None = None,
    known: bool = True,
    keys: Path | None = None,
    **options: Any,
) -> AsyncIterator[Bench]:
    """Run a hub on ``store`` with every seat connected; nothing is claimed yet.

    Without ``known`` the hub has no tokens and believes every name. With ``keys``, a
    new folder, it has none either, and every seat signs its registration.
    """
    if keys is not None:
        options |= {"identity_trust_bundle": enrolled(keys), "require_identity_binding": True}
    secured = known and keys is None
    hub = SynapseHub(
        journal=store,
        acl_policy=policy() if grants is None else grants,
        authenticator=tokens() if secured else None,
        **options,
    )
    async with running_hub(hub) as (_hub, uri), AsyncExitStack() as stack:
        seats = {}
        for number, name in enumerate(SEATS):
            token = credential(name) if secured else None
            key = None if keys is None else (keys / f"{number}.pem", name)
            seats[name] = await connect_agent(name, uri, token=token, identity_key=key)
            stack.push_async_callback(close_agents, seats[name])
        yield Bench(store, seats, uri, hub)


@asynccontextmanager
async def ended(store: EventStore, **options: Any) -> AsyncIterator[tuple[Bench, int]]:
    """Run the attempt to its independent verification; yield it with that row's place."""
    async with bench(store, **options) as run:
        await run.open()
        await run.end()
        yield run, await run.observe()
