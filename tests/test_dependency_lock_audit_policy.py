# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — dependency lock audit workflow policy
"""Require lock discovery and audit failures to reach the main CI gate."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from tools.npm_audit_gate import AUDIT_COMMAND
from tools.pip_audit_gate import HASHED_FLAGS, audit_command

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/ci.yml"
NODE_GATE = (
    "python3 {prefix}tools/npm_audit_gate.py"
    " --exceptions {prefix}.github/npm-audit-exceptions.json {lock}"
)
PYTHON_GATE = (
    'python tools/pip_audit_gate.py --exceptions .github/pip-audit-exceptions.json "$lock"'
)


def test_lock_audits_discover_tracked_python_and_node_inputs() -> None:
    """Both audit selectors cover actual maintained locks, including integration pins."""
    text = WORKFLOW.read_text(encoding="utf-8")
    for pattern, required in (
        ("requirements*.txt", "integrations/github-app/requirements-dev.txt"),
        ("package-lock.json", "integrations/pi/package-lock.json"),
    ):
        selector = f":(glob)**/{pattern}"
        tracked = (
            subprocess.check_output(["git", "ls-files", "-z", "--", selector], cwd=ROOT)
            .decode()
            .split("\0")
        )
        assert required in tracked
        assert f"git ls-files -z -- '{selector}'" in text
    assert 'test -s "$RUNNER_TEMP/python-locks.list"' in text
    assert 'test -s "$RUNNER_TEMP/node-locks.list"' in text


def test_lock_audits_are_required_and_cannot_hide_failed_checks() -> None:
    """Both whole-lock audits propagate failures into the required aggregate job."""
    text = WORKFLOW.read_text(encoding="utf-8")
    audits = text.split("\n  python-lock-audit:\n", 1)[1].split(
        "\n  # Single required status check", 1
    )[0]
    gate = text.split("\n  ci:\n", 1)[1]
    needs = gate.split("needs: [", 1)[1].split("]", 1)[0].split(", ")
    assert "python-lock-audit" in needs
    assert "node-lock-audit" in needs
    assert audits.count('exit "$audit_status"') == 2
    assert audits.count("audit_status=1") == 2
    assert audits.count("set -euo pipefail") == 2
    for weakening in ("continue-on-error", "|| true", "--ignore-vuln", "--audit-level", "--omit"):
        assert weakening not in audits


def test_lock_audit_commands_inspect_pins_without_package_installation() -> None:
    """Pin advisory scans to the committed complete locks and every dependency scope."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert PYTHON_GATE in text
    hashed = audit_command(Path("requirements.txt"), hashed=True, service="pypi")
    assert hashed[3:7] == [*HASHED_FLAGS, "-r", "requirements.txt"]
    assert HASHED_FLAGS == ("--disable-pip", "--require-hashes")
    plain = audit_command(Path("requirements.txt"), hashed=False, service="pypi")
    assert plain[3:5] == ["-r", "requirements.txt"]
    assert NODE_GATE.format(prefix="", lock='"$lock"') in text
    assert 'done < "$RUNNER_TEMP/python-locks.list"' in text
    assert 'done < "$RUNNER_TEMP/node-locks.list"' in text


def test_every_python_lock_audit_in_ci_goes_through_the_expiring_exception_gate() -> None:
    """ci.yml reads Python locks only through the gate, so no audit bypasses its exceptions."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pip_audit -r" not in text and "pip-audit -r" not in text
    assert "--ignore-vuln" not in text
    calls = [
        line
        for line in text.splitlines()
        if "tools/pip_audit_gate.py" in line and not line.lstrip().startswith(("- ", "#"))
    ]
    assert len(calls) == 1
    assert "--exceptions .github/pip-audit-exceptions.json" in calls[0]


def test_the_semgrep_lock_carries_the_repaired_versions_and_ci_installs_exactly_it() -> None:
    """Semgrep's metadata refuses the overrides, so only --no-deps installs what is locked."""
    requirements = ROOT / ".github" / "requirements"
    overrides = [
        line
        for line in (requirements / "semgrep-overrides.in").read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]
    lock = (requirements / "requirements-semgrep.txt").read_text(encoding="utf-8")
    assert overrides
    for pin in overrides:
        name, version = pin.split("==")
        assert re.findall(rf"^{re.escape(name)}==(\S+)", lock, re.MULTILINE) == [version]
    install = (
        "-m pip install --no-deps --require-hashes \\\n"
        "            -r .github/requirements/requirements-semgrep.txt\n"
    )
    assert WORKFLOW.read_text(encoding="utf-8").count(install) == 1


def test_every_npm_audit_goes_through_the_expiring_exception_gate() -> None:
    """No workflow calls npm audit directly, so the gate's exception rules cannot be bypassed."""
    assert AUDIT_COMMAND == ("npm", "audit", "--package-lock-only", "--json")
    vscode = (ROOT / ".github/workflows/clients-vscode.yml").read_text(encoding="utf-8")
    assert (
        NODE_GATE.format(prefix="../../", lock="package-lock.json").replace("python3 ", "python ")
        in vscode
    )
    gate_calls = 0
    for workflow in sorted((ROOT / ".github/workflows").glob("*.yml")):
        text = workflow.read_text(encoding="utf-8")
        assert "npm audit" not in text, workflow.name
        for line in text.splitlines():
            if "tools/npm_audit_gate.py" in line and not line.lstrip().startswith(("- ", "#")):
                gate_calls += 1
                assert "--audit-level" not in line and "--omit" not in line, workflow.name
    assert gate_calls == 2
