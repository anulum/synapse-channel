# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the shipped policy-check GitHub Action stays wired to the real CLI

"""Contract tests for the root ``action.yml`` composite GitHub Action.

The action cannot run outside GitHub's runner, so these tests pin what can
drift silently: the declared inputs against the flags the wrapped
``synapse policy-check`` parser actually accepts, the env-mediated quoting
discipline (no ``${{ inputs.* }}`` interpolated into a ``run:`` body, where it
would be a shell-injection vector), the supply-chain pin staying identical to
the one the repo's own CI uses, and the output plumbing through
``GITHUB_OUTPUT``.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

import synapse_channel
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
ACTION = ROOT / "action.yml"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def _action() -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load(ACTION.read_text(encoding="utf-8")))


def _run_steps(action: dict[str, Any]) -> list[dict[str, Any]]:
    return [step for step in action["runs"]["steps"] if "run" in step]


def test_action_is_composite_with_required_inputs() -> None:
    action = _action()
    assert action["runs"]["using"] == "composite"
    assert len(action["description"]) < 125
    inputs = action["inputs"]
    for name in ("task", "policy", "receipt-json"):
        assert inputs[name]["required"] is True, name
    for name in ("enforce", "merkle-db", "trusted-signing-keys", "version", "python-version"):
        assert inputs[name]["required"] is False, name
    assert inputs["enforce"]["default"] == "true"


def test_action_flags_exist_on_the_real_policy_check_parser() -> None:
    """Every long flag the action passes must parse; a rename would break users."""
    action_script = "\n".join(step["run"] for step in _run_steps(_action()))
    flags = set(re.findall(r"--[a-z-]+", action_script)) - {
        "--disable-pip-version-check",
    }
    parser = build_parser()
    args = parser.parse_args(
        [
            "policy-check",
            "T",
            "--policy",
            "p.json",
            "--receipt-json",
            "r.json",
            "--json",
            "--enforce",
            "--merkle-db",
            "hub.db",
            "--trusted-signing-key",
            "hub.pub",
        ]
    )
    accepted = {
        "--policy",
        "--receipt-json",
        "--json",
        "--enforce",
        "--merkle-db",
        "--trusted-signing-key",
    }
    assert flags == accepted
    assert args.enforce is True
    assert args.trusted_signing_keys == ["hub.pub"]


def test_action_run_bodies_never_interpolate_inputs_directly() -> None:
    """Inputs must reach bash through env, never via ``${{ }}`` in the script."""
    for step in _run_steps(_action()):
        assert "${{" not in step["run"], step.get("name", "unnamed step")
        assert step["shell"] == "bash"


def test_action_inputs_are_all_mapped_into_env() -> None:
    """Every declared input feeds a step (env or a with-block), so none is dead."""
    action = _action()
    steps = action["runs"]["steps"]
    consumed: set[str] = set()
    for step in steps:
        for value in list(step.get("env", {}).values()) + list(step.get("with", {}).values()):
            consumed.update(re.findall(r"inputs\.([a-z-]+)", str(value)))
    assert consumed == set(action["inputs"])


def test_action_setup_python_pin_matches_the_repo_ci() -> None:
    """The composite reuses the exact setup-python SHA the repo's CI verified."""
    action_uses = [step["uses"] for step in _action()["runs"]["steps"] if "uses" in step]
    assert len(action_uses) == 1
    ci_text = CI_WORKFLOW.read_text(encoding="utf-8")
    pinned = set(re.findall(r"uses: (actions/setup-python@[0-9a-f]{40})", ci_text))
    assert len(pinned) == 1
    assert action_uses[0].split(" #")[0].strip() in pinned


def test_action_emits_the_report_output() -> None:
    action = _action()
    assert action["outputs"]["report"]["value"] == "${{ steps.check.outputs.report }}"
    check = next(step for step in action["runs"]["steps"] if step.get("id") == "check")
    assert "GITHUB_OUTPUT" in check["run"]
    # The exit status must be the CLI's own, preserved across the output write.
    assert 'exit "$status"' in check["run"]


