# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests of the check on fixed time limits in tests
"""The check counts exactly the waits that end a sound test on a busy host."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from tools.check_test_time_limits import (
    BUDGET,
    ROOT,
    TimeLimitError,
    judge,
    limits_in,
    main,
    read_budget,
)

from hang_guard import HANG_GUARD_SECONDS, hang_guard_seconds

COUNTED = """
import asyncio, subprocess
SHORT = 5.0
LIMIT: int = 7
A = B = 9

def run(thread, event, process, future):
    subprocess.run(["x"], timeout=10)
    subprocess.check_output(["x"], timeout=SHORT)
    process.communicate(timeout=3)
    process.communicate(None, 4)
    process.wait(timeout=LIMIT)
    thread.join(2)
    future.result(B)
    if event.wait(5):
        pass

async def wait(queue, tasks):
    assert await asyncio.wait_for(queue.get(), 2) == 1
    await asyncio.wait(tasks, timeout=2)
"""
"""Four waits for a process and six for an event."""

LEFT_OUT = """
import asyncio, contextlib, subprocess
import pytest
from hang_guard import HANG_GUARD_SECONDS
NAME = "text"

def passes(thread, event, process, words, path, run, limit):
    subprocess.run(["x"], timeout=HANG_GUARD_SECONDS)
    subprocess.run(["x"], timeout=60)
    subprocess.run(["x"])
    subprocess.Popen(["x"])
    run(["x"], timeout=5)
    event.wait(0.5)
    event.wait(True)
    thread.join()
    ", ".join(words)
    process.wait(timeout=limit)
    process.wait(timeout=NAME)
    path.exists(5)
    assert not event.wait(5)
    assert event.wait(timeout=5) is False
    with pytest.raises(subprocess.TimeoutExpired):
        process.wait(timeout=2)
    with contextlib.suppress(TimeoutError):
        event.wait(3)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()

async def expires(queue):
    async with asyncio.timeout(5):
        await asyncio.sleep(1)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(queue.get(), 1)
"""
"""Guarded waits, long ones, polls and waits that the test expects to expire."""


def _written(tmp_path: Path, text: str, budget: str | None = None) -> Path:
    """Write a project with one test file and, when given, a budget; return the test file."""
    file = tmp_path / "tests" / "deep" / "test_one.py"
    file.parent.mkdir(parents=True)
    file.write_text(text, encoding="utf-8")
    if budget is not None:
        (tmp_path / "tools").mkdir()
        (tmp_path / BUDGET).write_text(budget, encoding="utf-8")
    return file


def test_every_wait_for_a_sound_result_with_its_own_number_is_counted(tmp_path: Path) -> None:
    found = [(limit.kind, limit.seconds) for limit in limits_in(_written(tmp_path, COUNTED))]
    assert sorted(found) == [
        ("process", 3.0),
        ("process", 4.0),
        ("process", 5.0),
        ("process", 10.0),
        ("wait", 2.0),
        ("wait", 2.0),
        ("wait", 2.0),
        ("wait", 5.0),
        ("wait", 7.0),
        ("wait", 9.0),
    ]


def test_guarded_long_and_expected_expiries_are_left_out(tmp_path: Path) -> None:
    assert list(limits_in(_written(tmp_path, LEFT_OUT))) == []


def test_a_loop_that_looks_again_until_its_own_deadline_is_counted(tmp_path: Path) -> None:
    text = """
import asyncio, time
LIMIT = 8

def polls(ready, look):
    deadline = time.monotonic() + 5
    while not ready():
        assert time.monotonic() < deadline
    end = time.perf_counter() + LIMIT
    while time.perf_counter() < end:
        if look():
            break

async def waits(hub):
    until = asyncio.get_running_loop().time() + 3.0
    while hub.busy and asyncio.get_running_loop().time() < until:
        await asyncio.sleep(0.01)
"""
    found = [(limit.kind, limit.seconds) for limit in limits_in(_written(tmp_path, text))]
    assert sorted(found) == [("loop", 3.0), ("loop", 5.0), ("loop", 8.0)]


def test_a_watch_a_wall_clock_and_an_unused_deadline_are_no_waiting_loops(tmp_path: Path) -> None:
    text = """
import time
from hang_guard import HANG_GUARD_SECONDS

def watches(seen, look, request, store):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        seen.append(look())
    request["deadline"] = time.time() + 2
    expiry = time.time() + 2
    while store.open(expiry):
        pass
    unused = time.monotonic() + 4
    while look():
        pass
    guarded = time.monotonic() + HANG_GUARD_SECONDS
    while not look():
        assert time.monotonic() < guarded
    short = time.monotonic() + 0.5
    while not look():
        assert time.monotonic() < short
    earlier = time.monotonic() - 5
    while not look():
        assert time.monotonic() > earlier
"""
    assert list(limits_in(_written(tmp_path, text))) == []


def test_a_handler_that_follows_the_wait_or_catches_something_else_excuses_nothing(
    tmp_path: Path,
) -> None:
    text = """
