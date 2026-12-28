# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — A request that lost its name ends without an error of its connection

"""A refused request ends quietly; the connection's handler does not fail with it."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from websockets.asyncio.client import connect

from hub_e2e_helpers import running_hub
from test_hub_request_standing import NAME, _hold_task, _hub, _waiting


async def test_a_refused_request_is_no_error_of_its_connection(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The holder is revoked while its claim waits; the hub logs no error for the connection."""
    caplog.set_level(logging.INFO, logger="synapse.hub")
    async with running_hub(_hub(tmp_path)) as (hub, uri), connect(uri) as seat:
        await _hold_task(seat, "T-HELD")
        async with _waiting(hub, seat, caplog, type="claim", task_id="T-NEW"):
            assert hub.clients.revoke_name(NAME) is not None
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []
