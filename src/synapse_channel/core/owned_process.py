# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — terminate a subprocess owned by this invocation
"""Stop a subprocess started in a new POSIX session or as a Windows child."""

from __future__ import annotations

import asyncio
import os
import signal
from contextlib import suppress


def kill_owned_process(process: asyncio.subprocess.Process) -> None:
    """Kill the child or the POSIX process group created for it.

    The caller must have started the child with `start_new_session=True`
    on POSIX. The caller remains responsible for draining its pipes and
    waiting for its exit.
    """
    if process.returncode is not None:
        return
    with suppress(ProcessLookupError):
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
