# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — guardrail console and private file boundaries
"""Exercise the guardrail command from a separate Python or installed CLI process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from uuid import UUID

import pytest

from synapse_channel.cli import main
from synapse_channel.core.secure_path import apply_owner_only_file, assert_owner_only_file_path


def _call(*args: str, text: str = "") -> subprocess.CompletedProcess[bytes]:
    console = os.environ.get("SYNAPSE_GUARDRAIL_CLI")
    command = (
        [console]
        if console
        else [
            sys.executable,
            "-c",
            "from synapse_channel.cli import main; raise SystemExit(main())",
        ]
    )
    return subprocess.run(
        [*command, "guardrail", *args],
        input=text.encode(),
        capture_output=True,
        check=False,
        timeout=20,
    )


def _policy(path: Path, *checks: Mapping[str, object]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema": "synapse.guardrail-policy.v1",
                "name": "example",
                "checks": checks,
            }
        ),
        encoding="utf-8",
    )
    apply_owner_only_file(path)
    return path


def test_check_reads_stdin_and_files_with_a_stable_json_verdict(tmp_path: Path) -> None:
    """Bind the exact file bytes and still keep matched text out of stdout."""
    rule = {"id": "one", "kind": "keywords", "terms": ["private-example"], "action": "fail"}
    config = _policy(tmp_path / "policy.json", rule)
    phrase = "example private-example"
    document = tmp_path / "text"
    document.write_text(phrase, encoding="utf-8")
    refused = _call("check", "--policy", str(config), "--json", "--input", str(document))
    assert refused.returncode == 2 and not refused.stderr
    payload = json.loads(refused.stdout)
    assert payload["schema"] == "synapse.guardrail-verdict.v1"
    assert payload["checks"][0]["findings"] == [{"entity": "keyword", "start": 8, "end": 23}]
    assert b"private-example" not in refused.stdout
    assert payload["evaluated_at_ms"] > 0
    ok = _call("check", "--policy", str(config), text="normal input")
    assert ok.returncode == 0 and ok.stdout == b"pass\n"


def test_default_policy_explain_and_private_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read the XDG policy and write a new private file without opening an existing target."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    rule = {"id": "address", "kind": "pii", "entities": ["email"], "action": "sanitize"}
    _policy(tmp_path / "synapse-channel" / "guardrails.json", rule)
    result = _call("explain")
    assert result.returncode == 0
    metadata = json.loads(result.stdout)
    assert metadata["checks"] == [{"id": "address", "kind": "pii", "action": "sanitize"}]
    assert metadata["policy_digest"].startswith("sha256:")
    assert metadata["normalize"]["unicode"] == "NFKC"
    output = tmp_path / "public.txt"
    content = "Notify qa@example.org\r\n"
    sanitized = _call("sanitize", "--output", str(output), text=content)
    assert sanitized.returncode == 0 and not sanitized.stdout
    assert_owner_only_file_path(output, purpose="sanitized text", require_single_link=True)
    assert output.read_bytes() == b"Notify [REDACTED_EMAIL]\n"
    refuse_overwrite = _call("sanitize", "--output", str(output), text="old output preserved")
    assert refuse_overwrite.returncode == 1
    assert output.read_bytes() == b"Notify [REDACTED_EMAIL]\n"
    stdout = _call("sanitize", text=content)
    assert stdout.returncode == 0 and stdout.stdout == output.read_bytes()


def test_cli_refuses_an_invalid_or_shared_policy_without_echoing_it(tmp_path: Path) -> None:
    """Refuse an ambiguous policy before opening its input or returning a verdict."""
    invalid = tmp_path / "private-path"
    invalid.write_text('{"id": "first", "id": "duplicate"}', encoding="utf-8")
    apply_owner_only_file(invalid)
    result = _call("check", "--policy", str(invalid), "--json", text="never echoed")
    assert result.returncode == 1 and not result.stdout
    assert str(invalid).encode() not in result.stderr
    assert b"duplicate" not in result.stderr
    linked = tmp_path / "policy-link"
    os.link(invalid, linked)
    result = _call("explain", "--policy", str(linked))
    assert result.returncode == 1 and b"unavailable" in result.stderr


def test_cli_returns_error_for_an_incomplete_regex_check(tmp_path: Path) -> None:
    """Keep the verdict complete when matches exceed the bounded worker budget."""
    rule = {"id": "short", "kind": "regex", "pattern": "token", "action": "fail"}
    config = _policy(tmp_path / "policy.json", rule)
    result = _call("check", "--policy", str(config), "--json", text="token " * 4097)
    assert result.returncode == 3
    payload = json.loads(result.stdout)
    assert payload["outcome"] == "error"
    assert payload["checks"][0]["findings"] == []


def test_explain_includes_effective_secret_thresholds(tmp_path: Path) -> None:
    """Describe thresholds without copying words or matched values into explanations."""
    rule = {"id": "tokens", "kind": "secrets", "strictness": "strict", "action": "fail"}
    config = _policy(tmp_path / "policy.json", rule)
    explained = _call("explain", "--policy", str(config))
    assert explained.returncode == 0
    assert json.loads(explained.stdout)["checks"][0]["threshold"] == {
        "minimum_length": 12,
        "entropy_bits_per_character": 3.5,
    }


def test_cli_rejects_non_utf8_and_withholds_incomplete_sanitization(tmp_path: Path) -> None:
    """Refuse invalid input bytes and avoid publishing an incomplete result."""
    rule = {"id": "red", "kind": "keywords", "terms": ["red"], "action": "sanitize"}
    config = _policy(tmp_path / "policy.json", rule)
    invalid = tmp_path / "invalid"
    invalid.write_bytes(b"\xff")
    result = _call("check", "--policy", str(config), "--input", str(invalid), "--json")
    assert result.returncode == 1 and not result.stdout
    output = tmp_path / "output"
    incomplete = _call(
        "sanitize", "--policy", str(config), "--output", str(output), text="red " * 4097
    )
    assert incomplete.returncode == 3 and not incomplete.stdout and not output.exists()


def test_cli_bounds_the_raw_input_before_evaluation(tmp_path: Path) -> None:
    """Apply a restrictive policy byte cap to stdin."""
    rule = {"id": "word", "kind": "keywords", "terms": ["red"], "action": "fail"}
    config = tmp_path / "policy.json"
    config.write_text(
        json.dumps(
            {
                "schema": "synapse.guardrail-policy.v1",
                "name": "bounded",
                "normalize": {"max_bytes": 2},
                "checks": [rule],
            }
        ),
        encoding="utf-8",
    )
    apply_owner_only_file(config)
    verdict = _call("check", "--policy", str(config), "--json", text="red")
    assert verdict.returncode == 1 and not verdict.stdout
    assert b"input exceeds max_bytes" in verdict.stderr


def test_cli_keeps_an_existing_staging_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refuse a reserved staging name and preserve the existing private file."""
    config = _policy(
        tmp_path / "policy.json",
        {"id": "word", "kind": "keywords", "terms": ["red"], "action": "sanitize"},
    )
    source = tmp_path / "text"
    source.write_text("red", encoding="utf-8")
    event = UUID(int=1)
    staged = tmp_path / f".guardrail-{event.hex}"
    staged.write_bytes(b"owner content")
    apply_owner_only_file(staged)
    monkeypatch.setattr("synapse_channel.cli_guardrail.uuid4", lambda: event)
    output = tmp_path / "out"
    result = main(
        [
            "guardrail",
            "sanitize",
            "--policy",
            str(config),
            "--input",
            str(source),
            "--output",
            str(output),
        ]
    )
    assert result == 1 and staged.read_bytes() == b"owner content" and not output.exists()
