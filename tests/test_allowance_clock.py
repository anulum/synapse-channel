# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — granted allowance clock operation journeys
"""Exercise the allowance clock through the real CLI, catalogue, ledger and journal."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.cli import main
from synapse_channel.cli_ops import load_catalogue
from synapse_channel.core.allowance_account import parse_clock_seat
from synapse_channel.core.allowance_clock import (
    ALLOWANCE_CLOCK_OPERATION,
    AllowanceClockRefused,
    AllowanceClockRequest,
    allowance_clock_request,
)
from synapse_channel.core.allowance_ledger import import_allowance
from synapse_channel.core.entitlement_store import append_event
from synapse_channel.operations.allowance_clock import (
    ClockExecution,
    clock_run_journal,
    start_allowance_clock,
)
from synapse_channel.operations.allowance_clock_transport import ApplyClockRequest
from synapse_channel.operations.catalogue import Catalogue, LegacyInventory
from synapse_channel.operations.row import ArgumentBinding, NativeBinding, OperationRow
from synapse_channel.operations.runner import (
    OperationRunRefused,
    OperationTarget,
    RunPlan,
    RunProfile,
    execute,
    fingerprint_executable,
    plan_allowance_clock,
)
from synapse_channel.operations.runner_journal import write_record
from synapse_channel.participants.allowance import AllowanceIdentity, AllowanceWindow, snapshot
from synapse_channel.participants.allowance_adapters import allowance_windows

_ACCOUNT = "lab-account"
_HOST = "lab-host"
_SEAT = "LAB/allowance-seat"
_BUCKET = "codex:primary"
_OTHER_ACCOUNT = "lab-other-account"
_SECONDARY = "codex:secondary"

_ADAPTER = r"""
import argparse
import json
import sys
import time
from pathlib import Path

state = json.loads(Path(sys.argv[1]).read_text())
p = argparse.ArgumentParser()
for name in ("account", "seat", "bucket", "operation_id"):
    p.add_argument("--" + name, required=True)
request = vars(p.parse_args(sys.argv[3:]))
keys = ("account", "seat", "bucket")
if state["busy"] or any(request[k] != state[k] for k in keys):
    print(json.dumps({"status": "refused"}), flush=True)
    sys.exit(0)
if state.get("pause"):
    time.sleep(state["pause"])
if state.get("barrier"):
    barrier = Path(state["barrier"])
    with barrier.open("a") as handle:
        handle.write("ready\n")
    while len(barrier.read_text().splitlines()) < 2:
        time.sleep(0.02)
if state.get("withdraw_grant"):
    Path(state["withdraw_grant"]).write_text(json.dumps({"grants": []}))
print(json.dumps({"status": "ready", **request}) + " " * state.get("ready_padding", 0), flush=True)
if json.loads(sys.stdin.readline()) != {"action": "apply"}:
    sys.exit(9)
with Path(sys.argv[2]).open("a") as effect:
    effect.write(json.dumps(request) + "\n")
if state.get("confirmation_gate"):
    while not Path(state["confirmation_gate"]).exists():
        time.sleep(0.02)
if not state["lose_confirmation"]:
    ident = "wrong-operation" if state.get("wrong_confirmation") else request["operation_id"]
    print(json.dumps({"status": "submitted", "operation_id": ident}), flush=True)
    if state.get("confirmation_exit"):
        sys.exit(4)
