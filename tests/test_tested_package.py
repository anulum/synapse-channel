# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the package that a test session tests
"""A session tests the package of its own checkout, or the one it was told to test."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from _platform_caps import create_link_or_skip
from hang_guard import HANG_GUARD_SECONDS

_ROOT = Path(__file__).resolve().parents[1]


def _collect(
    source: Path,
    tested: Path | None = None,
    *,
    interpreter: tuple[str, ...] = (),
    file: str = "tests/test_core_errors.py",
) -> subprocess.CompletedProcess[str]:
    """Collect one test file with ``source`` first on the import path and ``tested`` named."""
    environment = {**os.environ, "PYTHONPATH": str(source), "PYTHONDONTWRITEBYTECODE": "1"}
    environment.pop("SYNAPSE_TESTED_PACKAGE", None)
    if tested is not None:
        environment["SYNAPSE_TESTED_PACKAGE"] = str(tested)
    return subprocess.run(
        [
            sys.executable,
            *interpreter,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "--no-cov",
            "-p",
            "no:cacheprovider",
            file,
        ],
        cwd=_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )


def test_the_package_of_the_checkout_is_accepted() -> None:
    """The source folder beside the tests is what the session imports."""
    session = _collect(_ROOT / "src")
    assert session.returncode == pytest.ExitCode.OK, session.stdout + session.stderr
    assert "tests/test_core_errors.py" in session.stdout


def test_another_copy_of_the_package_is_tested_only_by_name(tmp_path: Path) -> None:
    """A complete second copy imports just as well, so only its place tells it apart."""
    installed = tmp_path / "site-packages"
    package = installed / "synapse_channel"
    source = _ROOT / "src" / "synapse_channel"
    shutil.copytree(source, package, ignore=shutil.ignore_patterns("__pycache__"))
    refused = _collect(installed)
    assert refused.returncode == pytest.ExitCode.USAGE_ERROR, refused.stdout + refused.stderr
    assert f"would come from {package.resolve()}, not from {source}" in refused.stderr
    named = _collect(installed, tested=package)
    assert named.returncode == pytest.ExitCode.OK, named.stdout + named.stderr
    # The name binds: the sources beside the tests are now the wrong package.
    other = _collect(_ROOT / "src", tested=package)
    assert other.returncode == pytest.ExitCode.USAGE_ERROR, other.stdout + other.stderr


def test_a_session_without_any_package_tests_none(tmp_path: Path) -> None:
    """A contract-only CI lane installs the test tools and not the package.

    ``-S`` leaves the site folder out, and links to all of it but this package put the
    tools back on the path. A test of the package fails there by its own import.
    """
    tools = tmp_path / "tools"
    tools.mkdir()
    for entry in Path(sysconfig.get_path("purelib")).iterdir():
        if "synapse" not in entry.name:
            create_link_or_skip(tools / entry.name, entry)
    contract = _collect(
        tools, interpreter=("-S",), file="tests/test_opencode_compatibility_contract.py"
    )
    assert contract.returncode == pytest.ExitCode.OK, contract.stdout + contract.stderr
    package = _collect(tools, interpreter=("-S",))
    assert package.returncode == pytest.ExitCode.INTERRUPTED, package.stdout + package.stderr
    assert "No module named 'synapse_channel'" in package.stdout
