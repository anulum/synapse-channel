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
import time
from contextlib import ExitStack
from pathlib import Path

from _platform_caps import PROC_AVAILABLE, requires_proc
from synapse_channel.host_sessions_accounting import account_process


def test_wide_process_tree_includes_root_in_limit() -> None:
    """A single parent with 64 live children must not overflow the result."""
    root = os.getpid()
    # A native pipe reader keeps the fan-out lightweight where available.
    cat = shutil.which("cat")
    reader = (
        [cat] if cat else [sys.executable, "-I", "-S", "-c", "import sys; sys.stdin.buffer.read()"]
    )
    with ExitStack() as stack:
        children = [
            stack.enter_context(subprocess.Popen(reader, stdin=subprocess.PIPE)) for _ in range(64)
        ]
        # Let a snapshot taken by a previous sample expire.
        time.sleep(0.55)
        observed = account_process(root)
        assert all(child.poll() is None for child in children)
        pids = observed["tree_pids"]
        assert isinstance(pids, list)
        supported = PROC_AVAILABLE or sys.platform == "win32"
        status, count, prefix = ("observed", 64, [root]) if supported else ("unavailable", 0, [])
        assert observed["status"] == status
        assert pids[:1] == prefix
        assert len(pids) == len(set(pids)) == count
        assert set(pids[1:]).issubset({child.pid for child in children})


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
        timeout=30,
        check=True,
    )
    parent, child, limited, recovered = json.loads(process.stdout)
    assert parent == os.getpid()
    assert limited["status"] == "observed"
    assert limited["tree_pids"] == [parent]
    assert recovered["tree_pids"][0] == parent
    assert child in recovered["tree_pids"]
