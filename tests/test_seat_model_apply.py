# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — granted seat model changes and durable recovery
"""Exercise the model operation against owner files, a real ledger and an adapter."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.cli import main
from synapse_channel.cli_model_routing import routing_decision_inputs
from synapse_channel.core.allowance_fingerprint import account_fingerprint
from synapse_channel.core.allowance_ledger import allowance_report, import_allowance
from synapse_channel.core.entitlement_store import EntitlementStoreError, append_event
from synapse_channel.core.journal import EventKind
from synapse_channel.core.multihub_public_view import PUBLIC_VIEW_VERSIONS, public_event_view
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.secure_path import apply_owner_only_file
from synapse_channel.operations.seat_model_apply import ModelApplyContext, apply_to_seat
from synapse_channel.operations.seat_model_journal import ApplyResult, SeatModelJournal
from synapse_channel.operations.seat_model_policy import (
    BoundSeat,
    InvalidSeatReferenceError,
    ModelApplyRequest,
    SeatModel,
    SeatModelRefusalError,
    require_signed_in_seat,
)
from synapse_channel.operations.seat_model_transport import (
    ApplyModel,
    Lifecycle,
    QualifiedSeatModelAdapter,
    Readback,
    SeatState,
)
from synapse_channel.operations.seat_model_transport import (
    _apply as submit_model,
)
from synapse_channel.participants.allowance import (
    AllowanceIdentity,
    AllowanceWindow,
    snapshot,
)
from synapse_channel.participants.routing_journal import record_escalation
from synapse_channel.participants.routing_policy import Effort
from synapse_channel.participants.routing_recommend import Recommendation, RoutingAccount
from test_model_routing import class_payload

_REF = "slot-alpha"
_SUBJECT = "LOCAL/owner-example"
_ACCOUNT = "opaque-account"
_HOST = "private-workstation"
_IDENTITY = "LOCAL/private-builder"
_LABEL = "private-subscribed-label"
_CLOCK = {"host": _HOST, "seat": _IDENTITY, "bucket": "weekly", "seat_ref": _REF}
_REQUEST = ModelApplyRequest(_REF, "review", None, None)
_AUTHORITIES = ["operation-execute", "seat.model.apply"]


def _write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")
    apply_owner_only_file(path)


@dataclass
class Lab:
    """An owner ledger, actual routing files and a controllable observation clock."""

    home: Path
    args: argparse.Namespace
    context: ModelApplyContext
    now: datetime
    sequence: int = 0
    bindings: dict[str, str] = field(default_factory=dict)

    def grant(self, *, component: str = _REF, expires: float | None = None) -> dict[str, object]:
        """Return a current independently scoped grant entry."""
        return {
            "subject": _SUBJECT,
            "permissions": _AUTHORITIES,
            "component": component,
            "expires_at": self.now.timestamp() + 600.125 if expires is None else expires,
        }

    def binding(
        self, clock: dict[str, str] | None, *, account: str = _ACCOUNT, **extra: object
    ) -> None:
        """Append an actual account revision to the owner-local ledger."""

        self.sequence += 1
        event_id = f"account-binding-{self.sequence}"
        allowance: dict[str, object] = {"vendor": "openai", "label": _LABEL, **extra}
        if clock is not None:
            allowance["clock_start"] = clock
        event: dict[str, object] = {
            "event_id": event_id,
            "kind": "account",
            "source": "operator",
            "confidence": "operator",
            "account_id": account,
            "recorded_at": (self.now + timedelta(microseconds=self.sequence)).isoformat(),
            "status": "active",
            "label": _LABEL,
            "credential_ref": "ref:private-example",
            "allowance": allowance,
        }
        if account in self.bindings:
            event["supersedes"] = self.bindings[account]
        assert append_event(self.context.ledger, event)
        self.bindings[account] = event_id

    def policy(self, **updates: object) -> None:
        """Install one owner class and its explicit account list."""
        _write(
            self.args.classes,
            {
                "schema": "synapse.task-classes.v1",
                "classes": [class_payload(**updates)],
                "runners": ["local-runner"],
                "seat_refs": ["review"],
                "accounts": {_ACCOUNT: "subscription"},
            },
        )

    def events(self) -> list[StoredEvent]:
        """Observe real owner-local journal rows."""
        with closing(EventStore(self.context.journal.directory / "events.sqlite3")) as store:
            return list(store.iter_events())

    def pin(self, **fields: str) -> None:
        """Set a partial owner pin in the closed document format."""
        _write(self.context.pins, {"schema": "synapse.seat-pins.v1", "pins": {_REF: fields}})

    def observation(
        self,
        observed: datetime,
        *,
        bucket: str = "weekly",
        fingerprint: str | None = None,
        account: str = _ACCOUNT,
    ) -> None:
        """Record one native allowance window against the bound account."""
        window = AllowanceWindow(bucket, 50, 300, self.now + timedelta(hours=2), True)
        identity = AllowanceIdentity(_LABEL, _IDENTITY, _HOST, observed)
        reading = snapshot("codex", identity, "1.0", (window,), fingerprint=fingerprint)
        import_allowance(self.context.ledger, account, json.dumps(reading).encode(), now=self.now)


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    """Create actual policy files and a fresh native allowance reading without vendor I/O."""
    now = datetime.now(UTC).replace(microsecond=0)
    store = tmp_path / "ledger" / "entitlements.sqlite3"
    args = argparse.Namespace(
        classes=tmp_path / "classes.json",
        bars=tmp_path / "bars.json",
        catalogue=tmp_path / "catalogue.json",
        store=store,
        class_id="review",
        author_vendor=None,
        risk=None,
    )
    context = ModelApplyContext(
        _SUBJECT,
        tmp_path / "grants.json",
        store,
        tmp_path / "seat-pins.json",
        tmp_path / "model-escalations",
        SeatModelJournal(tmp_path / "seat-model-events"),
        lambda at: routing_decision_inputs(args, now=at),
    )
    fixture = Lab(tmp_path, args, context, now)
    fixture.context = replace(context, clock=lambda: fixture.now)
    fixture.binding(_CLOCK)
    fixture.policy()
    _write(context.grants, {"grants": [fixture.grant()]})
    quotes = [
        {
            "provider": "openai",
            "model": model,
            "input_per_1k": price,
            "output_per_1k": price,
            "source_url": "https://example.org/catalogue",
            "currency": "USD",
            "verified_at": now.date().isoformat(),
        }
        for model, price in (("routine", 1), ("premium", 5))
    ]
    _write(args.catalogue, {"schema": "synapse.model-catalog.v1", "rows": quotes})
    _write(
        args.bars,
        {
            "schema": "synapse.model-bars.v1",
            "rows": [
                {"provider": "openai", "model": item["model"], "bar": "strong"} for item in quotes
            ],
        },
    )
    fixture.observation(now - timedelta(minutes=1))
    return fixture


@dataclass
class Adapter:
    """A deterministic holder for the injectable adapter contract."""

    lifecycles: frozenset[Lifecycle] = frozenset({"pre-start", "between-turns"})
    lifecycle: Lifecycle = "pre-start"
    idle: bool = True
    change: Callable[[], object] | None = None
    started: asyncio.Event | None = None
    finish: asyncio.Event | None = None
    readback: Readback = "verified"
    sends: int = 0
    reserved: int = 0

    def observe(self, binding: BoundSeat) -> SeatState:
        """Return the known seat state before and under the reservation."""
        return SeatState(self.lifecycle, self.idle)

    @asynccontextmanager
    async def reserve(
        self, _binding: BoundSeat, _state: SeatState, _target: SeatModel, /
    ) -> AsyncIterator[ApplyModel]:
        """Inject a controlled change between precheck and post-reservation recheck."""
        self.reserved += 1
        if self.change is not None:
            self.change()

        async def apply() -> Readback:
            self.sends += 1
            if self.started is not None:
                self.started.set()
            if self.finish is not None:
                await self.finish.wait()
            return self.readback

        yield apply


def _cli_args(lab: Lab) -> list[str]:
    return [
        "models",
        "apply",
        "--seat",
        _REF,
        "--class",
        "review",
        "--subject",
        _SUBJECT,
        "--grants",
        str(lab.context.grants),
        "--classes",
        str(lab.args.classes),
        "--catalogue",
        str(lab.args.catalogue),
        "--bars",
        str(lab.args.bars),
        "--store",
        str(lab.args.store),
        "--pins",
        str(lab.context.pins),
        "--journal-directory",
        str(lab.context.journal.directory),
    ]


def test_default_apply_reports_no_transport_without_exposing_identity(
    lab: Lab, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run the actual models CLI with a private ledger and no installed adapter."""
    monkeypatch.setenv("SYN_IDENTITY", _SUBJECT)
    assert main(_cli_args(lab)) == 2
    output = capsys.readouterr().out
    assert json.loads(output)["reason"] == "no_transport"
    rows = lab.events()
    assert [row.kind for row in rows] == [EventKind.SEAT_MODEL_APPLY_REFUSED]
    rendered = output + json.dumps([row.payload for row in rows])
    assert all(marker not in rendered for marker in (_HOST, _IDENTITY, _LABEL, str(lab.home)))


