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
    limits_of,
    main,
    read_budget,
)

from hang_guard import HANG_GUARD_SECONDS, hang_guard_seconds, read_until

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
    async with asyncio.timeout(6):
        await queue.get()

async def in_thread(event, channel):
    assert await asyncio.to_thread(event.wait, 3)
    await asyncio.to_thread(channel.poll, timeout=4)
    assert channel.poll(8)
"""
"""Four waits for a process and ten for an event."""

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
    async with asyncio.timeout(HANG_GUARD_SECONDS), asyncio.timeout(None):
        await asyncio.sleep(1)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(queue.get(), 1)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(1):
            await queue.get()

async def in_thread(event, process, work):
    await asyncio.to_thread(event.wait, HANG_GUARD_SECONDS)
    assert not await asyncio.to_thread(event.wait, 2)
    await asyncio.to_thread(work, 5)
    await asyncio.to_thread(work.run, 5)
    assert process.poll() is None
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
        ("wait", 3.0),
        ("wait", 4.0),
        ("wait", 5.0),
        ("wait", 6.0),
        ("wait", 7.0),
        ("wait", 8.0),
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

def counts_up(look, clock):
    started = clock.monotonic()
    while clock.monotonic() - started < 10:
        if look():
            return clock.monotonic() - started
    raise AssertionError("nothing came")
"""
    found = [(limit.kind, limit.seconds) for limit in limits_in(_written(tmp_path, text))]
    assert sorted(found) == [("loop", 3.0), ("loop", 5.0), ("loop", 8.0), ("loop", 10.0)]


def test_an_assertion_that_something_was_quick_is_counted(tmp_path: Path) -> None:
    """The names of the measured time, both spellings of the comparison and a chain of them."""
    source = """
import asyncio, time
QUICK = 0.35

def direct(work):
    started = time.monotonic()
    work()
    assert time.monotonic() - started < 5.0
    assert time.perf_counter() - started <= QUICK

def named(work):
    began = time.perf_counter()
    work()
    ended = time.perf_counter()
    elapsed = ended - began
    assert 0.1 <= elapsed < 2, "too slow"
    assert ended - began < 3

async def in_a_loop(work):
    loop = asyncio.get_running_loop()
    began = loop.time()
    assert work() and loop.time() - began < 4
"""
    found = [(limit.kind, limit.seconds) for limit in limits_in(_written(tmp_path, source))]
    assert sorted(found) == [("elapsed", seconds) for seconds in (0.35, 2.0, 3.0, 4.0, 5.0)]


def test_a_measured_time_with_another_meaning_is_left_out(tmp_path: Path) -> None:
    """The guard, a lower bound, processor time, the wall clock and other numbers."""
    source = """
import time
from hang_guard import HANG_GUARD_SECONDS

def left_out(work, count, sizes):
    started = time.monotonic()
    work()
    spent = time.monotonic() - started
    assert spent < HANG_GUARD_SECONDS
    assert spent < 60
    assert spent > 5.0
    assert spent >= 0.2
    used = time.thread_time() - count
    assert used < 5
    assert time.process_time() - count < 5
    assert time.time() - count < 5
    assert count < 5
    assert count - sizes < 5
    assert started + 1 < 5
    if spent < 5:
        work()
"""
    assert list(limits_in(_written(tmp_path, source))) == []


def test_a_loop_that_counts_its_pauses_is_counted_however_short_it_is(tmp_path: Path) -> None:
    text = """
PAUSE = 0.5

async def test_a(hub, asyncio):
    for _ in range(20):
        if hub.ready:
            break
        await asyncio.sleep(0.01)
    for _ in range(6):
        await asyncio.sleep(PAUSE)
        if hub.ready:
            return

def look(pane, time):
    for _ in range(200):
        if pane.text:
            return pane.text
        time.sleep(0.25)
"""
    found = [(limit.kind, limit.seconds) for limit in limits_in(_written(tmp_path, text))]
    assert found == [("pauses", 0.2), ("pauses", 3.0), ("pauses", 50.0)]


