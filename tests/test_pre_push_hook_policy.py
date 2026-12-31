# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — policy contract for lightweight pre-push hooks
"""Keep ordinary pushes fast while enforcing metadata and history integrity."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / ".pre-commit-config.yaml"

_EXPECTED_HOOKS = {
    "pre-push-api-breaks": (
        "python tools/check_api_breaks.py --base origin/main --default-branch origin/main"
    ),
    "pre-push-capability-manifest": "python tools/capability_manifest.py --check",
    "pre-push-commit-trailers": "python tools/check_commit_trailers.py",
    "pre-push-invariant-conformance": "python tools/invariant_conformance.py --check",
    "pre-push-guarantee-register": "python tools/guarantee_register.py --check",
    "pre-push-version-sync": "python tools/check_version_sync.py",
}
_PRE_COMMIT_ONLY_HOOKS = (
    "ruff",
    "ruff-format",
    "trailing-whitespace",
    "end-of-file-fixer",
    "check-yaml",
    "check-toml",
    "check-merge-conflict",
    "check-added-large-files",
    "typos",
    "gitleaks",
    "mypy-whole-tree",
    "capability-manifest",
    "llms-txt",
    "version-sync",
)


def _hook_block(text: str, hook_id: str) -> str:
    """Return one local hook block from the pre-commit configuration."""
    return text.split(f"- id: {hook_id}", 1)[1].split("\n      - id:", 1)[0]


def test_pre_push_hooks_are_installed_and_fixed_scope() -> None:
    text = CONFIG.read_text(encoding="utf-8")

    assert "default_install_hook_types: [pre-commit, commit-msg, pre-push]" in text
    assert "default_stages: [pre-commit]" in text
    for hook_id, entry in _EXPECTED_HOOKS.items():
        block = _hook_block(text, hook_id)
        assert f"entry: {entry}" in block
        assert "language: system" in block
        assert "stages: [pre-push]" in block
        assert "always_run: true" in block
        assert "pass_filenames: false" in block
    assert text.count("stages: [pre-push]") == len(_EXPECTED_HOOKS)
    for hook_id in _PRE_COMMIT_ONLY_HOOKS:
        assert "stages: [pre-commit]" in _hook_block(text, hook_id)

    capability = _hook_block(text, "capability-manifest")
    assert "entry: python tools/capability_manifest.py --check" in capability
    assert "always_run: true" in capability
    assert "pass_filenames: false" in capability


def test_the_shape_of_the_package_is_checked_at_the_commit() -> None:
    """A new string enum or a grown module fails at the commit, not first in the hosted run."""
    block = _hook_block(CONFIG.read_text(encoding="utf-8"), "package-shape")
    entry = next(line for line in block.splitlines() if line.strip().startswith("entry:"))
    tests = [word for word in entry.split() if word.startswith("tests/")]

    assert "stages: [pre-commit]" in block
    assert "pass_filenames: false" in block
    assert tests == [
        "tests/test_python_version_contract.py",
        "tests/test_mcp_refactor_structure.py",
    ]
    pattern = re.compile(block.split("files: ", 1)[1].splitlines()[0])
    for path in (*tests, "src/synapse_channel/core/wake_marks.py"):
        assert (ROOT / path).is_file()
        assert pattern.search(path)
    assert not pattern.search("docs/index.md")


def test_pre_push_hooks_cannot_smuggle_in_exhaustive_checks() -> None:
    text = CONFIG.read_text(encoding="utf-8")
    blocks = " ".join(_hook_block(text, hook_id).lower() for hook_id in _EXPECTED_HOOKS)

    for forbidden in (
        "preflight.sh",
        "pytest",
        "--cov",
        "mypy",
        "mkdocs",
        "pip-audit",
        "pip_audit",
    ):
        assert forbidden not in blocks


def test_exhaustive_preflight_is_not_documented_as_an_ordinary_push_gate() -> None:
    preflight = (ROOT / "tools" / "preflight.sh").read_text(encoding="utf-8")
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")

    assert "not the ordinary pre-push hook" in preflight
    assert "let CI own the exhaustive" in preflight
    assert "before EVERY push" not in preflight
    assert "lightweight pre-push hooks" in makefile