@pytest.mark.parametrize(
    "style", ["wildcard", "expired", "ambiguous", "union", "nonfinite", "missing"]
)
async def test_grant_failures_do_not_dispatch(lab: Lab, style: str) -> None:
    """Refuse incomplete, stale or superficially matching authority before reservation."""
    entries = [lab.grant()]
    if style == "wildcard":
        entries = [lab.grant(component="*")]
    elif style == "expired":
        entries = [lab.grant(expires=lab.now.timestamp())]
    elif style == "ambiguous":
        entries = [lab.grant(), lab.grant()]
    elif style == "union":
        entries = [{**lab.grant(), "permissions": [item]} for item in _AUTHORITIES]
    elif style == "nonfinite":
        entries = [lab.grant(expires=float("inf"))]
    elif style == "missing":
        entries = []
    _write(lab.context.grants, {"grants": entries})
    adapter = Adapter()
    result = await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    assert result.reason == "grant" and adapter.reserved == adapter.sends == 0
    assert not lab.context.journal.directory.exists()


@pytest.mark.parametrize(
    "change", ["busy", "pin", "grant", "binding", "replacement-grant", "observation", "lifecycle"]
)
async def test_reservation_is_rechecked_before_an_intent(lab: Lab, change: str) -> None:
    """Refuse a change made by the owner or the seat between the two inspections."""
    adapter = Adapter()
    reason = {
        "busy": "seat_busy",
        "pin": "owner_pin",
        "grant": "grant",
        "binding": "account_mismatch",
        "replacement-grant": "grant",
        "observation": "stale",
        "lifecycle": "seat_busy",
    }[change]

    def modify() -> None:
        if change == "busy":
            adapter.idle = False
        elif change == "pin":
            lab.pin(model="openai/premium")
        elif change == "grant":
            _write(lab.context.grants, {"grants": [lab.grant(expires=lab.now.timestamp())]})
        elif change == "replacement-grant":
            _write(lab.context.grants, {"grants": [lab.grant(expires=lab.now.timestamp() + 90)]})
        elif change == "observation":
            lab.observation(lab.now)
        elif change == "lifecycle":
            adapter.lifecycle = "between-turns"
        else:
            lab.binding({**_CLOCK, "seat": "LOCAL/different-seat"})

    adapter.change = modify
    result = await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    assert result.reason == reason and adapter.reserved == 1 and adapter.sends == 0
    assert all(row.kind != EventKind.SEAT_MODEL_APPLY_INTENT for row in lab.events())


@pytest.mark.parametrize(
    "mode", ["stale", "no_candidate", "runner_class", "owner_pin", "account_mismatch"]
)
async def test_prechecks_cover_each_policy_refusal(lab: Lab, mode: str) -> None:
    """Apply exact refusal precedence before opening a transport reservation."""
    if mode == "stale":
        later = lab.now + timedelta(minutes=11)
        lab.context = replace(lab.context, clock=lambda: later)
        _write(lab.context.grants, {"grants": [lab.grant(expires=later.timestamp() + 60)]})
    elif mode == "no_candidate":
        lab.policy(quality_bar="frontier")
    elif mode == "runner_class":
        lab.policy(runner="local-runner")
    elif mode == "owner_pin":
        lab.pin(effort="max")
    elif mode == "account_mismatch":
        lab.binding(_CLOCK, account="opaque-duplicate")
    adapter = Adapter()
    result = await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    assert result.reason == mode and adapter.reserved == 0


async def test_concurrent_repetition_returns_inflight_then_committed_result(lab: Lab) -> None:
    """Reuse the stable observation digest while one adapter holds the reservation."""
    adapter = Adapter(started=asyncio.Event(), finish=asyncio.Event())
    assert adapter.started is not None and adapter.finish is not None
    context = replace(lab.context, transport=adapter)
    pending = asyncio.create_task(apply_to_seat(_REQUEST, context))
    await asyncio.wait_for(adapter.started.wait(), timeout=HANG_GUARD_SECONDS)
    replay = await apply_to_seat(_REQUEST, context)
    assert replay.state == "in_flight"
    adapter.finish.set()
    complete = await pending
    assert complete.state == "applied" and complete.digest == replay.digest
    lab.now += timedelta(seconds=1)
    adapter.idle = False
    assert await apply_to_seat(_REQUEST, context) == complete
    assert await apply_to_seat(_REQUEST, replace(context, transport=None)) == complete
    assert adapter.sends == 1
    intent, outcome = lab.events()
    assert [intent.kind, outcome.kind] == [
        EventKind.SEAT_MODEL_APPLY_INTENT,
        EventKind.SEAT_MODEL_APPLIED,
    ]
    assert intent.payload["from"] is None and outcome.payload["verification"] == "verified"