"""


@dataclass(frozen=True)
class Lab:
    """A private ledger, qualified synthetic adapter and operator grant."""

    store: Path
    catalogue: Path
    grant: Path
    state: Path
    effects: Path
    at: datetime

    def cli(self) -> list[str]:
        """Arguments of the production entry point for the lab's one operation."""
        return [
            "ops",
            "start-allowance",
            "--account",
            _ACCOUNT,
            "--store",
            str(self.store),
            "--catalogue",
            str(self.catalogue),
            "--grants",
            str(self.grant),
            "--component",
            "lab-adapter",
            "--component-version",
            "1.0",
            "--os",
            sys.platform,
            "--profile",
            "personal",
            "--timeout",
            "5",
        ]

    def record_windows(
        self,
        minute: int,
        windows: tuple[AllowanceWindow, ...],
        *,
        account: str = _ACCOUNT,
        seat: str = _SEAT,
        host: str = _HOST,
    ) -> None:
        """Append captured windows to the real R-3a ledger."""
        when = self.at + timedelta(minutes=minute)
        identity = AllowanceIdentity(account, seat, host, when)
        doc = snapshot("codex", identity, "1.0", windows)
        import_allowance(self.store, account, json.dumps(doc).encode(), now=when)

    def observe(
        self,
        minute: int,
        *,
        started: bool | None,
        used: float = 0,
        seat: str = _SEAT,
        account: str = _ACCOUNT,
        host: str = _HOST,
    ) -> None:
        """Append a genuine R-3a reading through the public journal function."""
        when = self.at + timedelta(minutes=minute)
        window = AllowanceWindow(
            _BUCKET,
            used,
            10080,
            when + timedelta(days=7) if started else None,
            started,
        )
        self.record_windows(minute, (window,), account=account, seat=seat, host=host)

    def bind(
        self,
        *,
        enabled: bool,
        vendor: str = "openai",
        account: str = _ACCOUNT,
        bucket: str = _BUCKET,
        supersedes: str | None = None,
        status: str = "active",
    ) -> str:
        """Apply the owner's current account binding through the entitlement store."""
        settings: dict[str, object] = {"vendor": vendor, "label": account}
        if enabled:
            settings["clock_start"] = {"host": _HOST, "seat": _SEAT, "bucket": bucket}
        event_id = f"bind-{account}-{bucket.replace(':', '-')}"
        event: dict[str, object] = {
            "event_id": event_id,
            "kind": "account",
            "account_id": account,
            "label": "Lab allowance account",
            "status": status,
            "allowance": settings,
            "recorded_at": (self.at + timedelta(seconds=bool(supersedes))).isoformat(),
            "source": "operator",
            "confidence": "operator",
        }
        if supersedes is not None:
            event["supersedes"] = supersedes
        assert append_event(self.store, event)
        return event_id

    def set_transport(self, **changes: object) -> None:
        """Change the lab seat state without changing the executable fingerprint."""
        state = {
            "account": _ACCOUNT,
            "seat": _SEAT,
            "bucket": _BUCKET,
            "busy": False,
            "lose_confirmation": False,
        }
        self.state.write_text(json.dumps({**state, **changes}))

    def set_grant(
        self, seat: str = _SEAT, *, expires: object = None, component: str = "lab-adapter"
    ) -> None:
        """Write the operator's current grant for just one seat and component."""
        self.grant.write_text(
            json.dumps(
                {
                    "grants": [
                        {
                            "subject": seat,
                            "component": component,
                            "permissions": ["operation-execute"],
                            "expires_at": time.time() + 600 if expires is None else expires,
                        }
                    ]
                }
            )
        )
        self.grant.chmod(0o600)

    def sent(self) -> list[dict[str, str]]:
        """Return each synthetic application recorded by the adapter."""
        if not self.effects.is_file():
            return []
        return [json.loads(line) for line in self.effects.read_text().splitlines()]


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    """Build one exact catalogue row around a synthetic seat protocol subprocess."""
    instance = Lab(
        tmp_path / "entitlements" / "ledger.sqlite3",
        tmp_path / "catalogue.json",
        tmp_path / "grants.json",
        tmp_path / "seat.json",
        tmp_path / "effects.jsonl",
        datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=30),
    )
    adapter = tmp_path / "seat_adapter.py"
    fixed: tuple[str, ...]
    if os.name == "nt":
        adapter.write_text(_ADAPTER)
        executable = sys.executable
        fixed = (str(adapter), str(instance.state), str(instance.effects))
    else:
        adapter.write_text(f"#!{Path(sys.executable).resolve()}\n" + _ADAPTER)
        adapter.chmod(0o700)
        executable = str(adapter)
        fixed = (str(instance.state), str(instance.effects))
    row = OperationRow(
        host=_HOST,
        vendor="openai",
        component="lab-adapter",
        component_version="1.0",
        os=sys.platform,
        operation=ALLOWANCE_CLOCK_OPERATION,
        transport="cli",
        scope="session",
        effects=("execute",),
        binding=NativeBinding("start allowance", executable, fixed),
        arguments=tuple(
            ArgumentBinding(name, "string", "flag", f"--{name}")
            for name in ("account", "seat", "bucket", "operation_id")
        ),
        output_mode="json",
        fingerprint=fingerprint_executable(executable)[1],
    )
    row = replace(
        row,
        qualification="accepted",
        evidence="synthetic local seat",
        qualified_binding=row.binding_digest,
    )
    instance.catalogue.write_text(json.dumps(Catalogue((row,)).to_json()))
    instance.set_transport()
    instance.set_grant()
    return instance


def test_legacy_catalogue_cannot_start_an_allowance_window(
    lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Keep an inventory-only catalogue from conferring execute authority."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    lab.catalogue.write_text(json.dumps(LegacyInventory().to_json()), encoding="utf-8")

    assert main(lab.cli()) == 2

    output = capsys.readouterr()
    assert "the clock start needs a qualified operation catalogue" in output.err
    assert not output.out
    assert not clock_run_journal(lab.store).exists()
    assert lab.sent() == []


def test_start_clock_once_until_an_explicit_active_window(
    lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reuse a durable attempt through repeated and ambiguous-use reports."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    byte_digest = hashlib.sha256(lab.store.read_bytes()).digest()
    assert main(lab.cli()) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["state"] == "confirmed_done" and first["external_effect"] == "unknown"
    assert byte_digest == hashlib.sha256(lab.store.read_bytes()).digest()
    record = clock_run_journal(lab.store) / first["operation_id"] / "start.json"
    start = json.loads(record.read_bytes())
    assert start["account"] == _ACCOUNT and start["seat"] == _SEAT
    lab.observe(2, started=None)
    assert main(lab.cli()) == 2
    capsys.readouterr()
    lab.observe(3, started=False)
    assert main(lab.cli()) == 0
    assert json.loads(capsys.readouterr().out)["operation_id"] == first["operation_id"]
    assert len(lab.sent()) == 1
    lab.observe(4, started=True, used=10)
    assert main(lab.cli()) == 2
    capsys.readouterr()
    lab.observe(5, started=False)
    assert main(lab.cli()) == 0
    assert len(lab.sent()) == 2


@pytest.mark.parametrize(
    "scenario", ["disabled", "unknown", "wrong-seat", "unrestored", "equal-time"]
)
def test_owner_evidence_must_be_explicit_and_bound(lab: Lab, scenario: str) -> None:
    """Refuse legacy settings, missing evidence, wrong seat or a conflicting observation."""
    lab.bind(enabled=scenario != "disabled")
    lab.observe(
        1,
        started=None if scenario == "unknown" else False,
        seat="LAB/other" if scenario == "wrong-seat" else _SEAT,
        used=75 if scenario == "unrestored" else 0,
    )
    if scenario == "equal-time":
        lab.observe(1, started=False, seat="LAB/other")
    assert main(lab.cli()) == 2
    assert lab.sent() == []
    assert not clock_run_journal(lab.store).exists()


@pytest.mark.parametrize("scenario", ["busy", "mismatched", "oversized", "ungranted", "expired"])
def test_seat_or_grant_refusal_can_be_followed_by_a_valid_window_start(
    lab: Lab,
    scenario: str,
) -> None:
    """Before the attempt, a refusal leaves the same episode available for a proper grant."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    if scenario == "busy":
        lab.set_transport(busy=True)
    elif scenario == "mismatched":
        lab.set_transport(account="other-login")
    elif scenario == "oversized":
        lab.set_transport(ready_padding=4096)
    elif scenario == "ungranted":
        lab.set_grant("LAB/other")
    else:
        lab.set_grant(expires=time.time() - 1)
    assert main(lab.cli()) == 2
    assert not lab.sent()
    assert not list(clock_run_journal(lab.store).glob("*/start.json"))
    lab.set_transport()
    lab.set_grant()
    assert main(lab.cli()) == 0
    assert len(lab.sent()) == 1


@pytest.mark.parametrize(
    "failure", ["lose_confirmation", "wrong_confirmation", "confirmation_exit"]
)
def test_unconfirmed_submission_is_visible_and_not_replayed(
    lab: Lab, capsys: pytest.CaptureFixture[str], failure: str
) -> None:
    """Keep an attempted submission when the adapter cannot confirm its exact result."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    lab.set_transport(**{failure: True})
    assert main(lab.cli()) == 3
    assert json.loads(capsys.readouterr().out)["state"] == "unknown"
    lab.set_transport()
    lab.observe(2, started=False)
    assert main(lab.cli()) == 3
    assert len(lab.sent()) == 1


def test_unwritable_outcome_preserves_the_start_without_resubmitting(
    lab: Lab, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Report an unknown outcome if storage fails after the adapter submits."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    gate = tmp_path / "confirm"
    lab.set_transport(confirmation_gate=str(gate))
    request = allowance_clock_request(lab.store, _ACCOUNT, now=datetime.now(UTC))
    journal = clock_run_journal(lab.store) / request.operation_id

    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(main, lab.cli() + ["--timeout", "15"])
        try:
            deadline = time.monotonic() + HANG_GUARD_SECONDS
            while not lab.effects.exists() and not running.done():
                assert time.monotonic() < deadline
                time.sleep(0.02)
            assert lab.effects.exists() and (journal / "start.json").is_file()
            outcome = journal / "outcome.json"
            outcome.mkdir()
        finally:
            gate.touch()
        assert running.result(timeout=HANG_GUARD_SECONDS) == 3

    result = json.loads(capsys.readouterr().out)
    assert result["state"] == "unknown"
    assert result["observation"] == "outcome_not_recorded"
    assert outcome.is_dir() and not list(outcome.iterdir())
    outcome.rmdir()
    assert main(lab.cli()) == 3
    assert json.loads(capsys.readouterr().out)["observation"] == "start_without_outcome"
    assert len(lab.sent()) == 1


def test_only_first_use_accounts_can_opt_in(lab: Lab) -> None:
    """Make the account's actual renewal rule mandatory at the entitlement boundary."""
    with pytest.raises(ValueError, match="first-request renewal"):
        lab.bind(enabled=True, vendor="google")
    with pytest.raises(AllowanceClockRefused, match="unavailable"):
        allowance_clock_request(lab.store, _ACCOUNT, now=datetime.now(UTC))


def test_concurrent_invocations_apply_at_most_one_minimal_request(lab: Lab, tmp_path: Path) -> None:
    """Exercise the durable start boundary under overlapping real CLI invocations."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    lab.set_transport(barrier=str(tmp_path / "barrier"))
    with ThreadPoolExecutor(2) as pool:
        results = [pool.submit(main, lab.cli()) for _ in range(2)]
        assert sorted(result.result() for result in results) == [0, 2]
    assert main(lab.cli()) == 0
    assert len(lab.sent()) == 1


def test_generic_operation_path_cannot_start_an_allowance_clock(
    lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Require the seat reservation and ledger rather than a generic run id."""
    code = main(
        [
            "ops",
            "run",
            ALLOWANCE_CLOCK_OPERATION,
            "--host",
            _HOST,
            "--vendor",
            "openai",
            "--component",
            "lab-adapter",
            "--component-version",
            "1.0",
            "--os",
            sys.platform,
            "--operation-id",
            "unbound-lab",
            "--subject",
            _SEAT,
            "--grants",
            str(lab.grant),
            "--profile",
            "personal",
            "--catalogue",
            str(lab.catalogue),
        ]
    )
    assert code == 2
    assert "use ops start-allowance" in capsys.readouterr().err
    assert not lab.sent()


def test_grant_is_rechecked_after_the_seat_reserves_its_turn(lab: Lab) -> None:
    """A grant removed at readiness cannot authorise the vendor call."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    lab.set_transport(withdraw_grant=str(lab.grant))
    assert main(lab.cli()) == 2
    assert not lab.sent()
    assert not list(clock_run_journal(lab.store).glob("*/start.json"))
    lab.set_transport()
    lab.set_grant()
    assert main(lab.cli()) == 0
    assert len(lab.sent()) == 1


@pytest.mark.parametrize("bad_binding", [{}, {"host": _HOST, "seat": "_unsafe", "bucket": _BUCKET}])
def test_clock_opt_in_requires_an_exact_seat(bad_binding: dict[str, str]) -> None:
    """Refuse a malformed or non-routable account opt-in."""
    with pytest.raises(ValueError, match="clock_start"):
        parse_clock_seat(bad_binding)


def test_timeout_before_ready_can_be_followed_by_a_valid_start(lab: Lab) -> None:
    """Abort an unresponsive reservation without consuming the stable operation ID."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    assert main([*lab.cli(), "--timeout", "0"]) == 2
    lab.set_transport(pause=10)
    assert main([*lab.cli(), "--timeout", "0.25"]) == 2
    assert not lab.sent()
    assert not list(clock_run_journal(lab.store).glob("*/start.json"))
    lab.set_transport()
    assert main(lab.cli()) == 0


def test_future_and_out_of_order_readings_do_not_override_the_dormant_episode(lab: Lab) -> None:
    """Keep the observed epoch stable when delayed or future evidence arrives."""
    lab.bind(enabled=True)
    lab.observe(2, started=False)
    now = datetime.now(UTC)
    initial = allowance_clock_request(lab.store, _ACCOUNT, now=now)
    lab.observe(1, started=True)
    lab.observe(60, started=True)
    assert allowance_clock_request(lab.store, _ACCOUNT, now=now) == initial
    directory = clock_run_journal(lab.store) / initial.operation_id
    directory.mkdir(parents=True, mode=0o700)
    directory.parent.chmod(0o700)
    assert main(lab.cli()) == 0
    assert len(lab.sent()) == 1


def _prepared_clock(lab: Lab) -> tuple[Catalogue, OperationTarget, AllowanceClockRequest, RunPlan]:
    catalogue = load_catalogue(lab.catalogue)
    assert isinstance(catalogue, Catalogue)
    target = OperationTarget(
        ALLOWANCE_CLOCK_OPERATION, _HOST, "openai", "lab-adapter", "1.0", sys.platform, "cli"
    )
    request = allowance_clock_request(lab.store, _ACCOUNT, now=datetime.now(UTC))
    run = plan_allowance_clock(
        catalogue, target, request, profile=RunProfile("personal"), clock=time.time
    )
    return catalogue, target, request, run


async def test_allowance_evidence_is_rechecked_after_reservation(lab: Lab) -> None:
    """A later observation cannot be spliced into an already reserved invocation."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    _, _, request, run = _prepared_clock(lab)

    @asynccontextmanager
    async def reserve(
        _run: RunPlan, _request: AllowanceClockRequest
    ) -> AsyncIterator[ApplyClockRequest]:
        lab.observe(2, started=False)

        async def apply() -> None:
            pytest.fail("changed evidence must never be applied")

        yield apply

    with pytest.raises(AllowanceClockRefused, match="changed before"):
        await start_allowance_clock(
            run, request, ClockExecution(lab.store, lab.grant), transport=reserve
        )
    assert not list(clock_run_journal(lab.store).glob("*/start.json"))


async def test_unbound_or_altered_operation_plans_are_refused(lab: Lab) -> None:
    """Exclude stale targets, wider catalogue effects and direct executor bypasses."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    catalogue, target, request, run = _prepared_clock(lab)
    with pytest.raises(OperationRunRefused, match="bound host"):
        plan_allowance_clock(
            catalogue,
            replace(target, host="other"),
            request,
            profile=RunProfile("personal"),
            clock=time.time,
        )
    bad_row = replace(
        run.row,
        qualification="unverified",
        qualified_binding="",
        evidence="",
        effects=("change", "execute"),
    )
    bad_row = replace(
        bad_row,
        qualification="accepted",
        evidence="synthetic bad row",
        qualified_binding=bad_row.binding_digest,
    )
    with pytest.raises(OperationRunRefused, match="closed, non-interactive"):
        plan_allowance_clock(
            Catalogue((bad_row,)),
            target,
            request,
            profile=RunProfile("personal"),
            clock=time.time,
        )
    with pytest.raises(AllowanceClockRefused, match="adapter plan differs"):
        await start_allowance_clock(
            replace(run, argv=(*run.argv, "--extra")), request, ClockExecution(lab.store, lab.grant)
        )
    with pytest.raises(OperationRunRefused, match="requires its seat reservation"):
        execute(
            run,
            operation_id=request.operation_id,
            subject=_SEAT,
            grants_path=lab.grant,
            journal=clock_run_journal(lab.store),
            timeout=1,
        )
    assert not lab.sent()


@pytest.mark.parametrize(
    ("enabled", "status", "minute", "host", "refused"),
    [
        (True, "active", None, _HOST, True),
        (True, "suspended", None, _HOST, False),
        (False, "active", 2, _HOST, True),
        (False, "suspended", 1, _HOST, True),
        (False, "active", 0, _HOST, False),
        (False, "active", 2, "lab-other-host", False),
        (False, "active", 45, _HOST, False),
    ],
)
def test_clock_refuses_a_seat_shared_by_accounts(
    lab: Lab, enabled: bool, status: str, minute: int | None, host: str, refused: bool
) -> None:
    """Require one real ledger account for the same host and seat."""
    lab.bind(enabled=True)
    lab.bind(enabled=enabled, account=_OTHER_ACCOUNT, status=status)
    lab.observe(1, started=False)
    if minute is not None:
        lab.observe(minute, started=True, used=10, account=_OTHER_ACCOUNT, host=host)
    assert main(lab.cli()) == (2 if refused else 0)
    assert len(lab.sent()) == (0 if refused else 1)


def test_native_codex_running_window_rearms_a_later_dormant_episode(lab: Lab) -> None:
    """Use the shipped Codex reader's active fields without treating unknown as dormant."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    assert main(lab.cli()) == 0
    initial = lab.sent()[0]["operation_id"]
    expires = lab.at + timedelta(days=7)
    native = {
        "rateLimits": {
            "limitId": "codex",
            "primary": {
                "usedPercent": 35,
                "windowDurationMins": 10080,
                "resetsAt": int(expires.timestamp()),
            },
        }
    }
    windows = allowance_windows("codex", json.dumps(native).encode())
    assert len(windows) == 1 and windows[0].window_started is None
    lab.record_windows(2, windows)
    assert main(lab.cli()) == 2
    lab.observe(3, started=False)
    assert main(lab.cli()) == 0
    assert len(lab.sent()) == 2 and lab.sent()[1]["operation_id"] != initial


def test_bucket_ids_are_distinct_and_legacy_attempts_are_reconciled(
    lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Keep both per-bucket attempts distinct without replaying the first version's receipt."""
    old_binding = lab.bind(enabled=True)
    lab.record_windows(
        1,
        (
            AllowanceWindow(_BUCKET, 0, 10080, window_started=False),
            AllowanceWindow(_SECONDARY, 0, 10080, window_started=False),
        ),
    )
    first = allowance_clock_request(lab.store, _ACCOUNT, now=datetime.now(UTC))
    original_key = json.dumps((first.account, first.vendor, first.episode_id)).encode()
    legacy_id = "allowance-clock-" + hashlib.sha256(original_key).hexdigest()
    assert first.legacy_operation_id == legacy_id
    journal = clock_run_journal(lab.store)
    journal.mkdir(mode=0o700)
    legacy = journal / legacy_id
    write_record(
        legacy,
        "start.json",
        {
            "operation_id": legacy_id,
            "operation": ALLOWANCE_CLOCK_OPERATION,
            "account": _ACCOUNT,
            "bucket": _BUCKET,
            "episode_id": first.episode_id,
        },
    )
    assert main(lab.cli()) == 3
    assert json.loads(capsys.readouterr().out)["operation_id"] == legacy_id
    assert not lab.sent()

    lab.bind(enabled=True, bucket=_SECONDARY, supersedes=old_binding)
    second = allowance_clock_request(lab.store, _ACCOUNT, now=datetime.now(UTC))
    assert first.episode_id == second.episode_id
    assert first.operation_id != second.operation_id
    lab.set_transport(bucket=_SECONDARY)
    assert main(lab.cli()) == 0
    assert len(lab.sent()) == 1 and lab.sent()[0]["operation_id"] == second.operation_id


@pytest.mark.parametrize(
    ("component", "expiry"), [("*", None), ("lab-adapter", True), ("lab-adapter", float("inf"))]
)
def test_allowance_adapter_grant_must_name_the_component(
    lab: Lab, component: str, expiry: object
) -> None:
    """Require an exact adapter component and a valid expiry for the clock grant."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    lab.set_grant(component=component, expires=expiry)
    assert main(lab.cli()) == 2
    assert not lab.sent()
    lab.set_grant()
    assert main(lab.cli()) == 0
    assert len(lab.sent()) == 1


async def test_cross_account_observation_before_apply_cancels_the_reservation(lab: Lab) -> None:
    """Recheck seat ownership under the reservation before the start record."""
    lab.bind(enabled=True)
    lab.bind(enabled=False, account=_OTHER_ACCOUNT)
    lab.observe(1, started=False)
    _, _, request, run = _prepared_clock(lab)

    @asynccontextmanager
    async def reserve(
        _run: RunPlan, _request: AllowanceClockRequest
    ) -> AsyncIterator[ApplyClockRequest]:
        lab.observe(2, started=True, used=10, account=_OTHER_ACCOUNT)

        async def apply() -> None:
            pytest.fail("a seat with newer evidence on another account must not apply")

        yield apply

    with pytest.raises(AllowanceClockRefused, match="observation on another account"):
        await start_allowance_clock(
            run, request, ClockExecution(lab.store, lab.grant), transport=reserve
        )
    assert not list(clock_run_journal(lab.store).glob("*/start.json"))


def test_legacy_attempt_with_no_bucket_cannot_be_replayed(lab: Lab) -> None:
    """Keep ambiguous legacy journal records from admitting a second attempt."""
    lab.bind(enabled=True)
    lab.observe(1, started=False)
    request = allowance_clock_request(lab.store, _ACCOUNT, now=datetime.now(UTC))
    journal = clock_run_journal(lab.store)
    journal.mkdir(mode=0o700)
    write_record(
        journal / request.legacy_operation_id,
        "start.json",
        {
            "operation_id": request.legacy_operation_id,
            "operation": ALLOWANCE_CLOCK_OPERATION,
            "account": _ACCOUNT,
            "episode_id": request.episode_id,
        },
    )
    assert main(lab.cli()) == 2
    assert not lab.sent()