def test_action_forwards_each_trusted_key_line_as_its_own_flag() -> None:
    check = next(step for step in _run_steps(_action()) if step.get("id") == "check")
    assert 'args+=("--trusted-signing-key=$key")' in check["run"]
    assert "while IFS= read -r key" in check["run"]


def test_action_warns_that_it_is_deprecated_before_installing() -> None:
    """The first step points users at the pinned, hash-verified stand-alone Action."""
    action = _action()
    assert action["description"].startswith("Deprecated: use anulum/synapse-policy-check-action")
    first = action["runs"]["steps"][0]
    assert first["name"] == "Deprecation notice"
    assert first["run"].startswith('echo "::warning title=Deprecated action::')
    assert "anulum/synapse-policy-check-action" in first["run"]


def _parse_github_output(text: str) -> dict[str, str]:
    """Parse ``GITHUB_OUTPUT`` key=value and heredoc ``key<<DELIM`` entries strictly."""
    outputs: dict[str, str] = {}
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if "<<" in line:
            key, delimiter = line.split("<<", 1)
            index += 1
            body: list[str] = []
            while index < len(lines) and lines[index] != delimiter:
                body.append(lines[index])
                index += 1
            assert index < len(lines), f"unterminated GITHUB_OUTPUT delimiter {delimiter!r}"
            outputs[key] = "\n".join(body)
        elif "=" in line:
            key, value = line.split("=", 1)
            outputs[key] = value
        index += 1
    return outputs