async def test_crash_recovery_records_unknown_and_never_resubmits(lab: Lab) -> None:
    """Recover a durable in-flight intent from another invocation after cancellation."""
    adapter = Adapter(started=asyncio.Event(), finish=asyncio.Event())
    assert adapter.started is not None
    context = replace(lab.context, transport=adapter)
    pending = asyncio.create_task(apply_to_seat(_REQUEST, context))
    await asyncio.wait_for(adapter.started.wait(), timeout=HANG_GUARD_SECONDS)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    context = replace(context, journal=SeatModelJournal(lab.context.journal.directory))
    first = await apply_to_seat(_REQUEST, context)
    assert first.state == "unknown"
    assert await apply_to_seat(_REQUEST, context) == first and adapter.sends == 1
    assert [row.kind for row in lab.events()] == [
        EventKind.SEAT_MODEL_APPLY_INTENT,
        EventKind.SEAT_MODEL_APPLY_UNKNOWN,
    ]


@pytest.mark.parametrize(
    "style",
    ["invalid-json", "duplicate-keys", "other-seat-invalid", "schema", "ref", "vendor", "link"],
)
async def test_present_pins_fail_closed_for_every_seat(lab: Lab, style: str) -> None:
    """Refuse a malformed pin document even if the requested seat has no pin."""
    pins = lab.context.pins
    if style == "link":
        external = lab.home / "valid-pins.json"
        _write(external, {"schema": "synapse.seat-pins.v1", "pins": {}})
        pins.hardlink_to(external)
    else:
        raw = {
            "invalid-json": "{",
            "duplicate-keys": '{"schema":"synapse.seat-pins.v1","pins":{},"pins":{}}',
            "other-seat-invalid": '{"schema":"synapse.seat-pins.v1","pins":{"slot-other":{}}}',
            "schema": '{"schema":"pins","pins":{}}',
            "ref": '{"schema":"synapse.seat-pins.v1","pins":{"bad/ref":{"effort":"high"}}}',
            "vendor": (
                '{"schema":"synapse.seat-pins.v1","pins":{"slot-alpha":{"model":"example/model"}}}'
            ),
        }[style]
        pins.write_text(raw, encoding="utf-8")
        apply_owner_only_file(pins)
    adapter = Adapter()
    outcome = await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    assert outcome.reason == "owner_pin" and adapter.reserved == 0


@pytest.mark.parametrize("state", ["no-lifecycle", "unsupported", "busy"])
async def test_transport_precedence(lab: Lab, state: str) -> None:
    """Recognize lifecycle qualification before assessing idle state."""
    adapter = Adapter(idle=False)
    if state == "no-lifecycle":
        adapter.lifecycles = frozenset()
    elif state == "unsupported":
        adapter.lifecycles = frozenset({"between-turns"})
    outcome = await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    expected = "seat_busy" if state == "busy" else "no_transport"
    assert outcome.reason == expected and adapter.reserved == 0


@pytest.mark.parametrize(
    "mode",
    [
        "verified",
        "mismatch",
        "unverified",
        "refuse-ready",
        "broken-reply",
        "lost",
        "nonzero",
        "readback",
        "account-mismatch",
        "account-missing",
        "account-invalid",
    ],
)
async def test_qualified_adapter_uses_a_real_process_and_durable_intent(
    lab: Lab, caplog: pytest.LogCaptureFixture, mode: str
) -> None:
    """Drive the qualified subprocess pipe with a local stand-in for the seat."""
    program = lab.home / "seat_adapter.py"
    capture = lab.home / "adapter-applied.json"
    program.write_text(
        "import json\nfrom pathlib import Path\nimport sys\n"
        "mode, receipt, handshake = sys.argv[1:]\n"
        "ready = json.loads(handshake)\n"
        'if mode == "refuse-ready":\n    ready["status"] = "busy"\n'
        "print(json.dumps(ready), flush=True)\n"
        "raw = sys.stdin.readline()\n"
        "if not raw:\n    raise SystemExit()\n"
        "request = json.loads(raw)\n"
        'Path(receipt).write_text(raw, encoding="utf-8")\n'
        'if mode == "lost":\n    raise SystemExit(3)\n'
        'if mode == "broken-reply":\n    print("invalid acknowledgement")\n'
        "else:\n"
        '    observed = {**request["to"], "account_id": ready["account_id"]}\n'
        '    if mode == "mismatch":\n        observed["model"] = "different"\n'
        '    if mode == "account-mismatch":\n        observed["account_id"] = "other-account"\n'
        '    if mode == "account-missing":\n        del observed["account_id"]\n'
        '    if mode == "account-invalid":\n        observed["account_id"] = 123\n'
        '    if mode == "unverified":\n        observed = None\n'
        '    if mode == "readback":\n        observed = {"model": "routine"}\n'
        '    print(json.dumps({"status": "applied", "observed": observed}))\n'
        '    if mode == "nonzero":\n        raise SystemExit(3)\n',
        encoding="utf-8",
    )
    prior = SeatModel("openai", "routine", Effort.MEDIUM)

    def command(binding: BoundSeat, state: SeatState, target: SeatModel) -> tuple[str, ...]:
        ready = {
            "status": "ready",
            "host": binding.host,
            "seat": binding.identity,
            "account_id": binding.account_id,
            "lifecycle": state.lifecycle,
            "to": target.to_payload(),
        }
        return sys.executable, str(program), mode, str(capture), json.dumps(ready)

    adapter = QualifiedSeatModelAdapter(
        frozenset({"between-turns"}),
        lambda _binding: SeatState("between-turns", True, prior),
        command,
    )
    # The callback remains a replaceable field for callers that rebind a seat.
    rebound = replace(adapter, observe=adapter.observe)
    assert rebound.observe is adapter.observe
    context = replace(lab.context, transport=rebound)
    outcome = await apply_to_seat(_REQUEST, context)
    events = lab.events()
    if mode == "refuse-ready":
        assert outcome.reason == "seat_busy" and not capture.exists()
        assert [row.kind for row in events] == [EventKind.SEAT_MODEL_APPLY_REFUSED]
        return
    wire = json.loads(capture.read_text(encoding="utf-8"))
    assert wire == {"action": "apply", "to": events[0].payload["to"]}
    assert events[0].kind == EventKind.SEAT_MODEL_APPLY_INTENT
    assert events[0].payload["from"] == prior.to_payload()
    assert await apply_to_seat(_REQUEST, context) == outcome
    assert lab.events() == events
    if mode in (
        "broken-reply",
        "lost",
        "nonzero",
        "readback",
        "account-missing",
        "account-invalid",
    ):
        assert outcome.state == "unknown" and events[-1].kind == EventKind.SEAT_MODEL_APPLY_UNKNOWN
    else:
        verification = "mismatch" if mode == "account-mismatch" else mode
        assert outcome.state == "applied" and outcome.verification == verification
        assert events[-1].kind == EventKind.SEAT_MODEL_APPLIED
        assert events[-1].payload["verification"] == verification
    assert all('"account_id"' not in json.dumps(event.payload) for event in events)
    assert "other-account" not in caplog.text
    assert ("read-back differs" in caplog.text) == (mode in ("mismatch", "account-mismatch"))


@pytest.mark.parametrize(
    "mode", ["eligible", "old", "future", "other-class", "other-account", "bad-target", "pin"]
)
async def test_escalation_uses_the_current_eligible_account_and_a_distinct_digest(
    lab: Lab, mode: str
) -> None:
    """Journal a real escalation and enforce its current choice, age and owner pin."""
    adapter = Adapter()
    context = replace(lab.context, transport=adapter)
    advisory, _ = context.read_decision(lab.now)
    alternative = next(row for row in advisory.ranked if row != advisory.chosen)
    target = f"{alternative.provider}/{alternative.model}"
    stamp = lab.now + {
        "old": timedelta(minutes=-11),
        "future": timedelta(seconds=1),
    }.get(mode, timedelta())
    event_id = record_escalation(
        context.escalations, advisory, target, "Review another eligible model", now=stamp
    )
    if mode in ("other-class", "other-account", "bad-target"):
        path = context.escalations / event_id / "event.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        name = {"other-class": "class", "other-account": "account_id", "bad-target": "escalated"}[
            mode
        ]
        payload[name] = "unmatched"
        _write(path, payload)
    if mode == "pin":
        assert advisory.chosen is not None
        lab.pin(model=f"{advisory.chosen.provider}/{advisory.chosen.model}")
    escalated = replace(_REQUEST, escalation_ref=event_id)
    outcome = await apply_to_seat(escalated, context)
    if mode == "eligible":
        ordinary = await apply_to_seat(_REQUEST, context)
        assert outcome.state == ordinary.state == "applied"
        assert outcome.digest != ordinary.digest
        recorded = lab.events()[0].payload["to"]
        assert recorded == {
            "provider": alternative.provider,
            "model": alternative.model,
            "effort": alternative.effort.value,
        }
        assert adapter.sends == 2
    else:
        assert outcome.reason == ("owner_pin" if mode == "pin" else "stale")
        assert adapter.sends == 0


@pytest.mark.parametrize("shift", [timedelta(seconds=1), timedelta(minutes=-11)])
@pytest.mark.parametrize("clock", ["ledger", "catalogue"])
async def test_choice_refuses_future_or_stale_evidence(
    lab: Lab, shift: timedelta, clock: str
) -> None:
    """Reject a skewed recommendation timestamp even if the live model is eligible."""

    def decision(at: datetime) -> tuple[Recommendation, Mapping[str, RoutingAccount]]:
        result, accounts = lab.context.read_decision(at)
        if clock == "ledger":
            return replace(result, ledger_as_of=at + shift), accounts
        days = 1 if shift > timedelta() else -31
        return replace(result, catalogue_as_of=at.date() + timedelta(days=days)), accounts

    adapter = Adapter()
    ctx = replace(lab.context, transport=adapter, read_decision=decision)
    assert (await apply_to_seat(_REQUEST, ctx)).reason == "stale"
    assert adapter.reserved == 0


@pytest.mark.parametrize("version", PUBLIC_VIEW_VERSIONS)
@pytest.mark.parametrize(
    "kind",
    [
        EventKind.SEAT_MODEL_APPLY_INTENT,
        EventKind.SEAT_MODEL_APPLIED,
        EventKind.SEAT_MODEL_APPLY_REFUSED,
        EventKind.SEAT_MODEL_APPLY_UNKNOWN,
        EventKind.SEAT_MODEL_APPLY_RESOLVED,
    ],
)
def test_seat_model_events_remain_owner_local_in_every_released_view(
    version: str, kind: str
) -> None:
    """Verify that a peer projection withholds the entire private event."""
    record = StoredEvent(17, 17.0, kind, {"seat_ref": _REF, "to": {"model": "routine"}})
    public = public_event_view(record, version=version)
    assert public == StoredEvent(17, 17.0, kind, {"_withheld": version})


async def test_opaque_ref_cannot_record_a_private_registry_name(lab: Lab) -> None:
    """Refuse a known registry identifier before opening a journal."""
    ctx = replace(lab.context, registry_names=("PrivateSeat",))
    with pytest.raises(InvalidSeatReferenceError, match="invalid opaque seat reference"):
        await apply_to_seat(replace(_REQUEST, seat_ref="slot-privateseat"), ctx)
    assert not ctx.journal.directory.exists()


async def test_refusal_window_is_shared_and_retains_immutable_history(lab: Lab) -> None:
    """Use a separate CLI process and the same durable journal."""
    first = await apply_to_seat(_REQUEST, lab.context)
    assert first.reason == "no_transport"
    (earlier,) = lab.events()
    external = subprocess.run(
        [
            sys.executable,
            "-c",
            "from synapse_channel.cli import main; raise SystemExit(main())",
            *_cli_args(lab),
        ],
        env={**os.environ, "SYN_IDENTITY": _SUBJECT},
        capture_output=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )
    assert external.returncode == 2 and json.loads(external.stdout)["reason"] == "no_transport"
    assert await apply_to_seat(_REQUEST, lab.context) == first
    assert lab.events() == [earlier]
    lab.now += timedelta(minutes=10)
    lab.observation(lab.now)
    _write(lab.context.grants, {"grants": [lab.grant(expires=lab.now.timestamp() + 60)]})
    reopened = replace(lab.context, journal=SeatModelJournal(lab.context.journal.directory))
    assert (await apply_to_seat(_REQUEST, reopened)).reason == "no_transport"
    original, later = lab.events()
    assert original == earlier
    assert later.ts - earlier.ts == timedelta(minutes=10).total_seconds()
    assert earlier.payload["suppressed_prior"] == 0
    assert later.payload["suppressed_prior"] == 2

    assert (await apply_to_seat(_REQUEST, reopened)).reason == "no_transport"
    assert lab.events() == [earlier, later]
    for expected_count in (1, 0):
        lab.now += timedelta(minutes=10)
        lab.observation(lab.now)
        _write(lab.context.grants, {"grants": [lab.grant(expires=lab.now.timestamp() + 60)]})
        assert (await apply_to_seat(_REQUEST, reopened)).reason == "no_transport"
        assert lab.events()[-1].payload["suppressed_prior"] == expected_count
    assert lab.events()[:2] == [earlier, later]