def test_a_loop_that_does_not_wait_for_something_counts_no_pauses(tmp_path: Path) -> None:
    """Turns of the event loop, a fixed rhythm, a number that is given and a guard are no limit."""
    text = """
async def test_a(hub, asyncio, rounds):
    for _ in range(50):
        if hub.ready:
            break
        await asyncio.sleep(0)
    for _ in range(3):
        await hub.send("tick")
        await asyncio.sleep(0.5)
    for _ in range(rounds):
        if hub.ready:
            break
        await asyncio.sleep(0.5)
    for _ in range(120):
        if hub.ready:
            break
        await asyncio.sleep(0.5)
    for name in hub.names:
        if hub.ready:
            break
        await asyncio.sleep(0.5)
    for _ in range(1, 9):
        async def answer():
            return True
        await asyncio.sleep(0.5)
        await hub.send(answer)
"""
    assert list(limits_in(_written(tmp_path, text))) == []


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
    while time.monotonic() - earlier < 4:
        seen.append(look())
    while time.monotonic() - earlier < HANG_GUARD_SECONDS:
        if look():
            break
    while time.monotonic() - earlier > 4:
        if look():
            break
    while len(seen) - 5 < 4:
        if look():
            break
"""
    assert list(limits_in(_written(tmp_path, text))) == []


HELPERS = """
import asyncio
import time

SHORT = 4

def until(check, *, seconds: float = 5.0):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline

async def answer(sock, /, kind, limit=20, timeout=SHORT):
    return await asyncio.wait_for(sock.recv(limit), timeout)

def positional(process, patience):
    process.wait(patience)

class Recorder:
    def seen(self, thread, within=6):
        thread.join(within)

def sleeps(clock, seconds=7, count=8, long=60, poll=0.1):
    clock.sleep(seconds)
    clock.wait(timeout=long)
    clock.wait(timeout=poll)
    clock.wait(timeout=count + 1)

def opens(connect, patience=3, tries=2):
    connect("hub", ready_timeout=patience, retries=tries)

def test_calls(check, sock, process, sleeper):
    until(check, seconds=9)
    until(check)
    positional(process, 11)
    answer(sock, "kind", 12, 13)
    answer(sock, "kind", limit=14)
    sleeps(process, 15)
    sleeper.until(check, seconds=16)
    assert not until(check, seconds=17)
"""


def test_a_limit_stated_for_a_waiting_function_of_the_tests_is_counted(tmp_path: Path) -> None:
    """Its default and what a test hands to it count; a number that ends in no wait does not."""
    found = [(limit.kind, limit.seconds) for limit in limits_in(_written(tmp_path, HELPERS))]
    assert sorted(found) == [("helper", second) for second in (3.0, 4.0, 5.0, 6.0, 9.0, 11.0, 13.0)]


def test_a_limit_for_an_imported_waiting_function_is_counted_too(tmp_path: Path) -> None:
    """The functions of a shared module are known by the name of the module."""
    text = """
from kit.waits import other, until, until as soon

def test_calls(check):
    until(check, seconds=3)
    soon(check, seconds=4)
    other(check, seconds=5)
"""
    path = _written(tmp_path, text, "[ceilings]\nhelper = 3\n")
    (path.parent / "kit").mkdir()
    (path.parent / "kit" / "waits.py").write_text(HELPERS, encoding="utf-8")
    assert list(limits_in(path)) == []
    counted = [limit.seconds for limit in limits_of(tmp_path) if limit.path == path]
    assert counted == [3.0, 4.0]


def test_a_limit_that_any_other_call_takes_by_its_name_is_counted(tmp_path: Path) -> None:
    """A client, a socket or the package waits too; data, polls and expected expiries do not."""
    text = """
import subprocess
import pytest
from hang_guard import HANG_GUARD_SECONDS
OPEN = 6

def until(check, timeout):
    check.wait(timeout)