def _run_check_step(
    tmp_path: Path,
    *,
    task: str,
    policy: str,
    receipt: str,
    enforce: str = "true",
    merkle_db: str = "",
    trusted_keys: str = "",
    fake_synapse_body: str | None = None,
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    """Run the composite Action's ``check`` bash step verbatim against the real CLI."""
    check = next(step for step in _run_steps(_action()) if step.get("id") == "check")
    bash = shutil.which("bash") or "/bin/bash"
    output_file = tmp_path / f"github-output-{secrets.token_hex(4)}.txt"
    output_file.write_text("", encoding="utf-8")
    synapse_fn = (
        f"synapse() {{\n{fake_synapse_body}\n}}\n"
        if fake_synapse_body is not None
        else 'synapse() { "$TEST_PYTHON" -m synapse_channel.cli "$@"; }\n'
    )
    preamble = 'python() { "$TEST_PYTHON" "$@"; }\n' + synapse_fn
    env: dict[str, str] = {
        key: os.environ[key]
        for key in ("PATH", "HOME", "TMPDIR", "SYSTEMROOT")
        if key in os.environ
    }
    env.update(
        {
            "TEST_PYTHON": sys.executable,
            "PYTHONPATH": str(Path(synapse_channel.__file__).resolve().parents[1]),
            "GITHUB_OUTPUT": str(output_file),
            "CHECK_TASK": task,
            "CHECK_POLICY": policy,
            "CHECK_RECEIPT": receipt,
            "CHECK_ENFORCE": enforce,
            "CHECK_MERKLE_DB": merkle_db,
            "CHECK_TRUSTED_KEYS": trusted_keys,
        }
    )
    completed = subprocess.run(
        [bash, "-c", preamble + str(check["run"])],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    return completed, _parse_github_output(output_file.read_text(encoding="utf-8"))


def _write_policy_fixtures(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Write a real enforcement policy alongside passing and failing receipts."""
    policy = tmp_path / "policy.json"
    passing = tmp_path / "pass.json"
    failing = tmp_path / "fail.json"
    policy.write_text(
        json.dumps(
            {
                "version": 1,
                "mode": "enforcement",
                "rules": {"required_tests": {"commands": ["pytest"]}},
            }
        ),
        encoding="utf-8",
    )
    passing.write_text(
        json.dumps(
            {
                "task_id": "T1",
                "owner": "ci",
                "evidence": ["pytest -q passed"],
                "changed_files": [],
            }
        ),
        encoding="utf-8",
    )
    failing.write_text(
        json.dumps({"task_id": "T1", "owner": "ci", "evidence": [], "changed_files": []}),
        encoding="utf-8",
    )
    return policy, passing, failing


def test_action_treats_leading_option_and_delimiter_tasks_as_literal_subjects(
    tmp_path: Path,
) -> None:
    """Leading-dash, shell-metacharacter, and delimiter-spoofing tasks stay literal subjects."""
    missing = _run_check_step(
        tmp_path,
        task="--help",
        policy=str(tmp_path / "missing-policy.json"),
        receipt=str(tmp_path / "missing-receipt.json"),
    )[0]
    assert missing.returncode == 2, missing.stdout + missing.stderr
    assert "usage:" not in missing.stdout.lower()

    policy, passing, _failing = _write_policy_fixtures(tmp_path)
    for task in (
        "--help",
        "-h",
        "release/1.0 $(echo unsafe) `id` --policy=other",
        "multi-line\nSYNAPSE_POLICY_REPORT\ninjected=evil",
    ):
        completed, outputs = _run_check_step(
            tmp_path, task=task, policy=str(policy), receipt=str(passing)
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert set(outputs) == {"report"}, outputs
        report = json.loads(outputs["report"])
        assert (report["subject"], report["overall"], report["blocked"]) == (task, "pass", False)


def test_action_validates_enforce_enum_and_required_inputs_fail_closed(tmp_path: Path) -> None:
    """Only literal true/false enforce values run; bad enums, empty inputs, and bad paths fail 2."""
    policy, _passing, failing = _write_policy_fixtures(tmp_path)

    enforced, enforced_out = _run_check_step(
        tmp_path, task="T1", policy=str(policy), receipt=str(failing), enforce="true"
    )
    assert enforced.returncode == 1, enforced.stdout + enforced.stderr
    enforced_report = json.loads(enforced_out["report"])
    assert (enforced_report["overall"], enforced_report["blocked"]) == ("fail", True)

    advisory, advisory_out = _run_check_step(
        tmp_path, task="T1", policy=str(policy), receipt=str(failing), enforce="false"
    )
    assert advisory.returncode == 0, advisory.stdout + advisory.stderr
    advisory_report = json.loads(advisory_out["report"])
    assert (advisory_report["overall"], advisory_report["blocked"]) == ("fail", False)

    for bad_enforce in ("True", "FALSE", "1", "yes", ""):
        refused, refused_out = _run_check_step(
            tmp_path, task="T1", policy=str(policy), receipt=str(failing), enforce=bad_enforce
        )
        assert refused.returncode == 2, (bad_enforce, refused.stdout, refused.stderr)
        assert "enforce must be" in refused.stderr
        assert refused_out == {}

    for task, pol, rec in (
        ("", str(policy), str(failing)),
        ("T1", "", str(failing)),
        ("T1", str(policy), ""),
    ):
        empty, empty_out = _run_check_step(tmp_path, task=task, policy=pol, receipt=rec)
        assert empty.returncode == 2
        assert empty_out == {}

    dash_receipt, _ = _run_check_step(
        tmp_path, task="T1", policy=str(policy), receipt="--missing-receipt.json"
    )
    assert dash_receipt.returncode == 2
    assert "receipt file does not exist: --missing-receipt.json" in dash_receipt.stdout


@pytest.mark.parametrize(
    "fake_body",
    [
        'printf "usage: synapse policy-check\\n"; return 0',
        'printf \'{"subject":"OTHER","overall":"pass","blocked":false}\\n\'; return 0',
        'printf \'{"subject":"T1","overall":"fail","blocked":true}\\n\'; return 0',
    ],
)
def test_action_refuses_mismatched_or_malformed_report_from_zero_exit(
    tmp_path: Path, fake_body: str
) -> None:
    """Exit 0 without a valid JSON report matching the literal task and status fails closed."""
    policy, passing, _failing = _write_policy_fixtures(tmp_path)
    completed, outputs = _run_check_step(
        tmp_path,
        task="T1",
        policy=str(policy),
        receipt=str(passing),
        fake_synapse_body=fake_body,
    )
    assert completed.returncode == 2, completed.stdout + completed.stderr
    assert outputs == {}