async def test_suppressed_count_survives_a_refusal_append_failure(lab: Lab) -> None:
    """Keep the old window's count if SQLite rolls back the next refusal."""
    first = await apply_to_seat(_REQUEST, lab.context)
    assert first.reason == "no_transport"
    assert await apply_to_seat(_REQUEST, lab.context) == first
    (earlier,) = lab.events()
    lab.now += timedelta(minutes=10)
    lab.observation(lab.now)
    _write(lab.context.grants, {"grants": [lab.grant(expires=lab.now.timestamp() + 60)]})
    path = lab.context.journal.directory / "events.sqlite3"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            """
            CREATE TRIGGER stop_refusal_append BEFORE INSERT ON events
            WHEN NEW.kind = 'seat_model_apply_refused'
            BEGIN
                SELECT RAISE(ABORT, 'refusal append stopped');
            END
            """
        )

    reopened = replace(lab.context, journal=SeatModelJournal(lab.context.journal.directory))
    with pytest.raises(sqlite3.IntegrityError, match="refusal append stopped"):
        await apply_to_seat(_REQUEST, reopened)
    assert lab.events() == [earlier]
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("DROP TRIGGER stop_refusal_append")
    assert (await apply_to_seat(_REQUEST, reopened)).reason == "no_transport"
    original, later = lab.events()
    assert original == earlier
    assert later.payload["suppressed_prior"] == 1


@pytest.mark.parametrize(
    ("option", "value", "message"),
    [
        ("--subject", "LOCAL/another-caller", "invalid or unavailable owner inputs"),
        ("--timeout", "0", "invalid or unavailable owner inputs"),
        ("--seat", "bad/ref", "invalid opaque seat reference"),
        ("--class", "unknown", "the requested task class is unregistered"),
        ("--escalation-ref", "short", "invalid or unavailable owner inputs"),
    ],
)
def test_cli_refuses_invalid_owner_requests_without_recording_an_intent(
    lab: Lab,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    option: str,
    value: str,
    message: str,
) -> None:
    """Exercise the public command's validation and error reporting."""
    monkeypatch.setenv("SYN_IDENTITY", _SUBJECT)
    assert main([*_cli_args(lab), option, value]) == 2
    captured = capsys.readouterr()
    assert not captured.out and message in captured.err
    path = lab.context.journal.directory / "events.sqlite3"
    if path.exists():
        assert lab.events() == []


@pytest.mark.parametrize(("readback", "code"), [("verified", 0), ("mismatch", 3)])
def test_cli_replays_a_durable_result_without_an_adapter(
    lab: Lab,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    readback: Readback,
    code: int,
) -> None:
    """Read a real committed apply result via the installed command path."""
    monkeypatch.setenv("SYN_IDENTITY", _SUBJECT)
    context = replace(lab.context, transport=Adapter(readback=readback))
    result = asyncio.run(apply_to_seat(_REQUEST, context))
    journal = lab.events()
    assert result.state == "applied" and result.verification == readback
    assert main(_cli_args(lab)) == code
    assert json.loads(capsys.readouterr().out) == result.to_payload()
    assert lab.events() == journal


def test_allowance_ref_round_trips_through_the_owner_report(lab: Lab) -> None:
    """Expose the optional owner binding in the real allowance projection."""
    before = allowance_report(lab.context.ledger, as_of=lab.now)
    assert before["accounts"][_ACCOUNT]["clock_start"] == _CLOCK
    with pytest.raises(EntitlementStoreError, match="opaque reference"):
        lab.binding({**_CLOCK, "seat_ref": "bad/ref"})
    after = allowance_report(lab.context.ledger, as_of=lab.now)
    assert after["accounts"][_ACCOUNT]["clock_start"] == _CLOCK


@pytest.mark.parametrize("state", ["missing", "invalid"])
async def test_absent_or_unreadable_owner_ledger_refuses_dispatch(lab: Lab, state: str) -> None:
    """Keep apply offline when the selected ledger is absent or fails SQLite validation."""
    store = lab.home / "replacement" / "entitlements.sqlite3"
    if state == "invalid":
        store.parent.mkdir(mode=0o700)
        store.write_bytes(b"not a SQLite database")
        apply_owner_only_file(store)
    lab.args.store = store
    adapter = Adapter()
    context = replace(lab.context, ledger=store, transport=adapter)
    if state == "missing":
        assert (await apply_to_seat(_REQUEST, context)).reason == "no_candidate"
        assert not store.exists()
    else:
        with pytest.raises(EntitlementStoreError, match="current allowance bindings"):
            await apply_to_seat(_REQUEST, context)
    assert adapter.reserved == adapter.sends == 0


@pytest.mark.parametrize(
    "document",
    [
        '{"grants":[],"grants":[]}',
        '{"grants":[],"unexpected":true}',
    ],
)
async def test_owner_grant_reader_rejects_an_ambiguous_document(lab: Lab, document: str) -> None:
    """Refuse duplicate fields or an invalid envelope before any reservation."""
    lab.context.grants.write_text(document, encoding="utf-8")
    apply_owner_only_file(lab.context.grants)
    adapter = Adapter()
    context = replace(lab.context, transport=adapter)
    assert (await apply_to_seat(_REQUEST, context)).reason == "grant"
    assert adapter.reserved == adapter.sends == 0


async def test_seat_becoming_a_private_reference_during_reservation_aborts(lab: Lab) -> None:
    """Recheck the current ledger names before committing any intent."""
    adapter = Adapter(change=lambda: lab.binding({**_CLOCK, "seat": "LOCAL/slot-alpha"}))
    with pytest.raises(InvalidSeatReferenceError, match="invalid opaque seat reference"):
        await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    assert adapter.reserved == 1 and adapter.sends == 0
    assert lab.events() == []


