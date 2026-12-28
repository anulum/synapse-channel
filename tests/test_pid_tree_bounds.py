# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — process accounting under load
"""Exercise the public PID counter with live descendants and finite resources."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from _platform_caps import PROC_AVAILABLE, requires_proc
from hang_guard import HANG_GUARD_SECONDS, read_until
from synapse_channel.host_sessions_accounting import account_process

_FAN_OUT = """
import os
import subprocess
import sys

children = [subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE) for _ in range(64)]
print(os.getpid(), *(child.pid for child in children), flush=True)
sys.stdin.buffer.read()
for child in children:
    assert child.stdin is not None
    child.stdin.close()
for child in children:
    child.wait()
"""


def test_wide_process_tree_includes_root_in_limit() -> None:
    """A single parent with 64 live children must not overflow the result.

    The parent is a process of its own: the test runner can have other live
    children, which would take places in the bounded result. The parent reports
    its own PID, because a Windows venv ``python.exe`` is a launcher and the
    counter binds the interpreter that the launcher started. The counter reads the
    process table at most twice a second, so its first answer can be older than the
    children; the test reads again until it is not.
    """
    supported = PROC_AVAILABLE or sys.platform == "win32"
    # A native pipe reader keeps the fan-out lightweight where available.
    cat = shutil.which("cat")
    reader = (
        [cat] if cat else [sys.executable, "-I", "-S", "-c", "import sys; sys.stdin.buffer.read()"]
    )
    with subprocess.Popen(
        [sys.executable, "-I", "-S", "-c", _FAN_OUT, *reader],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as parent:
        assert parent.stdout is not None
        assert parent.stdin is not None
        try:
            root, *reported = (int(pid) for pid in parent.stdout.readline().split())
            children = set(reported)
            assert len(children) == 64
            assert root == parent.pid or sys.platform == "win32"
            observed = read_until(
                lambda: account_process(parent.pid),
                lambda seen: not supported or seen["tree_pids"] != [root],
            )
            assert parent.poll() is None
        finally:
            parent.stdin.close()
        assert parent.wait(timeout=HANG_GUARD_SECONDS) == 0
    pids = observed["tree_pids"]
    assert isinstance(pids, list)
    status, count, prefix = ("observed", 64, [root]) if supported else ("unavailable", 0, [])
    assert observed["status"] == status
    assert pids[:1] == prefix
    assert len(pids) == len(set(pids)) == count
    assert set(pids[1:]).issubset(children)


@requires_proc
def test_temporary_descriptor_pressure_does_not_cache_an_empty_tree() -> None:
    """One free descriptor opens procfs but leaves none for reading child stats."""
    program = """
import json
import os
import resource
from synapse_channel.host_sessions_accounting import account_process

parent = os.getppid()
# Interpreters may own descriptors beyond the three standard streams.
available = os.open(os.devnull, os.O_RDONLY)
os.close(available)
limits = resource.getrlimit(resource.RLIMIT_NOFILE)
try:
    resource.setrlimit(resource.RLIMIT_NOFILE, (available + 1, limits[1]))
    limited = account_process(parent)
finally:
    resource.setrlimit(resource.RLIMIT_NOFILE, limits)
recovered = account_process(parent)
print(json.dumps([parent, os.getpid(), limited, recovered]))
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = (
        str(Path(__file__).resolve().parents[1] / "src") + os.pathsep + env.get("PYTHONPATH", "")
    )
    process = subprocess.run(
        [sys.executable, "-c", program],
        env=env,
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=True,
    )
    parent, child, limited, recovered = json.loads(process.stdout)
    assert parent == os.getpid()
    assert limited["status"] == "observed"
    assert limited["tree_pids"] == [parent]
    assert recovered["tree_pids"][0] == parent
    assert child in recovered["tree_pids"]
