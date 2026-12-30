# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — pi RPC child ownership tests
"""Exercise the real subprocess boundary and refusal paths without a paid host."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import until
from synapse_channel.participants import pi_process
from synapse_channel.participants.pi_process import PiRpcProcess
from synapse_channel.participants.pi_rpc import PiRpcError

_RESPONDER = r"""
import json,sys
for row in sys.stdin.buffer:
    request=json.loads(row)
    print(json.dumps({'type':'response','id':request['id'],
                      'command':request['type'],'success':True}),flush=True)
    if request['type']=='prompt':
        print(json.dumps({'type':'message_end','message':{'role':'assistant',
            'stopReason':'stop','content':[{'type':'text','text':'settled answer'}],
            'usage':{'input':4,'output':2,'cost':{'total':0}}}}),flush=True)
        print(json.dumps({'type':'turn_end','message':{},'toolResults':[]}),flush=True)
        print(json.dumps({'type':'agent_end','messages':[],'willRetry':False}),flush=True)
"""

_FOLLOW_UP_RESPONDER = r"""
import json,sys
for row in sys.stdin.buffer:
    request=json.loads(row)
    kind=request['type']
    print(json.dumps({'type':'response','id':request['id'],
                      'command':kind,'success':True}),flush=True)
    if kind in ('prompt','follow_up'):
        print(json.dumps({'type':'message_end','message':{'role':'assistant',
            'stopReason':'aborted' if kind=='abort' else 'stop',
            'content':[{'type':'text','text':kind}],
            'usage':{'input':4,'output':2,'cost':{'total':0}}}}),flush=True)
        print(json.dumps({'type':'turn_end','message':{},'toolResults':[]}),flush=True)
    if kind=='follow_up':
        print(json.dumps({'type':'agent_end','messages':[],'willRetry':False}),flush=True)
"""

_TOOL_RESPONDER = r"""
import json,sys
for row in sys.stdin.buffer:
    request=json.loads(row)
    print(json.dumps({'type':'response','id':request['id'],
                      'command':request['type'],'success':True}),flush=True)
    if request['type']=='prompt':
        for reason,text,results in (
            ('toolUse','','blocked'),('stop','write was refused',None)):
            print(json.dumps({'type':'message_end','message':{'role':'assistant',
                'stopReason':reason,'content':[{'type':'text','text':text}],
                'usage':{'input':4,'output':2,'cost':{'total':0}}}}),flush=True)
            print(json.dumps({'type':'turn_end','message':{},
                'toolResults':[{'isError':True}] if results else []}),flush=True)
        print(json.dumps({'type':'agent_end','messages':[],'willRetry':False}),flush=True)
        print(json.dumps({'type':'agent_settled'}),flush=True)