async def test_another_request_cannot_open_a_held_seat_reservation(lab: Lab) -> None:
    """Refuse a new digest while a different operation owns the seat lock."""
    adapter = Adapter()
    context = replace(lab.context, transport=adapter)
    with context.journal.seat_lock(_REF) as held:
        assert held
        result = await apply_to_seat(_REQUEST, context)
    assert result.reason == "seat_busy" and adapter.reserved == adapter.sends == 0
    assert [row.kind for row in lab.events()] == [EventKind.SEAT_MODEL_APPLY_REFUSED]


@pytest.mark.parametrize("fault", ["digest", "verification"])
async def test_corrupt_owner_history_blocks_a_fresh_apply(lab: Lab, fault: str) -> None:
    """Reject invalid historical results in the real local event database."""
    journal = lab.context.journal
    journal.refuse(_REF, ApplyResult("refused", reason="grant"), now=lab.now)
    payload = {
        "seat_ref": _REF,
        "recommendation_digest": "sha256:" + "0" * 64,
        "verification": "verified",
    }
    payload["recommendation_digest" if fault == "digest" else "verification"] = "invalid"
    with closing(EventStore(journal.directory / "events.sqlite3")) as store:
        store.append(EventKind.SEAT_MODEL_APPLIED, payload, durable=True)
    adapter = Adapter()
    with pytest.raises(ValueError, match="invalid model apply history"):
        await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    assert adapter.reserved == adapter.sends == 0
    assert lab.events()[-1].payload == payload


async def test_recovery_keeps_other_seats_pending(lab: Lab) -> None:
    """An apply may only recover durable intents belonging to its own seat."""
    journal = lab.context.journal
    journal.refuse(_REF, ApplyResult("refused", reason="grant"), now=lab.now)
    payload = {"seat_ref": "slot-other", "recommendation_digest": "sha256:" + "0" * 64}
    with closing(EventStore(journal.directory / "events.sqlite3")) as store:
        store.append(EventKind.SEAT_MODEL_APPLY_INTENT, payload, durable=True)
    result = await apply_to_seat(_REQUEST, replace(lab.context, transport=Adapter()))
    assert result.state == "applied"
    events = lab.events()
    assert events[1].payload == payload
    assert all(row.kind != EventKind.SEAT_MODEL_APPLY_UNKNOWN for row in events)


def test_journal_refuses_unusable_reference_and_refusal(lab: Lab) -> None:
    """Reject invalid inputs at the public journal boundary before changing state."""
    journal = lab.context.journal
    with (
        pytest.raises(ValueError, match="invalid opaque seat reference"),
        journal.seat_lock("bad/ref"),
    ):
        pytest.fail("invalid reference reserved a seat")
    with pytest.raises(ValueError, match="a refusal needs a reason"):
        journal.refuse(_REF, ApplyResult("refused"), now=lab.now)
    assert not journal.directory.exists()


async def test_valid_pins_are_scoped_and_allow_the_matching_choice(lab: Lab) -> None:
    """A valid model and effort on a different seat do not affect the requested seat."""
    recommendation, _ = lab.context.read_decision(lab.now)
    chosen = recommendation.chosen
    assert chosen is not None
    _write(
        lab.context.pins,
        {
            "schema": "synapse.seat-pins.v1",
            "pins": {
                "slot-other": {"model": "openai/premium", "effort": "max"},
                _REF: {"model": f"{chosen.provider}/{chosen.model}", "effort": chosen.effort.value},
            },
        },
    )
    adapter = Adapter()
    outcome = await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    assert outcome.state == "applied" and adapter.sends == 1


async def test_apply_refuses_when_a_different_account_owns_the_reference(lab: Lab) -> None:
    """Keep the computed model's account binding even if an owner moved the seat reference."""
    lab.binding(None)
    lab.binding(_CLOCK, account="opaque-alternative")
    adapter = Adapter()
    outcome = await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    assert outcome.reason == "account_mismatch"
    assert adapter.reserved == adapter.sends == 0


@pytest.mark.parametrize("subject", ["", "  "])
async def test_unusable_subject_refuses_even_a_matching_grant(lab: Lab, subject: str) -> None:
    """Reject a missing identity before touching the owner ledger or journal."""
    _write(lab.context.grants, {"grants": [{**lab.grant(), "subject": subject}]})
    adapter = Adapter()
    result = await apply_to_seat(_REQUEST, replace(lab.context, subject=subject, transport=adapter))
    assert result.reason == "grant"
    assert adapter.reserved == adapter.sends == 0
    assert not lab.context.journal.directory.exists()


