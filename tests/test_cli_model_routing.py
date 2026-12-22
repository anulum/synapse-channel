# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — model recommendation CLI and journal tests
"""Test the reading, privacy and journalling boundaries of the models CLI."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import inspect
import json
import pkgutil
import subprocess
import sys
from dataclasses import dataclass, fields, is_dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest

import synapse_channel.operations
import synapse_channel.participants
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.cli import main
from synapse_channel.cli_models import add_parsers
from synapse_channel.core.allowance_ledger import import_allowance
from synapse_channel.core.entitlement_store import append_event
from synapse_channel.participants.allowance import (
    AllowanceIdentity,
    AllowanceWindow,
    Reader,
    snapshot,
)
from test_model_routing import class_payload

_SCHEME = "synapse.model-recommendation.v1"
_PROVES_PRIVATE = ("private-seat-value", "private-login-value", "private-credential-value")


def _write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")
    path.chmod(0o600)


@dataclass(frozen=True)
class Lab:
    """Owner-only policy and real R-3a ledger files for a synthetic recommendation."""

    classes: Path
    catalogue: Path
    bars: Path
    store: Path
    journal: Path

    def policy(
        self,
        *,
        row: dict[str, object] | None = None,
        runners: list[str] | None = None,
    ) -> None:
        """Write an explicitly referenced task class for the lab."""
        _write(
            self.classes,
            {
                "schema": "synapse.task-classes.v1",
                "classes": [class_payload() if row is None else row],
                "runners": runners or [],
                "seat_refs": ["review"],
                "accounts": {"opaque-a": "subscription", "opaque-b": "subscription"},
            },
        )

    def command(self, verb: str, *flags: str) -> list[str]:
        """Invoke the same options used by the public model operations."""
        return [
            "models",
            verb,
            "--class",
            "review",
            "--classes",
            str(self.classes),
            "--catalogue",
            str(self.catalogue),
            "--bars",
            str(self.bars),
            "--store",
            str(self.store),
            *flags,
        ]


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lab:
    """Write real local evidence without reading any vendor or production account."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    result = Lab(
        tmp_path / "classes.json",
        tmp_path / "catalogue.json",
        tmp_path / "bars.json",
        tmp_path / "ledger" / "entitlements.sqlite3",
        tmp_path / "state" / "synapse-channel" / "model-escalations",
    )
    result.policy()
    timestamp = datetime.now(UTC) - timedelta(minutes=2)
    rows = [
        {
            "provider": vendor,
            "model": model,
            "input_per_1k": price,
            "output_per_1k": price,
            "source_url": "https://example.org/sourced-quotes",
            "currency": "USD",
            "verified_at": timestamp.date().isoformat(),
        }
        for vendor, model, price in (("openai", "routine", 1), ("anthropic", "premium", 4))
    ]
    _write(result.catalogue, {"schema": "synapse.model-catalog.v1", "rows": rows})
    _write(
        result.bars,
        {
            "schema": "synapse.model-bars.v1",
            "rows": [
                {"provider": row["provider"], "model": row["model"], "bar": "strong"}
                for row in rows
            ],
        },
    )
    for ident, vendor in (("opaque-a", "openai"), ("opaque-b", "anthropic")):
        login = f"{_PROVES_PRIVATE[1]}-{vendor}"
        assert append_event(
            result.store,
            {
                "event_id": f"bind-{ident}",
                "kind": "account",
                "source": "operator",
                "confidence": "operator",
                "account_id": ident,
                "recorded_at": timestamp.isoformat(),
                "status": "active",
                "label": _PROVES_PRIVATE[1],
                "credential_ref": f"ref:{_PROVES_PRIVATE[2]}",
                "allowance": {"vendor": vendor, "label": login},
            },
        )
        reader: Reader = "codex" if vendor == "openai" else "claude-statusline"
        identity = AllowanceIdentity(login, _PROVES_PRIVATE[0], "private-host", timestamp)
        window = AllowanceWindow("weekly", 50, 300, timestamp + timedelta(minutes=120), True)
        document = snapshot(reader, identity, "1.0", (window,))
        import_allowance(result.store, ident, json.dumps(document).encode(), now=timestamp)
    return result


def _check_private(output: str, lab: Lab) -> None:
    assert all(marker not in output for marker in _PROVES_PRIVATE)
    assert "private-host" not in output and str(lab.store) not in output