"""


def _is_over(pid: int) -> bool:
    """Return whether the process is gone or only waits to be collected."""
    try:
        return "State:\tZ" in Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):
        return True


async def test_real_child_receipt_is_separate_from_settled_turn(tmp_path: Path) -> None:
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", _RESPONDER],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    ) as child:
        receipt = await child.command("prompt", message="A read-only question")
        assert receipt["success"] is True
        result = await child.next_turn()
        assert result.answer == "settled answer"
        assert result.is_error is False
        assert (result.input_tokens, result.output_tokens, result.cost_usd) == (4, 2, 0)


async def test_events_that_settle_nothing_leave_the_turn_as_it_is(tmp_path: Path) -> None:
    """The host also reports the start of a turn and each piece of the answer."""
    talkative = _RESPONDER.replace(
        "    if request['type']=='prompt':\n",
        "    if request['type']=='prompt':\n"
        "        for kind in ('agent_start','turn_start','message_start','message_update'):\n"
        "            print(json.dumps({'type':kind}),flush=True)\n",
    )
    assert talkative != _RESPONDER
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", talkative],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    ) as child:
        await child.command("prompt", message="A read-only question")
        result = await child.next_turn()
    assert (result.answer, result.is_error) == ("settled answer", False)
    assert (result.input_tokens, result.output_tokens) == (4, 2)


async def test_follow_up_settles_each_turn_before_agent_end(tmp_path: Path) -> None:
    """A queued follow-up has its own turn_end before the session-level agent_end."""
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", _FOLLOW_UP_RESPONDER],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    ) as child:
        await child.command("prompt", message="First")
        await child.command("follow_up", message="Second")
        first = await child.next_turn()
        second = await child.next_turn()
        assert (first.answer, second.answer) == ("prompt", "follow_up")
        assert not first.is_error and not second.is_error


async def test_full_run_waits_past_tool_turn_and_marks_refusal(tmp_path: Path) -> None:
    """Tool failure remains visible after a later assistant answer settles."""
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", _TOOL_RESPONDER],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    ) as child:
        await child.command("prompt", message="Try a file write")
        result = await child.next_settled()
        assert result.answer == "write was refused"
        assert result.is_error
        assert result.tool_error
        assert result.input_tokens == 8


async def test_reserved_rpc_fields_cannot_replace_correlation(tmp_path: Path) -> None:
    """Caller-supplied IDs cannot override the generated response correlation ID."""
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", _RESPONDER],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    ) as child:
        with pytest.raises(PiRpcError, match="reserved"):
            await child.command("prompt", id="forged")


async def test_wrong_child_response_id_fails_closed(tmp_path: Path) -> None:
    wrong = (
        "import json,sys; json.loads(sys.stdin.readline()); "
        "print(json.dumps({'type':'response','id':'wrong','command':'prompt','success':True}),"
        "flush=True); sys.stdin.read()"
    )
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", wrong],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    ) as child:
        with pytest.raises(PiRpcError, match="unknown response id"):
            await child.command("prompt", message="A question")


async def test_exited_child_cannot_leave_command_waiting(tmp_path: Path) -> None:
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", "import sys;sys.stdin.readline()"],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    ) as child:
        with pytest.raises(PiRpcError, match="exited before session close"):
            await child.command("prompt", message="A question")


def test_process_configuration_rejects_invalid_argv_and_timeout(tmp_path: Path) -> None:
    """A missing executable or unbounded timeout cannot create a child."""
    with pytest.raises(ValueError, match="argv"):
        PiRpcProcess([], cwd=tmp_path, environment=os.environ)
    with pytest.raises(ValueError, match="timeout"):
        PiRpcProcess([sys.executable], cwd=tmp_path, environment=os.environ, timeout=float("nan"))


async def test_command_limits_and_refused_receipt(tmp_path: Path) -> None:
    """Oversized input and an explicit host refusal never become accepted work."""
    child = PiRpcProcess([sys.executable], cwd=tmp_path, environment=os.environ)
    with pytest.raises(PiRpcError, match="unavailable"):
        await child.command("prompt", message="test")

    responder = r"""
import json,sys
for row in sys.stdin.buffer:
    request=json.loads(row)
    print(json.dumps({'type':'response','id':request['id'],
                      'command':request['type'],'success':False}),flush=True)
"""
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", responder],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    ) as running:
        with pytest.raises(PiRpcError, match="byte limit"):
            await running.command("prompt", message="x" * 70_000)
        with pytest.raises(PiRpcError, match="reserved"):
            await running.command("", message="test")
        with pytest.raises(PiRpcError, match="refused"):
            await running.command("prompt", message="test")


async def _await_responder_start(marker: Path) -> None:
    """Separate Python startup from the deadlines for RPC and descendant creation."""
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        while not marker.exists():
            await asyncio.sleep(0.01)


async def test_close_kills_descendant_after_rpc_leader_exits(tmp_path: Path) -> None:
    """An exited pi leader cannot strand a process in its owned process group."""
    pid_file = tmp_path / "descendant.pid"
    ready = tmp_path / "parent-ready"
    parent = r"""
import os,subprocess,sys
open(sys.argv[2], "x").close()
child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'],
    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