def test_cli_requires_a_nonempty_subject(
    lab: Lab, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unspecified identity or whitespace subject cannot open owner state."""
    monkeypatch.delenv("SYN_IDENTITY", raising=False)
    assert main([*_cli_args(lab), "--subject", " "]) == 2
    assert "invalid or unavailable owner inputs" in capsys.readouterr().err
    assert not lab.context.journal.directory.exists()


@pytest.mark.parametrize(
    "private_name", [_ACCOUNT, _LABEL, "standalone-account", "standalone-label"]
)
async def test_opaque_reference_rejects_account_ids_and_labels(lab: Lab, private_name: str) -> None:
    """Apply may use an account binding without copying it into the public reference."""
    assert append_event(
        lab.context.ledger,
        {
            "event_id": "standalone-account-event",
            "kind": "account",
            "source": "operator",
            "confidence": "operator",
            "account_id": "standalone-account",
            "recorded_at": lab.now.isoformat(),
            "status": "active",
            "label": "standalone-label",
        },
    )
    ref = f"seat-{private_name}"
    _write(lab.context.grants, {"grants": [lab.grant(component=ref)]})
    with pytest.raises(InvalidSeatReferenceError, match="invalid opaque seat reference"):
        await apply_to_seat(replace(_REQUEST, seat_ref=ref), lab.context)
    assert not lab.context.journal.directory.exists()


async def test_denied_apply_cannot_read_the_owner_ledger(lab: Lab) -> None:
    """A bad grant wins before even a corrupt owner ledger can be opened."""
    _write(lab.context.grants, {"grants": []})
    lab.context.ledger.write_bytes(b"invalid ledger")
    refused = await apply_to_seat(_REQUEST, lab.context)
    assert refused.reason == "grant"
    assert not lab.context.journal.directory.exists()


async def _interrupted_apply(lab: Lab) -> Adapter:
    adapter = Adapter(started=asyncio.Event(), finish=asyncio.Event())
    assert adapter.started is not None
    task = asyncio.create_task(apply_to_seat(_REQUEST, replace(lab.context, transport=adapter)))
    await asyncio.wait_for(adapter.started.wait(), HANG_GUARD_SECONDS)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    return adapter


async def test_unauthorized_attempt_cannot_recover_a_pending_intent(lab: Lab) -> None:
    """A denied request leaves real pending journal history unchanged."""
    original = await _interrupted_apply(lab)
    (intent,) = lab.events()
    assert intent.kind == EventKind.SEAT_MODEL_APPLY_INTENT and original.sends == 1
    _write(lab.context.grants, {"grants": []})
    assert (await apply_to_seat(_REQUEST, lab.context)).reason == "grant"
    assert lab.events() == [intent]


def _resolution_args(lab: Lab, digest: str) -> list[str]:
    return [
        "models",
        "resolve-unknown",
        "--seat",
        _REF,
        "--digest",
        digest,
        "--resolution",
        "not_applied",
        "--subject",
        _SUBJECT,
        "--grants",
        str(lab.context.grants),
        "--store",
        str(lab.context.ledger),
        "--journal-directory",
        str(lab.context.journal.directory),
    ]


def test_unknown_seat_halt_requires_an_explicit_operator_resolution(
    lab: Lab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A new digest stays blocked until a separately authorised operator records inspection."""
    monkeypatch.setenv("SYN_IDENTITY", _SUBJECT)
    interrupted = asyncio.run(_interrupted_apply(lab))
    unknown = asyncio.run(apply_to_seat(_REQUEST, lab.context))
    assert unknown.state == "unknown" and unknown.digest is not None
    adapter = Adapter()
    context = replace(lab.context, transport=adapter)
    alternate = replace(_REQUEST, risk="medium")
    assert asyncio.run(apply_to_seat(alternate, context)) == unknown
    assert adapter.reserved == adapter.sends == 0 and interrupted.sends == 1

    args = _resolution_args(lab, unknown.digest)
    assert main(args) == 2
    assert "invalid or unavailable owner inputs" in capsys.readouterr().err
    operator = {**lab.grant(), "permissions": ["operation-execute", "seat.model.resolve"]}
    _write(lab.context.grants, {"grants": [lab.grant(), operator]})
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out) == {"resolved": True}
    assert main(args) == 2
    original = asyncio.run(apply_to_seat(_REQUEST, context))
    assert original == unknown and adapter.sends == 0
    assert asyncio.run(apply_to_seat(alternate, context)).state == "applied"
    events = lab.events()
    assert adapter.sends == 1
    assert [event.kind for event in events] == [
        EventKind.SEAT_MODEL_APPLY_INTENT,
        EventKind.SEAT_MODEL_APPLY_UNKNOWN,
        EventKind.SEAT_MODEL_APPLY_RESOLVED,
        EventKind.SEAT_MODEL_APPLY_INTENT,
        EventKind.SEAT_MODEL_APPLIED,
    ]
    assert events[2].payload["resolution"] == "not_applied"
    assert events[2].payload["recommendation_digest"] == unknown.digest
    assert all(_SUBJECT not in json.dumps(event.payload) for event in events)


@pytest.mark.parametrize("offset", [-11, 1])
async def test_fresh_bucket_cannot_mask_an_out_of_window_matching_bucket(
    lab: Lab, offset: int
) -> None:
    """Check every admitted allowance observation independently of the latest one."""
    present = lab.now
    store = lab.home / "paired" / "entitlements.sqlite3"
    lab.context = replace(lab.context, ledger=store)
    lab.args.store = store
    lab.bindings.clear()
    lab.binding(_CLOCK)
    if offset < 0:
        lab.observation(present + timedelta(minutes=offset))
    lab.observation(present, bucket="five_hours")
    if offset > 0:
        lab.now += timedelta(minutes=offset)
        lab.observation(lab.now)
    decision_at = lab.now
    decision, _ = lab.context.read_decision(decision_at)
    assert decision.chosen is not None
    expected = present + timedelta(minutes=min(offset, 0))
    assert decision.ledger_as_of == expected
    lab.now = present
    adapter = Adapter()
    context = replace(
        lab.context,
        transport=adapter,
        read_decision=lambda _at: lab.context.read_decision(decision_at),
    )
    outcome = await apply_to_seat(_REQUEST, context)
    assert outcome.reason == "stale"
    assert adapter.reserved == adapter.sends == 0


async def test_only_a_piped_process_can_send_model_apply() -> None:
    """A real child with DEVNULL input exposes no writable stdin."""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "pass", stdin=asyncio.subprocess.DEVNULL
    )
    try:
        with pytest.raises(ValueError, match="seat adapter input is unavailable"):
            await submit_model(process, SeatModel("openai", "routine", Effort.MEDIUM), "owner-test")
    finally:
        await process.wait()


async def test_another_process_holding_the_seat_lock_blocks_apply(lab: Lab) -> None:
    """Observe actual process exclusion through the owner-local lock file."""
    script = (
        "import sys\nfrom pathlib import Path\n"
        "from synapse_channel.operations.seat_model_journal import SeatModelJournal\n"
        "with SeatModelJournal(Path(sys.argv[1])).seat_lock(sys.argv[2]) as held:\n"
        "    print(held, flush=True)\n    sys.stdin.read()\n"
    )
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        script,
        str(lab.context.journal.directory),
        _REF,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    assert child.stdin is not None and child.stdout is not None
    try:
        async with asyncio.timeout(HANG_GUARD_SECONDS):
            assert (await child.stdout.readline()).strip() == b"True"
        adapter = Adapter()
        outcome = await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
        assert outcome.reason == "seat_busy" and adapter.reserved == adapter.sends == 0
    finally:
        child.stdin.close()
        await child.wait()


@pytest.mark.parametrize("withdrawn", [True, False])
async def test_grant_changes_between_admission_and_seat_lock(lab: Lab, withdrawn: bool) -> None:
    """Recheck the exact grant under the lock before opening the event database."""
    reads = 0

    def clock() -> datetime:
        nonlocal reads
        reads += 1
        if reads == 2:
            grants = [] if withdrawn else [lab.grant(expires=lab.now.timestamp() + 90)]
            _write(lab.context.grants, {"grants": grants})
        return lab.now

    adapter = Adapter()
    result = await apply_to_seat(_REQUEST, replace(lab.context, clock=clock, transport=adapter))
    assert result.reason == "grant" and adapter.reserved == adapter.sends == 0
    assert not (lab.context.journal.directory / "events.sqlite3").exists()


