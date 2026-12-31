# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — smoke tests that keep the runnable examples honest

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

from hang_guard import HANG_GUARD_SECONDS

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def _load(name: str) -> ModuleType:
    """Load an example module by file path (the examples are not a package)."""
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_coordination_demo_drives_the_full_plane() -> None:
    demo = _load("coordination_demo")
    result = await demo.run_demo()
    assert result.completed is True
    assert result.guard_before_handoff.allowed is False
    assert result.guard_after_handoff.allowed is True
    assert result.receipt["epistemic_status"] == "supported"
    assert any("CONFLICT REFUSED" in line for line in result.narration)
    assert any("HANDOFF" in line for line in result.narration)


async def test_llm_team_demo_offline_reply() -> None:
    demo = _load("llm_team_demo")
    reply = await demo.run_demo(provider="rule")
    assert reply == "message received via Synapse. I am active on-channel."


async def test_coding_agents_demo_prevents_collisions() -> None:
    demo = _load("coding_agents_demo")
    log = await demo.run_demo()
    # One agent holds a file scope; the other's overlapping claim is refused,
    # a disjoint claim is granted, a direct message arrives, and the lease is freed.
    assert any("claimed src/app/api.py" in line for line in log)
    assert any("refused" in line for line in log)
    assert any("disjoint scope, granted" in line for line in log)
    assert any("test-dev received:" in line for line in log)
    assert any("released" in line for line in log)


def test_four_steps_refuses_what_it_says_and_shows_both_limits() -> None:
    done = subprocess.run(
        [sys.executable, str(EXAMPLES / "four_steps.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    answers = [
        line
        for line in done.stdout.splitlines()
        if line.startswith(("approval gate: ", "recorded", "disclosed event", "event range"))
    ]
    assert answers == [
        "recorded",
        "approval gate: reviewed by nobody but its author",
        "recorded",
        "approval gate: the approver is an author of the subject",
        "recorded",
        "approval gate: no verdict recorded",
        "recorded",
        "recorded",
        "disclosed event leaf hash mismatch",
        "event range contains sequence gaps",
    ]
    assert done.stdout.count('"ok": true') == 2
    assert done.stdout.endswith("success: four steps completed\n")


def test_four_steps_notes_every_answer_that_differs(tmp_path: Path) -> None:
    demo = _load("four_steps").FourSteps(tmp_path)
    demo.run("--version", expect=0, answer="synapse")
    assert demo.different == []
    demo.run("--version", expect=1, answer="synapse")
    demo.run("--version", expect=0, answer="another answer")
    assert [line.split(",")[0] for line in demo.different] == ["--version: exit status 0"] * 2