pending=sys.argv[1]+'.pending'
with open(pending,'w',encoding='ascii') as target:target.write(str(child.pid))
os.replace(pending,sys.argv[1])
"""
    running = PiRpcProcess(
        [sys.executable, "-u", "-c", parent, str(pid_file), str(ready)],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    )
    await running.start()
    try:
        await _await_responder_start(ready)
        await until(pid_file.exists)
        assert pid_file.exists()
        descendant = int(pid_file.read_text(encoding="ascii"))
        await asyncio.sleep(0.1)
        await running.close()
        await until(lambda: _is_over(descendant))
    finally:
        await running.close()
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text(encoding="ascii")), signal.SIGKILL)
            except ProcessLookupError:
                pass


async def test_receipt_timeout_closes_unresponsive_child(tmp_path: Path) -> None:
    """No command receipt means the owned host cannot remain alive indefinitely."""
    sleeper = "import sys,time;sys.stdin.readline();time.sleep(30)"
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", sleeper],
        cwd=tmp_path,
        environment=os.environ,
        timeout=0.5,
    ) as child:
        with pytest.raises(PiRpcError, match="response timed out"):
            await child.command("prompt", message="Question")
        with pytest.raises(PiRpcError, match="unavailable"):
            await child.command("get_state")


async def test_missing_settlement_times_out_and_closes_child(tmp_path: Path) -> None:
    """An accepted prompt without agent_settled is an error, not an answer."""
    ready = tmp_path / "responder-ready"
    responder = r"""
import json,sys,time
open(sys.argv[1], "x").close()
request=json.loads(sys.stdin.readline())
print(json.dumps({'type':'response','id':request['id'],
                  'command':request['type'],'success':True}),flush=True)
time.sleep(30)
"""
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", responder, str(ready)],
        cwd=tmp_path,
        environment=os.environ,
        timeout=0.5,
    ) as child:
        await _await_responder_start(ready)
        await child.command("prompt", message="Question")
        with pytest.raises(PiRpcError, match="did not settle"):
            await child.next_settled()


async def test_cancelled_command_reaps_its_owned_child(tmp_path: Path) -> None:
    """Caller cancellation cannot leave a pending pi process behind."""
    sleeper = "import sys,time;sys.stdin.readline();time.sleep(30)"
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", sleeper],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    ) as child:
        pending = asyncio.create_task(child.command("prompt", message="Question"))
        await asyncio.sleep(0.05)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        with pytest.raises(PiRpcError, match="unavailable"):
            await child.command("get_state")


async def test_malformed_settlement_events_are_refused(tmp_path: Path) -> None:
    """The host cannot omit tool outcomes or retry status in a settled run."""
    for broken in (
        "{'type':'turn_end','message':{}}",
        "{'type':'agent_end','messages':[]}",
    ):
        responder = f"""
import json,sys
request=json.loads(sys.stdin.readline())
print(json.dumps({{'type':'response','id':request['id'],
                  'command':request['type'],'success':True}}),flush=True)
print(json.dumps({broken}),flush=True)
sys.stdin.read()
"""
        async with PiRpcProcess(
            [sys.executable, "-u", "-c", responder],
            cwd=tmp_path,
            environment=os.environ,
            timeout=HANG_GUARD_SECONDS,
        ) as child:
            await child.command("prompt", message="Question")
            with pytest.raises(PiRpcError, match="tool results|retry status"):
                await child.next_settled()


async def test_child_starts_once_and_drains_stderr(tmp_path: Path) -> None:
    """Keep an isolated launch context and drain diagnostics before accepting RPC."""
    directory = tmp_path / "pi workspace"
    directory.mkdir()
    noisy = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "assert Path.cwd() == Path(sys.argv[1]).resolve()\n"
        "assert os.environ['PI_OFFLINE'] == '1'\n"
        "sys.stderr.write('x' * 200000)\n" + _RESPONDER
    )
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", noisy, str(directory)],
        cwd=directory,
        environment={**os.environ, "PI_OFFLINE": "1"},
        timeout=HANG_GUARD_SECONDS,
    ) as child:
        with pytest.raises(PiRpcError, match="already started"):
            await child.start()
        await child.command("prompt", message="Question")
        assert (await child.next_turn()).answer == "settled answer"


async def test_child_exit_while_waiting_for_settlement(tmp_path: Path) -> None:
    """A receipt cannot turn a crashed model process into a completed turn."""
    responder = r"""
import json,sys
request=json.loads(sys.stdin.readline())
print(json.dumps({'type':'response','id':request['id'],
                  'command':request['type'],'success':True}),flush=True)