def test_resolution_cannot_overtake_the_seat_lock(
    lab: Lab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Record an owner decision only while the same seat is exclusively held."""
    monkeypatch.setenv("SYN_IDENTITY", _SUBJECT)
    asyncio.run(_interrupted_apply(lab))
    unknown = asyncio.run(apply_to_seat(_REQUEST, lab.context))
    assert unknown.digest is not None
    operator = {**lab.grant(), "permissions": ["operation-execute", "seat.model.resolve"]}
    _write(lab.context.grants, {"grants": [lab.grant(), operator]})
    original = lab.events()
    with lab.context.journal.seat_lock(_REF) as acquired:
        assert acquired
        assert main(_resolution_args(lab, unknown.digest)) == 2
    assert json.loads(capsys.readouterr().out) == {"resolved": False}
    for args in (
        _resolution_args(lab, "invalid"),
        [*_resolution_args(lab, unknown.digest), "--seat", "bad/ref"],
    ):
        assert main(args) == 2
        assert "invalid or unavailable owner inputs" in capsys.readouterr().err
    assert lab.events() == original


async def test_unknown_records_for_other_seats_do_not_halt_this_seat(lab: Lab) -> None:
    """Bind the halt to the opaque reference, not to the journal as a whole."""
    journal = lab.context.journal
    journal.refuse(_REF, ApplyResult("refused", reason="grant"), now=lab.now)
    historical = {"seat_ref": "slot-other", "recommendation_digest": "sha256:" + "0" * 64}
    with closing(EventStore(journal.directory / "events.sqlite3")) as store:
        store.append(EventKind.SEAT_MODEL_APPLY_UNKNOWN, historical, durable=True)
    adapter = Adapter()
    assert (
        await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    ).state == "applied"
    assert adapter.sends == 1


@pytest.mark.parametrize(
    "kind", [EventKind.SEAT_MODEL_APPLY_UNKNOWN, EventKind.SEAT_MODEL_APPLY_RESOLVED]
)
async def test_corrupt_unknown_record_never_releases_the_seat(lab: Lab, kind: str) -> None:
    """Refuse a bad digest in persisted recovery state."""
    journal = lab.context.journal
    journal.refuse(_REF, ApplyResult("refused", reason="grant"), now=lab.now)
    with closing(EventStore(journal.directory / "events.sqlite3")) as store:
        store.append(
            kind,
            {"seat_ref": _REF, "recommendation_digest": "invalid"},
            durable=True,
        )
    adapter = Adapter()
    with pytest.raises(ValueError, match="invalid model apply history"):
        await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    assert adapter.sends == 0


async def test_apply_refuses_a_choice_without_its_allowance_projection(lab: Lab) -> None:
    """An advisory choice needs its selected account in the supplied owner snapshot."""

    def absent_account(at: datetime) -> tuple[Recommendation, Mapping[str, RoutingAccount]]:
        advisory, _ = lab.context.read_decision(at)
        assert advisory.chosen is not None
        return advisory, {}

    adapter = Adapter()
    context = replace(lab.context, transport=adapter, read_decision=absent_account)
    assert (await apply_to_seat(_REQUEST, context)).reason == "stale"
    assert adapter.reserved == adapter.sends == 0


_SIGN_IN_KEY = bytes(range(32))
_SIGNED_IN = account_fingerprint(_SIGN_IN_KEY, "openai", ("type:chatgpt", "email:lab@x.invalid"))
_ELSEWHERE = account_fingerprint(_SIGN_IN_KEY, "openai", ("type:chatgpt", "email:alt@x.invalid"))
_BOUND = BoundSeat(_REF, _HOST, _IDENTITY, "openai", _ACCOUNT)


def _refusal(lab: Lab) -> str | None:
    """Return the sign-in refusal for the bound seat, or None when it may proceed."""
    try:
        require_signed_in_seat(lab.context.ledger, _BOUND, now=lab.now)
    except SeatModelRefusalError as refusal:
        return refusal.reason
    return None


def test_a_binding_without_fingerprints_keeps_the_previous_behaviour(lab: Lab) -> None:
    """Accounts that list no sign-in fingerprints are not checked for seat sign-ins."""
    assert _refusal(lab) is None


def test_a_freshly_verified_seat_may_proceed(lab: Lab) -> None:
    """A verified reading from the bound seat within ten minutes admits the seat."""
    lab.binding(_CLOCK, fingerprints=[_SIGNED_IN])
    lab.observation(lab.now - timedelta(minutes=2), fingerprint=_SIGNED_IN)
    assert _refusal(lab) is None
    sign_ins = allowance_report(lab.context.ledger, as_of=lab.now)["accounts"][_ACCOUNT]["sign_ins"]
    assert sign_ins == [
        {"host": _HOST, "seat": _IDENTITY, "seen_at": (lab.now - timedelta(minutes=2)).isoformat()}
    ]


@pytest.mark.parametrize("minutes", [None, 11])
def test_an_unverified_or_old_sign_in_is_stale(lab: Lab, minutes: int | None) -> None:
    """Without a verified reading from the last ten minutes the seat is stale."""
    lab.binding(_CLOCK, fingerprints=[_SIGNED_IN])
    if minutes is not None:
        lab.observation(lab.now - timedelta(minutes=minutes), fingerprint=_SIGNED_IN)
    assert _refusal(lab) == "stale"


def test_a_seat_signed_in_to_another_account_since_is_refused(lab: Lab) -> None:
    """A newer verified sign-in of the same seat on another account wins over an older one."""
    lab.binding(_CLOCK, fingerprints=[_SIGNED_IN])
    lab.binding(None, account="opaque-elsewhere", fingerprints=[_ELSEWHERE])
    lab.observation(lab.now - timedelta(minutes=3), fingerprint=_SIGNED_IN)
    lab.observation(
        lab.now - timedelta(minutes=1), fingerprint=_ELSEWHERE, account="opaque-elsewhere"
    )
    assert _refusal(lab) == "account_mismatch"


def test_a_missing_account_or_ledger_is_an_account_mismatch(lab: Lab, tmp_path: Path) -> None:
    """A binding whose account is not in the report, or no ledger at all, cannot proceed."""
    other = replace(_BOUND, account_id="opaque-unknown")
    with pytest.raises(SeatModelRefusalError) as missing:
        require_signed_in_seat(lab.context.ledger, other, now=lab.now)
    assert missing.value.reason == "account_mismatch"
    with pytest.raises(SeatModelRefusalError) as absent:
        require_signed_in_seat(tmp_path / "absent.sqlite3", _BOUND, now=lab.now)
    assert absent.value.reason == "account_mismatch"


async def test_apply_refuses_a_seat_without_a_verified_sign_in(lab: Lab) -> None:
    """The apply precheck enforces the sign-in before any reservation or dispatch."""
    lab.binding(_CLOCK, fingerprints=[_SIGNED_IN])
    adapter = Adapter()
    outcome = await apply_to_seat(_REQUEST, replace(lab.context, transport=adapter))
    assert outcome.reason == "stale"
    assert adapter.reserved == adapter.sends == 0
