# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — handler contracts are runtime protocols that dispatch never loads
"""The handler contracts are abstract at runtime, served by the hub, and loaded by no handler."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.handler_context import HandlerContext
from synapse_channel.core.hub import SynapseHub

HANDLER_CONTRACTS = (
    "synapse_channel.core.handlers.coordination_contexts",
    "synapse_channel.core.handlers.identity_contexts",
    "synapse_channel.core.handlers.messaging_contexts",
    "synapse_channel.core.handlers.operation_contexts",
    "synapse_channel.core.handlers.peer_contexts",
    "synapse_channel.core.handlers.query_contexts",
    "synapse_channel.core.lease_contexts",
)
OTHER_CONTRACTS = (
    "synapse_channel.core.record_keeping_driver",
    "synapse_channel.dashboard_http_contracts",
)
CALLABLE_CONTRACTS = {"DeadLetterEscalation"}

PROBE = """
import json, sys
before = set(sys.modules)
import synapse_channel.core.handler_context
loaded = sorted(name for name in set(sys.modules) - before if name.startswith("synapse_channel"))
print(json.dumps(loaded))
"""

DISPATCH = """
import importlib, json, sys

import synapse_channel.core.handlers
import synapse_channel.core.record_keeping_source
import synapse_channel.dashboard_http_pages
import synapse_channel.dashboard_http_live

contracts = json.loads(sys.argv[1])
early = sorted(set(contracts).intersection(sys.modules))
before = set(sys.modules)
for name in contracts:
    importlib.import_module(name)
print(json.dumps({"early": early, "added": sorted(set(sys.modules) - before)}))
"""


def _contracts(module_name: str) -> dict[str, type]:
    """Return the protocol classes that one contract module defines."""
    module = importlib.import_module(module_name)
    return {
        name: value
        for name, value in vars(module).items()
        if isinstance(value, type) and value.__module__ == module_name
    }


def _members(contract: type) -> set[str]:
    """Return the methods, properties and attributes that a contract requires."""
    names: set[str] = set(vars(contract)["__abstractmethods__"])
    for owner in contract.__mro__:
        names.update(vars(owner).get("__annotations__", {}))
    return names


def test_loading_the_shared_contract_loads_no_hub_module() -> None:
    """Only the module and its two parent packages load; no hub, state or journal module."""
    result = subprocess.run(
        [sys.executable, "-c", PROBE],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=True,
    )
    assert json.loads(result.stdout) == [
        "synapse_channel",
        "synapse_channel.core",
        "synapse_channel.core.handler_context",
    ]


def test_dispatch_loads_no_contract_and_a_contract_loads_no_other_module() -> None:
    """The handlers name their contracts in annotations only, so dispatch never imports one."""
    contracts = [*HANDLER_CONTRACTS, *OTHER_CONTRACTS, HandlerContext.__module__]
    result = subprocess.run(
        [sys.executable, "-c", DISPATCH, json.dumps(contracts)],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=True,
    )
    assert json.loads(result.stdout) == {"early": [], "added": sorted(contracts)}


@pytest.mark.parametrize("module_name", [*HANDLER_CONTRACTS, *OTHER_CONTRACTS])
def test_a_class_that_inherits_a_contract_and_adds_nothing_cannot_be_built(
    module_name: str,
) -> None:
    """Every contract method is abstract, so a missing one is refused, not answered with None."""
    contracts = _contracts(module_name)
    assert contracts
    for name, contract in contracts.items():
        empty = type(f"Empty{name}", (contract,), {})
        with pytest.raises(TypeError, match="abstract"):
            empty()


@pytest.mark.parametrize("module_name", [HandlerContext.__module__, *HANDLER_CONTRACTS])
def test_the_hub_serves_every_member_of_every_handler_contract(module_name: str) -> None:
    """A contract that names a member the real hub lacks would fail only when a frame arrives."""
    hub = SynapseHub(hub_id="contract-check")
    for name, contract in _contracts(module_name).items():
        if name in CALLABLE_CONTRACTS:
            continue
        members = _members(contract)
        assert members
        missing = sorted(member for member in members if not hasattr(hub, member))
        assert not missing, (name, missing)
