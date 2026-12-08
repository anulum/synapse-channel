# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the ClusterFuzzLite setup builds the real harness from pinned inputs
"""Keep the ClusterFuzzLite project, build image and workflow pinned and wired.

The build image is pinned by digest, the build script compiles the protocol
decoder harness from ``src/``, and the workflow runs the pinned ClusterFuzzLite
actions behind the egress audit: code-change fuzzing on a pull request and batch
fuzzing every week, with read-only permissions.
"""

from __future__ import annotations

import re
import stat
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CFLITE = ROOT / ".clusterfuzzlite"
WORKFLOW = ROOT / ".github" / "workflows" / "clusterfuzzlite.yml"
ACTION = re.compile(
    r"google/clusterfuzzlite/actions/(build_fuzzers|run_fuzzers)@([0-9a-f]{40}) # v1"
)


def test_the_project_is_python_and_the_build_image_is_pinned_by_digest() -> None:
    project = yaml.safe_load((CFLITE / "project.yaml").read_text(encoding="utf-8"))
    assert project == {"language": "python"}
    dockerfile = (CFLITE / "Dockerfile").read_text(encoding="utf-8")
    (base,) = re.findall(r"^FROM (\S+)$", dockerfile, re.MULTILINE)
    assert re.fullmatch(r"gcr\.io/oss-fuzz-base/base-builder-python@sha256:[0-9a-f]{64}", base)


def test_the_build_compiles_the_decoder_harness_from_src() -> None:
    script = CFLITE / "build.sh"
    commands = [
        line
        for line in script.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]
    assert commands == [
        "compile_python_fuzzer tools/fuzz_protocol_decode.py --paths=src --hidden-import=atheris"
    ]
    assert script.stat().st_mode & stat.S_IXUSR
    assert (ROOT / "tools" / "fuzz_protocol_decode.py").is_file()


def test_the_workflow_runs_pinned_actions_with_read_only_permissions() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    assert workflow["permissions"] == {"contents": "read"}
    triggers = workflow[True]
    assert set(triggers) == {"pull_request", "schedule", "workflow_dispatch"}
    steps = workflow["jobs"]["fuzz"]["steps"]
    assert steps[0]["uses"].startswith("step-security/harden-runner@")
    pins = ACTION.findall(text)
    assert [name for name, _ in pins] == ["build_fuzzers", "run_fuzzers"]
    assert len({sha for _, sha in pins}) == 1
    build, run = steps[1]["with"], steps[2]["with"]
    assert build["language"] == "python"
    assert build["sanitizer"] == run["sanitizer"] == "address"
    on_pull_request = "github.event_name == 'pull_request'"
    assert run["mode"] == "${{ " + on_pull_request + " && 'code-change' || 'batch' }}"
    assert run["fuzz-seconds"] == "${{ " + on_pull_request + " && 300 || 1800 }}"
    assert run["output-sarif"] is False
