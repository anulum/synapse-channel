# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — runtime type checks on the Linux shard plan
"""Exercise package instrumentation and the isolation of the coverage pass."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path
from typing import cast

import pytest
import yaml
from typeguard import TypeCheckError, config

from invalid_arguments import invalid_arguments
from synapse_channel.core.channels import MAX_CHANNELS, ChannelRegistry

ROOT = Path(__file__).resolve().parents[1]


def test_runtime_typing_rejects_a_late_invalid_event_key() -> None:
    """Instrument a fresh package import and check nested fields beyond the first item."""
    program = """
from typeguard import CollectionCheckStrategy, TypeCheckError, config, install_import_hook

config.collection_check_strategy = CollectionCheckStrategy.ALL_ITEMS
with install_import_hook("synapse_channel"):
    from synapse_channel.core.merkle import build_root
    from synapse_channel.core.persistence import StoredEvent

first = StoredEvent(1, 1.0, "chat", {"text": "one"})
second = StoredEvent(2, 2.0, "chat", {"text": "two"})
assert build_root([first, second]).tree_size == 2
second.payload[7] = "invalid"
try:
    build_root([first, second])
except TypeCheckError as exc:
    assert "key 7" in str(exc) and "payload" in str(exc) and "item 1" in str(exc)
else:
    raise AssertionError("nested invalid event key reached the Merkle builder")
"""
    subprocess.run(
        [sys.executable, "-W", "error", "-c", program],
        check=True,
        timeout=60,
    )


@pytest.mark.docs_contract
def test_runtime_typing_precedes_uninstrumented_coverage_on_the_same_plan() -> None:
    """Require the same delegated shard and host inputs without combining measurements."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    steps = workflow["jobs"]["test"]["steps"]
    typed, coverage = [
        step
        for step in steps
        if "shard-lane=linux-" in step.get("run", "")
        and step.get("if") == "matrix.python-version == '3.12'"
    ]
    assert not typed.get("continue-on-error") and not coverage.get("continue-on-error")
    assert typed["env"] == {
        key: value for key, value in coverage["env"].items() if key != "SYNAPSE_TEST_COVERAGE_DIR"
    }
    command = typed["run"]
    assert command.startswith("bash tools/run_delegated_tests.sh python -m pytest tests ")
    assert "--typeguard-packages=synapse_channel" in command
    assert "--typeguard-collection-check-strategy=ALL_ITEMS" in command
    assert "-W error::typeguard.InstrumentationWarning" in command
    assert "-W error::typeguard.TypeHintWarning" in command
    assert "--no-cov" in command and "--cov=synapse_channel" in coverage["run"]
    assert "--typeguard" not in coverage["run"]
    for argument in (
        "-p tools.pytest_shard",
        "--shard-index=${{ matrix.shard }}",
        "--shard-count=${{ needs.test-timings.outputs.coverage_count }}",
        "--shard-plan=planning/linux-${{ matrix.python-version }}.json",
        '--randomly-seed="$GITHUB_RUN_NUMBER" --randomly-dont-reset-seed',
        '-o "$CI_PYTEST_FILES"',
    ):
        assert argument in command and argument in coverage["run"]


@pytest.mark.docs_contract
def test_notebook_lock_covers_both_development_groups() -> None:
    """Keep direct tool pins synchronized with the hashed wheel set consumed in CI."""
    groups = tomllib.loads((ROOT / "pyproject.toml").read_text())["dependency-groups"]
    lock = tomllib.loads((ROOT / "pylock.toml").read_text())
    assert lock["lock-version"] == "1.0"
    packages = lock["packages"]
    pins = {f"{package['name']}=={package['version']}" for package in packages}
    assert {"include-group": "dev"} in groups["assurance"]
    assert set(groups["dev"]) <= pins
    assert {dep for dep in groups["assurance"] if isinstance(dep, str)} <= pins
    for package in packages:
        assert package["wheels"]
        for wheel in package["wheels"]:
            assert len(bytes.fromhex(wheel["hashes"]["sha256"])) == 32


def test_negative_input_contract_is_scoped_and_exact(pytestconfig: pytest.Config) -> None:
    """A missing, additional or misattributed violation must fail the instrumented pass."""
    previous = config.typecheck_fail_callback
    invalid = cast(int, float("inf"))
    with invalid_arguments(pytestconfig, "core.channels", "max_channels"):
        assert ChannelRegistry(max_channels=invalid).max_channels == MAX_CHANNELS
    assert config.typecheck_fail_callback is previous
    if pytestconfig.getoption("typeguard_packages", default=None):
        with pytest.raises(AssertionError, match="Missing runtime argument"):
            with invalid_arguments(pytestconfig, "core.channels", "max_channels"):
                ChannelRegistry(max_channels=3)
        for module, name in (("core.state", "max_channels"), ("core.channels", "limit")):
            with pytest.raises(TypeCheckError, match="max_channels"):
                with invalid_arguments(pytestconfig, module, name):
                    ChannelRegistry(max_channels=invalid)
        with pytest.raises(TypeCheckError, match="max_channels"):
            with invalid_arguments(pytestconfig, "core.channels", "max_channels"):
                ChannelRegistry(max_channels=invalid)
                ChannelRegistry(max_channels=invalid)
    assert config.typecheck_fail_callback is previous
