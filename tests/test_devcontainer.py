# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the development container matches what CI runs
"""Keep ``.devcontainer/devcontainer.json`` reproducible and in step with CI.

The image and every feature are pinned by digest, the image in a Dockerfile that
Dependabot reads: a digest in the configuration itself stood still for 17 months.
The Python minor version is the one the CI lint job uses; Node is the version every
workflow pins; dependencies come from the hash-locked development profile, never from
an open resolve.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def _container() -> dict[str, Any]:
    config: dict[str, Any] = json.loads(
        (ROOT / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8")
    )
    return config


def _image() -> str:
    """Return the one base image that the container's Dockerfile names."""
    assert _container()["build"] == {"dockerfile": "Dockerfile"}
    recipe = (ROOT / ".devcontainer" / "Dockerfile").read_text(encoding="utf-8")
    (image,) = re.findall(r"^FROM (\S+)$", recipe, re.MULTILINE)
    return str(image)


def test_the_image_and_every_feature_are_pinned_by_digest() -> None:
    config = _container()
    assert "image" not in config
    assert re.fullmatch(r"[^@\s]+@sha256:[0-9a-f]{64}", _image())
    assert config["features"]
    for feature in config["features"]:
        assert re.fullmatch(r"[^@\s]+@sha256:[0-9a-f]{64}", feature), feature


def test_python_is_the_minor_version_of_the_ci_lint_job() -> None:
    lint = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8").split("\n  lint:\n", 1)[1]
    ci_python = re.search(r'python-version: "(\d+\.\d+)"', lint)
    assert ci_python is not None
    image_python = re.search(r"/python:\d+\.\d+\.\d+-(\d+\.\d+)-", _image())
    assert image_python is not None
    assert image_python.group(1) == ci_python.group(1)


def test_dependabot_reads_the_folder_of_every_dockerfile() -> None:
    """An image outside these folders gets no update and no word about it."""
    config = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    (docker,) = [one for one in config["updates"] if one["package-ecosystem"] == "docker"]
    tracked = subprocess.run(
        ["git", "ls-files", "--", "Dockerfile", "**/Dockerfile"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    folders = {f"/{Path(name).parent}".removesuffix("/.") or "/" for name in tracked.stdout.split()}
    assert set(docker["directories"]) == folders


def test_node_is_the_version_every_workflow_pins() -> None:
    pins = {
        match.group(1)
        for workflow in WORKFLOWS.glob("*.yml")
        for match in re.finditer(r'node-version: "([0-9.]+)"', workflow.read_text("utf-8"))
    }
    (node,) = [
        options["version"]
        for feature, options in _container()["features"].items()
        if feature.startswith("ghcr.io/devcontainers/features/node@")
    ]
    assert pins == {node}


def test_dependencies_come_from_the_hash_locked_development_profile() -> None:
    command = _container()["postCreateCommand"]
    assert (
        "python -m pip install --require-hashes -r .github/requirements/requirements-dev.txt"
        in command
    )
    assert "python -m pip install --no-deps -e ." in command
    assert command.count("pip install") == 2


def test_the_installed_commands_are_on_the_path() -> None:
    """``pip install`` as the image's user puts ``synapse`` in ``~/.local/bin``; that is on PATH."""
    assert _container()["remoteEnv"] == {"PATH": "/home/vscode/.local/bin:${containerEnv:PATH}"}