def f(process):
    try:
        process.start()
    except TimeoutError:
        process.wait(timeout=2)
    try:
        process.wait(timeout=3)
    except ValueError:
        pass
    try:
        process.wait(timeout=4)
    except:
        pass
    if not process.running:
        process.wait(timeout=5)
"""
    found = [limit.seconds for limit in limits_in(_written(tmp_path, text))]
    assert sorted(found) == [2.0, 3.0, 4.0, 5.0]


def test_the_ceiling_must_equal_the_count_in_both_directions() -> None:
    assert judge({"process": 2}, {"process": 2}) == []
    (above,) = judge({"wait": 3}, {"wait": 2})
    assert "3 fixed limits exceed the ceiling of 2" in above and "--list wait" in above
    assert judge({"process": 1}, {"process": 2, "wait": 1}) == [
        "process: 1 fixed limits, below the ceiling of 2: lower its ceiling to 1",
        "wait: 0 fixed limits, below the ceiling of 1: remove its ceiling",
    ]


@pytest.mark.parametrize(
    ("budget", "reason"),
    [
        ("[ceilings", "cannot read"),
        ("[other]\n", "no [ceilings] table"),
        ("[ceilings]\nsleep = 1\n", "'sleep' is not one of process, wait, loop, client"),
        ("[ceilings]\nwait = 0\n", "wait must have a positive integer ceiling"),
        ("[ceilings]\nwait = true\n", "wait must have a positive integer ceiling"),
    ],
)
def test_an_unusable_budget_is_refused_with_its_reason(
    tmp_path: Path, budget: str, reason: str
) -> None:
    _written(tmp_path, "", budget)
    with pytest.raises(TimeLimitError) as refused:
        read_budget(tmp_path / BUDGET)
    assert reason in str(refused.value)


def test_the_command_passes_fails_lists_and_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = _written(tmp_path, COUNTED, "[ceilings]\nprocess = 4\nwait = 6\n")
    root = ["--root", str(tmp_path)]
    assert main(root) == 0
    assert capsys.readouterr().out == (
        "test time limits: 10 fixed limits left, every ceiling held\n"
    )
    assert main([*root, "--list", "process"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "tests/deep/test_one.py:8: 10 s"
    (tmp_path / BUDGET).write_text("[ceilings]\nprocess = 4\n", encoding="utf-8")
    assert main(root) == 1
    assert "wait: 6 fixed limits exceed the ceiling of 0" in capsys.readouterr().err
    file.write_text("def broken(:\n", encoding="utf-8")
    assert main(root) == 2
    assert "cannot parse" in capsys.readouterr().err


def test_the_waits_of_the_client_tests_are_counted_where_the_tests_are(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _written(tmp_path, "", "[ceilings]\nclient = 6\n")
    written = {
        "editor/test/deep/hub.cts": (
            "const until = Date.now() + 8_000;\n"
            "  }, 5_000);\n"
            "spawnSync(python, { timeout: 5000 });\n"
            "const guarded = Date.now() + HANG_GUARD_MS;\n"
            "await until(ready, { timeout: 60_000, poll: 0 }); }, 30);\n"
            "connect({ readyTimeoutMs: 1000 });\n"
        ),
        "web/e2e/page.ts": "expect(row).toBeVisible({ timeout: 10_000 });\n",
        "web/vitest.config.ts": "  testTimeout: 30_000, hookTimeout: 30_000,\n",
        "web/node_modules/other/test/one.ts": "const until = Date.now() + 5000;\n",
        "web/src/feed.ts": "const until = Date.now() + 5000;\n",
        "web/test/shot.png": "Date.now() + 5000",
    }
    for name, text in written.items():
        file = tmp_path / "clients" / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    root = ["--root", str(tmp_path)]
    assert main(root) == 0
    capsys.readouterr()
    assert main([*root, "--list", "client"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "clients/editor/test/deep/hub.cts:1: 8 s",
        "clients/editor/test/deep/hub.cts:2: 5 s",
        "clients/editor/test/deep/hub.cts:3: 5 s",
        "clients/web/e2e/page.ts:1: 10 s",
        "clients/web/vitest.config.ts:1: 30 s",
        "clients/web/vitest.config.ts:1: 30 s",
    ]
    (tmp_path / BUDGET).write_text("[ceilings]\nclient = 5\n", encoding="utf-8")
    assert main(root) == 1
    assert "use HANG_GUARD_MS of clients/cockpit/test/hostTime.ts" in capsys.readouterr().err
    (tmp_path / "clients/web/e2e/page.ts").write_bytes(b"\xff\xfe\x00")
    assert main(root) == 2
    assert "cannot read" in capsys.readouterr().err


def test_the_repository_holds_its_own_ceilings() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "tools.check_test_time_limits"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )
    assert (done.returncode, done.stderr) == (0, "")


def test_the_guard_grows_with_the_load_of_the_host_and_never_shrinks() -> None:
    assert hang_guard_seconds(0.0, 8) == 60.0
    assert hang_guard_seconds(8.0, 8) == 60.0
    assert hang_guard_seconds(24.0, 8) == 180.0
    assert hang_guard_seconds(3.0, 0) == 180.0
    assert HANG_GUARD_SECONDS >= 60.0