"""
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", responder],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    ) as child:
        await child.command("prompt", message="Question")
        with pytest.raises(PiRpcError, match="exited before session close"):
            await child.next_settled()


async def test_close_escalates_for_child_ignoring_termination(tmp_path: Path) -> None:
    """An uncooperative provider is killed after the bounded graceful shutdown."""
    stubborn = r"""
import json,signal,sys,time
signal.signal(signal.SIGTERM,signal.SIG_IGN)
request=json.loads(sys.stdin.readline())
print(json.dumps({'type':'response','id':request['id'],
                  'command':request['type'],'success':True}),flush=True)
time.sleep(30)
"""
    child = PiRpcProcess(
        [sys.executable, "-u", "-c", stubborn],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    )
    await child.start()
    try:
        await child.command("get_state")
        await asyncio.wait_for(child.close(), timeout=5)
        with pytest.raises(PiRpcError, match="unavailable"):
            await child.command("get_state")
    finally:
        await child.close()


async def test_child_closing_stdin_refuses_new_rpc_command(tmp_path: Path) -> None:
    """A still-running provider with a broken request pipe cannot accept work."""
    marker = tmp_path / "stdin-closed"
    responder = r"""
import json,os,sys,time
request=json.loads(sys.stdin.readline())
print(json.dumps({'type':'response','id':request['id'],
                  'command':request['type'],'success':True}),flush=True)
os.close(0)
open(sys.argv[1],'w',encoding='ascii').close()
time.sleep(30)
"""
    async with PiRpcProcess(
        [sys.executable, "-u", "-c", responder, str(marker)],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    ) as child:
        await child.command("get_state")
        await until(marker.exists)
        assert marker.exists()
        with pytest.raises(PiRpcError, match="could not reach the child"):
            await child.command("prompt", message="Do not run")


async def test_drains_refuse_to_run_before_the_child_starts(tmp_path: Path) -> None:
    """Stdout and stderr drains fail closed until a child pipe exists."""
    child = PiRpcProcess(
        [sys.executable, "-c", "pass"],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    )
    with pytest.raises(PiRpcError, match="stdout is unavailable"):
        await child._read_stdout()
    with pytest.raises(PiRpcError, match="stderr is unavailable"):
        await child._drain_stderr()


async def test_late_responses_do_not_complete_a_finished_request(tmp_path: Path) -> None:
    """Responses that arrive after the waiter finished are ignored, then reading continues."""
    marker, answered = tmp_path / "ready", tmp_path / "answered"
    # The handler stands before the marker does: a child that is stopped in between
    # would end without its late answers, and the test would show nothing.
    # Each cancelled command stops the child, so a second signal can come while the
    # handler still answers the first; every answer has to be given once.
    responder = r"""
import json,signal,sys
requests=[]
def on_term(_signum,_frame):
    signal.signal(signal.SIGTERM,signal.SIG_IGN)
    payload=b''.join(
        (json.dumps({'type':'response','id':request['id'],
                     'command':request['type'],'success':True})+'\n').encode()
        for request in requests
    )
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()
    open(sys.argv[2],'w',encoding='ascii').close()
    raise SystemExit
signal.signal(signal.SIGTERM, on_term)
for _ in range(2):
    requests.append(json.loads(sys.stdin.readline()))
open(sys.argv[1],'w',encoding='ascii').close()
while True:
    signal.pause()
"""
    child = PiRpcProcess(
        [sys.executable, "-u", "-c", responder, str(marker), str(answered)],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    )
    await child.start()
    try:
        first = asyncio.create_task(child.command("prompt", message="one"))
        second = asyncio.create_task(child.command("follow_up", message="two"))
        await until(lambda: marker.exists() and len(child._pending) == 2)
        assert marker.exists()
        assert len(child._pending) == 2
        first.cancel()
        second.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        with pytest.raises(asyncio.CancelledError):
            await second
        with pytest.raises(PiRpcError, match="unavailable"):
            await child.command("get_state")
    finally:
        await child.close()
    assert answered.exists()
    with pytest.raises(PiRpcError, match="exited before session close"):
        await child.next_turn()


async def test_close_reaps_a_leader_that_exits_while_a_descendant_holds_pipes(
    tmp_path: Path,
) -> None:
    """A leader that has already exited is not killed again while its pipes stay open."""
    ready = tmp_path / "ready"
    descendant = tmp_path / "descendant"
    holder = r"""