def test_calls(client, connect, check, limit):
    client.get("/", timeout=2)
    connect("hub", open_timeout=OPEN, read_timeout=7.5)
    connect(
        "hub",
        ready_timeout=8,
    )
    until(check, timeout=9)
    client.get("/", timeout=HANG_GUARD_SECONDS)
    client.get("/", timeout=limit)
    client.get("/", timeout=0.2)
    client.get("/", timeout=60)
    client.get("/", timeout_ms=5, seconds=5, **{"timeout": 5})
    client.get("/", read_timeout_seconds=4)
    raise subprocess.TimeoutExpired("x", timeout=5)
    with pytest.raises(TimeoutError):
        client.get("/", timeout=3)
    assert connect("hub", timeout=3) is None
"""
    found = [
        (limit.kind, limit.line, limit.seconds) for limit in limits_in(_written(tmp_path, text))
    ]
    assert found == [
        ("helper", 17, 9.0),
        ("keyword", 11, 2.0),
        ("keyword", 12, 6.0),
        ("keyword", 12, 7.5),
        ("keyword", 15, 8.0),
        ("keyword", 23, 4.0),
    ]


def test_a_missed_wait_that_raises_an_error_is_counted(tmp_path: Path) -> None:
    """Such a wait must succeed; one that the test only looks at may expire."""
    text = """
async def test_calls(event, agent, stop):
    if not event.wait(2):
        raise AssertionError("the peer did not start")
    if not event.wait(timeout=3):
        stop.set()
        raise AssertionError("the peer did not start")
    if not await agent.wait_until_ready(4):
        return
    if not event.wait(5):
        stop.set()
    assert await agent.wait_until_ready(6)
    assert not await agent.wait_until_ready(7)
"""
    found = [limit.seconds for limit in limits_in(_written(tmp_path, text))]
    assert sorted(found) == [2.0, 3.0, 6.0]


def test_a_wait_whose_result_must_be_zero_is_counted(tmp_path: Path) -> None:
    """Zero is the exit code of a process that ended well, not the sign of a missed wait."""
    text = """
async def test_calls(process, child, event, asyncio):
    assert process.wait(timeout=2) == 0
    assert await asyncio.wait_for(child.wait(), 3) == 0
    assert 0 == process.wait(timeout=4)
    assert event.wait(timeout=5) is False
    assert event.wait(timeout=6) == False
    assert connect("hub", timeout=7) is None
    assert connect("hub", timeout=8) == 0
"""
    found = [limit.seconds for limit in limits_in(_written(tmp_path, text))]
    assert sorted(found) == [2.0, 3.0, 4.0, 8.0]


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
        (
            "[ceilings]\nsleep = 1\n",
            "'sleep' is not one of process, wait, loop, elapsed, pauses, helper, keyword, client",
        ),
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
    file = _written(tmp_path, COUNTED, "[ceilings]\nprocess = 4\nwait = 10\n")
    root = ["--root", str(tmp_path)]
    assert main(root) == 0
    assert capsys.readouterr().out == (
        "test time limits: 14 fixed limits left, every ceiling held\n"
    )
    assert main([*root, "--list", "process"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "tests/deep/test_one.py:8: 10 s"
    (tmp_path / BUDGET).write_text("[ceilings]\nprocess = 4\n", encoding="utf-8")
    assert main(root) == 1
    assert "wait: 10 fixed limits exceed the ceiling of 0" in capsys.readouterr().err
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
    assert done.returncode == 0, done.stderr


def test_the_guard_grows_with_the_load_of_the_host_and_never_shrinks() -> None:
    assert hang_guard_seconds(0.0, 8) == 60.0
    assert hang_guard_seconds(8.0, 8) == 60.0
    assert hang_guard_seconds(24.0, 8) == 180.0
    assert hang_guard_seconds(3.0, 0) == 180.0
    assert 60.0 <= HANG_GUARD_SECONDS <= 240.0


def test_the_guard_stays_below_the_longest_limit_that_the_commands_accept() -> None:
    assert hang_guard_seconds(32.0, 8) == 240.0
    assert hang_guard_seconds(800.0, 8) == 240.0


def test_an_incomplete_answer_is_read_again() -> None:
    """The first answer that holds is returned, and nothing is read after it."""
    answers = iter(["partial", "partial", "complete", "too late"])
    assert read_until(lambda: next(answers), lambda answer: answer == "complete") == "complete"
    assert next(answers) == "too late"
