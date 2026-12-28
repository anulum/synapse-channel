# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — The first key of a client that holds the lease of its name

"""The holder of a lease that signs for the first time binds its name to its key."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hub_e2e_helpers import running_hub, until
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.hub import SynapseHub
from test_hub_identity_tofu import (
    NAME,
    _await_bound,
    _await_unbound,
    _close,
    _machine,
    _run_until_closed_or_ready,
)


async def test_the_holder_of_a_lease_binds_its_name_to_its_first_key(tmp_path: Path) -> None:
    """The client leased its name without a key and comes back with the token and a key."""
    hub = SynapseHub(hub_id="syn-tofu", identity_pin_path=tmp_path / "pins.json")
    async with running_hub(hub) as (_, uri):
        unsigned: dict[str, Any] = {"uri": uri, "verbose": False, "machine_identity": False}
        holder = SynapseAgent(NAME, None, request_lease=True, **unsigned)
        task = await _run_until_closed_or_ready(holder)
        await until(lambda: bool(holder.owner_lease))  # the token comes after the name is bound
        await _close(holder, task)
        await _await_unbound(hub, NAME)
        assert hub.clients.ownership.is_leased(NAME)
        assert hub.identity_pins.pinned(NAME) is None

        back = SynapseAgent(
            NAME,
            None,
            uri=uri,
            verbose=False,
            owner_lease=holder.owner_lease,
            **_machine(tmp_path, "own"),
        )
        back_task = await _run_until_closed_or_ready(back)
        await _await_bound(hub, NAME)
        assert back.last_close_code is None
        assert hub.identity_pins.pinned(NAME) is not None
        await _close(back, back_task)