import os, signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
open(sys.argv[1], "w", encoding="ascii").close()
time.sleep(0.5)
pid = os.fork()
if pid == 0:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    open(sys.argv[2], "w", encoding="ascii").write(str(os.getpid()))
    time.sleep(30)
    os._exit(0)
os._exit(0)
"""
    child = PiRpcProcess(
        [sys.executable, "-u", "-c", holder, str(ready), str(descendant)],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    )
    await child.start()
    process = child._process
    assert process is not None and process.stdin is not None and process.stdout is not None
    try:
        await until(ready.exists)
        assert ready.exists()
        await asyncio.wait_for(child.close(), timeout=6)
        # close() returns only once the pipes are drained and closed, so nothing is
        # left for the collector to find after this test's loop has closed.
        assert process.stdout.at_eof()
        assert process.stdin.is_closing()
        with pytest.raises(PiRpcError, match="unavailable"):
            await child.command("get_state")
    finally:
        await child.close()
        if descendant.exists():
            try:
                os.kill(int(descendant.read_text(encoding="ascii")), signal.SIGKILL)
            except (OSError, ValueError):
                pass


async def test_close_stops_waiting_for_pipes_held_outside_the_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A descendant in its own session survives the group kill; close() still returns."""
    monkeypatch.setattr(pi_process, "_PIPE_DRAIN_SECONDS", 0.2)
    escaped = tmp_path / "escaped"
    holder = r"""
import os, sys, time
pid = os.fork()
if pid == 0:
    os.setsid()
    open(sys.argv[1], "w", encoding="ascii").write(str(os.getpid()))
    time.sleep(30)
    os._exit(0)
time.sleep(30)
"""
    child = PiRpcProcess(
        [sys.executable, "-u", "-c", holder, str(escaped)],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    )
    await child.start()
    reader = child._reader
    process_of_child = child._process
    assert process_of_child is not None
    try:
        await until(lambda: escaped.exists() and escaped.read_text(encoding="ascii") != "")
        assert escaped.read_text(encoding="ascii")
        await asyncio.wait_for(child.close(), timeout=6)
        assert reader is not None and reader.cancelled()
    finally:
        await child.close()
        try:
            os.kill(int(escaped.read_text(encoding="ascii")), signal.SIGKILL)
        except (OSError, ValueError):
            pass
        # Let the pipes the escaped process held reach EOF before this loop closes.
        process = process_of_child
        await until(lambda: process.stdout is None or process.stdout.at_eof())


@pytest.mark.parametrize("program", ["import time\ntime.sleep(30)", "pass"])
async def test_close_without_process_groups_stops_only_the_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, program: str
) -> None:
    """Where groups are unavailable, close() terminates a running child and reaps an exited one."""
    monkeypatch.setattr(pi_process, "_PROCESS_GROUPS", False)
    child = PiRpcProcess(
        [sys.executable, "-u", "-c", program],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    )
    await child.start()
    process = child._process
    assert process is not None and process.stdout is not None
    if program == "pass":
        await asyncio.wait_for(process.wait(), timeout=HANG_GUARD_SECONDS)
    await asyncio.wait_for(child.close(), timeout=6)
    assert process.returncode is not None
    assert process.stdout.at_eof()


async def test_close_reaps_a_child_whose_group_refuses_the_termination_signal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """macOS answers a group of exited processes with EPERM; close() still reaps the child."""
    child = PiRpcProcess(
        [sys.executable, "-u", "-c", "pass"],
        cwd=tmp_path,
        environment=os.environ,
        timeout=HANG_GUARD_SECONDS,
    )
    await child.start()
    process = child._process
    assert process is not None
    await asyncio.wait_for(process.wait(), timeout=HANG_GUARD_SECONDS)
    signals: list[int] = []

    def refused(pid: int, signum: int) -> None:
        assert pid == process.pid
        signals.append(signum)
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "killpg", refused)
    await asyncio.wait_for(child.close(), timeout=6)
    assert signals == [signal.SIGTERM, signal.SIGKILL]
    assert process.returncode == 0
