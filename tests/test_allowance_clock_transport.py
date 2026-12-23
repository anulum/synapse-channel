# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — subprocess reservation and cleanup
"""Exercise the adapter's reservation boundary with a real child process."""

from __future__ import annotations

import asyncio
import json
import sys

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.operations.allowance_clock_transport import reserve_seat_adapter


@pytest.mark.parametrize("still_running", [False, True])
async def test_reservation_drains_and_reaps_its_child(still_running: bool) -> None:
    """Reap either a running adapter or one that has already exited."""
    request = {"operation_id": "clock-transport-test"}
    ready = (json.dumps({"status": "ready", **request}) + "\n").encode()
    script = (
        "import os, sys, time\n"
        "os.write(sys.stdout.fileno(), bytes.fromhex(sys.argv[1]))\n"
        "if sys.argv[2] == 'True': time.sleep(30)\n"
    )
    argv = (
        sys.executable,
        "-c",
        script,
        (ready + b"pending diagnostics").hex(),
        str(still_running),
    )

    async with asyncio.timeout(HANG_GUARD_SECONDS), reserve_seat_adapter(argv, request) as process:
        if still_running:
            assert process.returncode is None
        else:
            assert await process.wait() == 0

    assert process.returncode is not None and (process.returncode != 0) == still_running
    assert process.stdout is not None and await process.stdout.read() == b""
