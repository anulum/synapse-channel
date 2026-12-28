# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the report about a stalled test names each place once

"""The report about a wait that takes too long stays short however many clients wait."""

from __future__ import annotations

import asyncio

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import watch_stall


async def test_tasks_that_wait_at_one_place_are_reported_once(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ended = asyncio.Event()

    async def client() -> None:
        await ended.wait()

    async def bystander() -> None:
        await ended.wait()

    tasks = [asyncio.create_task(client()) for _client in range(100)]
    tasks.append(asyncio.create_task(bystander()))
    report = ""
    with watch_stall("a hundred clients"):
        async with asyncio.timeout(HANG_GUARD_SECONDS):
            while "asyncio tasks when the loop ran again" not in report:
                await asyncio.sleep(0.01)
                report += capsys.readouterr().err
    ended.set()
    await asyncio.gather(*tasks)

    listed = report.partition("asyncio tasks when the loop ran again")[2]
    assert "--- 100 at this place" in listed
    assert listed.count("in client") == 1
    assert listed.count("in bystander") == 1