def test_recommendation_is_read_only_and_keeps_the_json_contract(
    lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Read an OS-restricted owner ledger and display only the permitted identities."""
    before = hashlib.sha256(lab.store.read_bytes()).digest()
    mode = lab.store.stat().st_mode & 0o777
    parent_mode = lab.store.parent.stat().st_mode & 0o777
    lab.store.chmod(0o400)
    lab.store.parent.chmod(0o500)
    try:
        assert main(lab.command("recommend", "--json")) == 0
        out = capsys.readouterr().out
        payload = json.loads(out)
        assert payload["schema"] == _SCHEME
        assert payload.keys() == {
            "schema",
            "class",
            "chosen",
            "runner",
            "ranked",
            "rejected",
            "catalogue_as_of",
            "ledger_as_of",
        }
        assert payload["chosen"] == {
            "provider": "openai",
            "model": "routine",
            "effort": "high",
            "account_id": "opaque-a",
            "band": "normal",
        }
        assert payload["ranked"][0]["pace"].count(".") == 1
        assert len(payload["ranked"][0]["pace"].split(".")[1]) == 3
        assert payload["ranked"][0]["cost_incomparable"] is False
        assert main(lab.command("recommend")) == 0
        text = capsys.readouterr().out
        assert "openai/routine high" in text and "opaque-a" in text
        _check_private(out + text, lab)
        assert hashlib.sha256(lab.store.read_bytes()).digest() == before
        assert not lab.journal.exists()
    finally:
        lab.store.parent.chmod(parent_mode)
        lab.store.chmod(mode)


def test_cross_vendor_usage_error_and_risk_override(
    lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Require author vendor before loading model evidence and honour risk overrides."""
    lab.policy(row=class_payload(vendor_rule="not_author_vendor"))
    assert main(lab.command("recommend", "--catalogue", str(lab.store / "missing"))) == 2
    assert "requires --author-vendor" in capsys.readouterr().err
    assert (
        main(lab.command("recommend", "--author-vendor", "openai", "--risk", "high", "--json")) == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["chosen"]["provider"] == "anthropic"
    assert payload["chosen"]["effort"] == "xhigh"
    assert payload["rejected"][0]["reasons"] == ["vendor_rule"]


def test_deterministic_runner_does_not_require_other_inputs(
    lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Return a registered runner by name without reading a quote or starting it."""
    lab.policy(row=class_payload(runner="clean-replay"), runners=["clean-replay"])
    for path in (lab.catalogue, lab.bars, lab.store):
        path.unlink()
    assert main(lab.command("recommend", "--json")) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["runner"] == "clean-replay" and payload["catalogue_as_of"] is None
    assert payload["chosen"] is None and payload["ranked"] == []
    assert main(lab.command("recommend")) == 0
    assert capsys.readouterr().out.strip() == "Runner clean-replay"
    assert not lab.journal.exists()


def test_no_candidate_preserves_json_and_exit_status(
    lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject below-bar candidates with the same output model and a nonzero status."""
    lab.policy(row=class_payload(quality_bar="frontier"))
    assert main(lab.command("recommend", "--json")) == 3
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema"] == _SCHEME and payload["chosen"] is None and payload["ranked"] == []
    assert all(item["reasons"] == ["bar"] for item in payload["rejected"])
    assert main(lab.command("recommend")) == 3
    assert "No eligible model" in capsys.readouterr().out


def test_owner_permission_floor_hides_the_rejected_path(
    lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject loose owner input without putting its private path in diagnostics."""
    lab.classes.chmod(0o644)
    assert main(lab.command("recommend", "--json")) == 2
    captured = capsys.readouterr()
    assert str(lab.classes) not in captured.err and not captured.out
    _check_private(captured.err, lab)


def test_only_explicit_escalation_records_one_owner_event(
    lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Journal an eligible alternate model against a distinct owner-only state path."""
    before = hashlib.sha256(lab.store.read_bytes()).digest()
    assert main(lab.command("recommend", "--json")) == 0
    capsys.readouterr()
    assert not lab.journal.exists()
    assert main(lab.command("escalate", "--to", "anthropic/premium", "--reason", " ")) == 2
    assert "printable reason" in capsys.readouterr().err
    assert not lab.journal.exists()
    assert (
        main(lab.command("escalate", "--to", "anthropic/premium", "--reason", "extra review")) == 0
    )
    _check_private(capsys.readouterr().out, lab)
    events = list(lab.journal.glob("*/event.json"))
    assert len(events) == 1
    event = json.loads(events[0].read_bytes())
    assert event["schema"] == "synapse.model-escalation.v1"
    assert event["kind"] == "model_escalation"
    assert event["chosen"] == {"provider": "openai", "model": "routine"}
    assert event["escalated"] == {"provider": "anthropic", "model": "premium"}
    assert event["account_id"] == "opaque-b" and event["reason"] == "extra review"
    assert events[0].stat().st_mode & 0o077 == 0
    assert hashlib.sha256(lab.store.read_bytes()).digest() == before
    assert main(lab.command("escalate", "--to", "openai/routine", "--reason", "same model")) == 2
    assert len(list(lab.journal.glob("*/event.json"))) == 1
    assert main(lab.command("escalate", "--to", "anthropic/premium", "--reason", "recheck")) == 0
    assert set(
        json.loads(path.read_bytes())["reason"] for path in lab.journal.glob("*/event.json")
    ) == {
        "extra review",
        "recheck",
    }


def test_escalation_preserves_existing_staged_evidence(lab: Lab) -> None:
    """Refuse an occupied journal slot without replacing its pending evidence."""
    before = lab.store.read_bytes()
    script = """
import sys
from pathlib import Path

from synapse_channel.cli import main

root = Path(sys.argv[1])

def populate_test_archive(event: str, args: tuple[object, ...]) -> None:
    # Populate the fixture when the CLI prepares its own private event directory.
    if event == "os.chmod" and isinstance(args[0], str):
        path = Path(args[0])
        if path.parent == root:
            (path / ".pending").write_bytes(b"existing private evidence")

sys.addaudithook(populate_test_archive)
raise SystemExit(main(sys.argv[2:]))
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(lab.journal),
            *lab.command("escalate", "--to", "anthropic/premium", "--reason", "extra review"),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
    )

    assert result.returncode == 2
    assert "the escalation record already exists" in result.stderr
    assert not result.stdout
    assert not list(lab.journal.glob("*/event.json"))
    (pending,) = lab.journal.glob("*/.pending")
    assert pending.read_bytes() == b"existing private evidence"
    assert lab.store.read_bytes() == before


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ('{"schema": "one", "schema": "two"}', "repeats a field"),
        ('{"rows": [NaN]}', "require finite"),
        ('{"rows":', "could not read"),
        ('{"schema": "unknown", "rows": []}', "unavailable routing data"),
    ],
)
def test_invalid_catalogue_has_no_private_diagnostics(
    lab: Lab, capsys: pytest.CaptureFixture[str], content: str, message: str
) -> None:
    """Reject ambiguous or invalid catalogue evidence without echoing private data."""
    lab.catalogue.write_text(content, encoding="utf-8")
    assert main(lab.command("recommend", "--json")) == 2
    result = capsys.readouterr()
    assert message in result.err and str(lab.catalogue) not in result.err
    assert not result.out and not lab.journal.exists()
    _check_private(result.err, lab)


def test_unregistered_class_is_refused_before_evidence(
    lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    """A class ID must resolve exactly even when its model evidence is absent."""
    lab.catalogue.unlink()
    assert main(lab.command("recommend", "--class", "unknown", "--json")) == 2
    assert "requested task class is unregistered" in capsys.readouterr().err


def _assert_advisory_class(cls: type, forbidden: frozenset[str]) -> None:
    declared_fields = set(getattr(cls, "__annotations__", {}))
    if is_dataclass(cls):
        declared_fields.update(field.name for field in fields(cls))
    assert not (declared_fields & forbidden), cls.__qualname__
    for name, member in vars(cls).items():
        if name.startswith("_") and name not in {"__init__", "__new__"}:
            continue
        assert name not in forbidden, cls.__qualname__
        methods: tuple[object, ...]
        if isinstance(member, property):
            methods = (member.fget, member.fset, member.fdel)
        elif isinstance(member, (classmethod, staticmethod)):
            methods = (member.__func__,)
        else:
            methods = (member,)
        for method in methods:
            if inspect.isfunction(method):
                assert not (inspect.signature(method).parameters.keys() & forbidden), (
                    method.__qualname__
                )


def _assert_advisory_module(module: ModuleType, forbidden: frozenset[str]) -> None:
    for name, member in inspect.getmembers(module):
        if name.startswith("_") or getattr(member, "__module__", None) != module.__name__:
            continue
        if inspect.isfunction(member):
            assert not (inspect.signature(member).parameters.keys() & forbidden), name
        elif inspect.isclass(member):
            _assert_advisory_class(member, forbidden)


def test_models_surface_has_no_running_work_identifiers() -> None:
    """Keep recommendations advisory across public functions, classes and CLI flags."""
    forbidden = frozenset(
        {
            "task",
            "task_id",
            "run",
            "run_id",
            "running_task",
            "running_task_id",
            "session",
            "session_id",
            "conversation",
            "conversation_id",
        }
    )
    modules = [
        "synapse_channel.cli_models",
        "synapse_channel.cli_model_routing",
        "synapse_channel.cli_model_budget",
        "synapse_channel.cli_model_apply",
    ]
    modules.extend(
        f"synapse_channel.participants.{entry.name}"
        for entry in pkgutil.iter_modules(synapse_channel.participants.__path__)
        if entry.name.startswith("routing")
    )
    modules.extend(
        f"synapse_channel.operations.{entry.name}"
        for entry in pkgutil.iter_modules(synapse_channel.operations.__path__)
        if entry.name.startswith("seat_model_")
    )
    for module_name in modules:
        _assert_advisory_module(importlib.import_module(module_name), forbidden)
    parser = argparse.ArgumentParser()
    add_parsers(parser.add_subparsers())
    pending = [parser]
    checked = []
    while pending:
        node = pending.pop()
        for action in node._actions:
            if isinstance(action, argparse._SubParsersAction):
                pending.extend(action.choices.values())
            assert all(
                flag.lstrip("-").replace("-", "_") not in forbidden
                for flag in action.option_strings
            )
        checked.append(node.prog)
    assert any(item.endswith("models recommend") for item in checked)
    assert any(item.endswith("models escalate") for item in checked)
