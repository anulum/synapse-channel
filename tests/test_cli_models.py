# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — model catalogue CLI across the local file boundary
"""Exercise the catalogue through the registered command and a private config root."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.cli import main
from synapse_channel.participants.model_catalogue import MODEL_CATALOGUE_SCHEMA
from synapse_channel.participants.model_catalogue_store import load_configured_catalogue


def _quote(verified_at: str) -> dict[str, object]:
    """Return one documented standard-price quote for the command fixture."""
    return {
        "provider": "openai",
        "model": "gpt-5.2",
        "currency": "USD",
        "input_per_1k": 0.00175,
        "output_per_1k": 0.014,
        "source_url": "https://developers.openai.com/api/docs/pricing",
        "verified_at": verified_at,
    }


def _write_catalogue(path: Path, *rows: dict[str, object]) -> None:
    """Write one wire-format snapshot for the real command loader."""
    path.write_text(json.dumps({"schema": MODEL_CATALOGUE_SCHEMA, "rows": rows}), encoding="utf-8")


def test_catalogue_command_import_show_verify_and_model_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Install an atomic snapshot and retain the original sourced price and date."""
    config = tmp_path / "config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    assert load_configured_catalogue() is None
    today = datetime.now(UTC).date().isoformat()
    source = tmp_path / "quotes.json"
    models = tmp_path / "listed.json"
    _write_catalogue(source, _quote(today))
    models.write_text(
        json.dumps(
            {
                "id": 6,
                "result": {
                    "data": [
                        {
                            "id": "gpt-5.2",
                            "model": "gpt-5.2",
                            "inputModalities": ["text", "image"],
                            "supportedReasoningEfforts": [{"reasoningEffort": "high"}],
                            "isDefault": True,
                        },
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    assert main(["models", "catalog", "verify", str(source)]) == 0
    assert "Verified 1 model quote" in capsys.readouterr().out
    assert (
        main(["models", "catalog", "import", str(source), "--model-list", "codex", str(models)])
        == 0
    )
    assert "Imported 1 model quote" in capsys.readouterr().out
    assert main(["models", "catalog", "show"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rows"][0] == {**_quote(today), "tags": ["reasoning", "text", "vision"]}
    installed = load_configured_catalogue()
    assert installed is not None and installed.to_payload() == payload
    assert sorted(p.name for p in (config / "synapse").iterdir()) == ["model-catalog.json"]


def test_catalogue_refuses_replacing_fresh_snapshot_with_expired_quote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject an expired import or verification before changing an installed file."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    now = datetime.now(UTC).date()
    fresh = tmp_path / "fresh.json"
    expired = tmp_path / "expired.json"
    dest = tmp_path / "custom.json"
    _write_catalogue(fresh, _quote(now.isoformat()))
    _write_catalogue(expired, _quote((now - timedelta(days=30)).isoformat()))
    assert main(["models", "catalog", "import", str(fresh), "--to", str(dest)]) == 0
    before = dest.read_bytes()
    assert main(["models", "catalog", "verify", str(expired)]) == 2
    assert "stale or future-dated" in capsys.readouterr().err
    assert main(["models", "catalog", "import", str(expired), "--to", str(dest)]) == 2
    assert dest.read_bytes() == before


def test_catalogue_malformed_or_missing_inputs_return_usage_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject bad files through the CLI and leave an unconfigured location alone."""
    config = tmp_path / "missing"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    assert main(["models", "catalog", "show"]) == 2
    assert "synapse models catalog:" in capsys.readouterr().err
    malformed = tmp_path / "duplicate.json"
    malformed.write_text('{"rows": [], "rows": [], "schema": "synapse.model-catalog.v1"}')
    assert main(["models", "catalog", "import", str(malformed)]) == 2
    assert "duplicate key" in capsys.readouterr().err
    malformed.write_bytes(b"x" * (1_048_576 + 1))
    assert main(["models", "catalog", "verify", str(malformed)]) == 2
    assert "exceeds 1 MiB" in capsys.readouterr().err
    malformed.write_text("{")
    assert main(["models", "catalog", "verify", str(malformed)]) == 2
    assert "invalid model catalogue JSON" in capsys.readouterr().err
    assert not config.exists()


async def test_installed_catalogue_reaches_the_live_participant_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Route through the installed file and a loopback participant HTTP endpoint."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from synapse_channel.participants.api_ollama import OllamaApiParticipant
    from synapse_channel.participants.channel_select import ProviderCapabilities
    from synapse_channel.participants.orchestration import OrchestrationSeat, orchestrate_session
    from synapse_channel.participants.provider_route import ModelCandidate, TaskProfile
    from synapse_channel.participants.session_advisor import AdvisorThresholds

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    source = tmp_path / "quotes.json"
    row = {**_quote(datetime.now(UTC).date().isoformat()), "tags": ["text"]}
    _write_catalogue(source, row)
    assert main(["models", "catalog", "import", str(source)]) == 0
    requests: list[object] = []

    class Handler(BaseHTTPRequestHandler):
        """Emit one documented local participant response over real HTTP."""

        def do_POST(self) -> None:
            """Decode the dispatched turn and return a completion."""
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            response = b'{"model":"gpt-5.2","response":"received","done":true,"eval_count":1}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            participant = OllamaApiParticipant(
                "catalogue-seat",
                model="gpt-5.2",
                endpoint=f"http://127.0.0.1:{server.server_port}/api/generate",
                timeout=HANG_GUARD_SECONDS,
            )
            candidate = ModelCandidate(
                "catalogue-seat",
                "gpt-5.2",
                ProviderCapabilities(api_reachable=True),
                provider="openai",
            )
            roster = [OrchestrationSeat(participant, candidate)]
            task = TaskProfile(required_tags=frozenset({"text"}), metered_ref="owner-grant")
            result = await orchestrate_session(
                "catalogue integration",
                roster,
                rounds=1,
                topic_id="test",
                task=task,
                thresholds=AdvisorThresholds(),
            )
        finally:
            server.shutdown()
            thread.join(timeout=HANG_GUARD_SECONDS)
    assert len(requests) == 1
    assert len(result.rounds) == 1
    assert result.rounds[0].choice.candidate.price_source == row["source_url"]
    assert result.rounds[0].result["answer"] == "received"


def test_catalogue_import_refuses_an_oversized_formatted_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Prevent an import from installing a file the bounded reader cannot load."""
    source = tmp_path / "compact.json"
    dest = tmp_path / "installed.json"
    quote = _quote(datetime.now(UTC).date().isoformat())
    quote["model"] = ""
    initial = {"schema": MODEL_CATALOGUE_SCHEMA, "rows": [quote]}
    compact_size = len(json.dumps(initial, separators=(",", ":")).encode())
    quote["model"] = "x" * (1_048_576 - compact_size)
    source.write_text(json.dumps(initial, separators=(",", ":")), encoding="utf-8")
    assert source.stat().st_size == 1_048_576
    assert main(["models", "catalog", "import", str(source), "--to", str(dest)]) == 2
    assert "formatted model catalogue exceeds 1 MiB" in capsys.readouterr().err
    assert not dest.exists()
