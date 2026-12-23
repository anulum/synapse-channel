# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — entitlement bounds reach dispatch
"""Route with exact durable account evidence before calling a participant."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.allowance_ledger import import_allowance, routing_allowances
from synapse_channel.core.entitlement_store import append_event, default_entitlement_store
from synapse_channel.participants.allowance import AllowanceIdentity, AllowanceWindow, snapshot
from synapse_channel.participants.api_ollama import OllamaApiParticipant
from synapse_channel.participants.channel_select import ProviderCapabilities
from synapse_channel.participants.orchestration import OrchestrationSeat, orchestrate_session
from synapse_channel.participants.provider_route import (
    ModelCandidate,
    TaskProfile,
    route_candidates,
)
from synapse_channel.participants.provider_route_policy import RoutingPolicy
from synapse_channel.participants.session_advisor import AdvisorThresholds

_ACCOUNT = "private-active"
_MODEL = "model-one"


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give this route a real private state root and owner-approved quota binding."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    path = default_entitlement_store()
    assert append_event(
        path,
        {
            "event_id": "account-1",
            "kind": "account",
            "recorded_at": datetime.now(UTC).isoformat(),
            "source": "operator",
            "confidence": "operator",
            "account_id": _ACCOUNT,
            "label": "Private subscription",
            "status": "active",
            "allowance": {
                "vendor": "openai",
                "label": "plan",
                "bucket_models": {"codex:primary": [_MODEL]},
            },
        },
    )
    return path


def _record(path: Path, used: float, *, at: datetime) -> None:
    """Import the same normalized snapshot a collector produces."""
    identity = AllowanceIdentity("plan", "P/observer", "ws", at - timedelta(seconds=1))
    reading = snapshot("codex", identity, "1.2.3", (AllowanceWindow("codex:primary", used),))
    assert import_allowance(path, _ACCOUNT, json.dumps(reading).encode(), now=at)["inserted"]


def _candidate(name: str = "bound") -> ModelCandidate:
    """Build a candidate opted in to exact local account evidence."""
    return ModelCandidate(
        name,
        _MODEL,
        ProviderCapabilities(api_reachable=True),
        provider="openai",
        allowance_account_id=_ACCOUNT,
        rate_limit_utilisation=0.1,
    )


def test_ledger_can_lower_rank_without_granting_other_policy_eligibility(store: Path) -> None:
    """Apply an extra cap after the original policy and model checks."""
    now = datetime.now(UTC)
    _record(store, 90.0, at=now)
    caps = routing_allowances(store, frozenset({_ACCOUNT}), as_of=now)
    candidate = _candidate()
    competitor = replace(
        candidate, name="other-model", model="different", rate_limit_utilisation=0.4
    )
    decision = route_candidates(TaskProfile(), [candidate, competitor], allowance_limits=caps)
    assert decision.choice is not None and decision.choice.candidate.name == "other-model"
    choice = route_candidates(TaskProfile(), [candidate], allowance_limits=caps).choice
    assert choice is not None and "effective_utilisation=0.9" in choice.reason
    stricter = replace(candidate, rate_limit_utilisation=0.95)
    choice = route_candidates(TaskProfile(), [stricter], allowance_limits=caps).choice
    assert choice is not None and "effective_utilisation=0.95" in choice.reason
    unknown = replace(candidate, rate_limit_utilisation=None)
    strict = TaskProfile(policy=RoutingPolicy(unknown_quota="refuse"))
    assert route_candidates(strict, [unknown], allowance_limits=caps).rejected[0].code == (
        "unknown_quota"
    )
    mismatched = replace(candidate, provider="anthropic")
    assert route_candidates(TaskProfile(), [mismatched], allowance_limits=caps).rejected[
        0
    ].code == ("allowance_account_unavailable")


async def test_exhausted_exact_model_never_reaches_loopback_participant(store: Path) -> None:
    """Dispatch the unaffected model over HTTP while holding the bound model."""
    now = datetime.now(UTC)
    _record(store, 100.0, at=now)
    calls: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        """Accept a real local model request and record the selected model."""

        def do_POST(self) -> None:
            """Return a normal completion to the participant client."""
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(request["model"])
            payload = b'{"model":"different","response":"ok","done":true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            endpoint = f"http://127.0.0.1:{server.server_port}/api/generate"
            bound = _candidate()
            alternate = replace(
                bound, name="alternate", model="different", rate_limit_utilisation=0.6
            )
            roster = [
                OrchestrationSeat(
                    OllamaApiParticipant(
                        row.name, model=row.model, endpoint=endpoint, timeout=HANG_GUARD_SECONDS
                    ),
                    row,
                )
                for row in (bound, alternate)
            ]
            output = await orchestrate_session(
                "test dispatch",
                roster,
                rounds=1,
                topic_id="local-allowance",
                task=TaskProfile(),
                thresholds=AdvisorThresholds(),
            )
        finally:
            server.shutdown()
            thread.join(timeout=HANG_GUARD_SECONDS)
    assert calls == ["different"]
    assert output.route_decisions[0].rejected[0].code == "allowance_exhausted"
    assert output.rounds[0].result["answer"] == "ok"


async def test_bad_local_evidence_does_not_unbind_candidate(store: Path) -> None:
    """Keep an opted-in candidate from using its route when the ledger is unreadable."""
    store.write_bytes(b"corrupt ledger")
    candidate = _candidate()
    participant = OllamaApiParticipant(
        candidate.name,
        model=candidate.model,
        endpoint="http://127.0.0.1:1/api/generate",
        timeout=HANG_GUARD_SECONDS,
    )
    output = await orchestrate_session(
        "ledger unreadable",
        [OrchestrationSeat(participant, candidate)],
        rounds=1,
        topic_id="local-allowance",
        task=TaskProfile(),
        thresholds=AdvisorThresholds(),
    )
    assert not output.rounds
    assert output.route_decisions[0].rejected[0].code == "allowance_account_unavailable"
