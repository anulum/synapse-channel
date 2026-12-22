# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the hub client serves the shared connection protocols
"""Check the connection state that one-shot callers read and stop.

The protocols are abstract, so a client that inherits one and leaves a member out is
refused when it is built. The hub client serves every member on its live transport.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.connection_protocols import ObservableConnection, StoppableConnection


def _members(protocol: type) -> frozenset[str]:
    """Return the members a class must supply before the protocol can be built."""
    names: frozenset[str] = vars(protocol)["__abstractmethods__"]
    return names


def test_a_client_that_leaves_a_member_out_cannot_be_built() -> None:
    class Partial(ObservableConnection):
        running = True
        last_close_reason = ""

    build: Callable[[], object] = Partial
    with pytest.raises(TypeError, match="last_close_code"):
        build()


def test_the_observable_protocol_adds_only_the_reason_of_the_last_close() -> None:
    assert _members(StoppableConnection) == {"running"}
    assert _members(ObservableConnection) == {"running", "last_close_code", "last_close_reason"}


def test_the_hub_client_serves_and_stores_every_member() -> None:
    client: ObservableConnection = SynapseAgent("DEMO/one-shot", machine_identity=False)
    client.running = True
    client.last_close_code = 4013
    client.last_close_reason = "identity refused"
    assert (client.running, client.last_close_code, client.last_close_reason) == (
        True,
        4013,
        "identity refused",
    )
    client.running = False
    assert client.running is False
