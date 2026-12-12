# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — handler context stays a typing-only contract at runtime
"""Importing the handler context module adds no runtime class and no hub import."""

from __future__ import annotations

import json
import subprocess
import sys

PROBE = """
import json, sys
before = set(sys.modules)
import synapse_channel.core.handler_context as module
loaded = sorted(name for name in set(sys.modules) - before if name.startswith("synapse_channel"))
public = sorted(name for name in vars(module) if not name.startswith("_"))
print(json.dumps({"loaded": loaded, "public": public}))
"""


def test_runtime_import_exposes_no_contract_class_and_loads_no_hub_module() -> None:
    """The Protocol exists only for the type checker; runtime sees two names only."""
    result = subprocess.run(
        [sys.executable, "-c", PROBE], capture_output=True, text=True, timeout=30, check=True
    )
    observed = json.loads(result.stdout)
    assert observed["public"] == ["TYPE_CHECKING", "annotations"]
    # Only the module and its two parent packages load; no hub, state or journal module.
    assert observed["loaded"] == [
        "synapse_channel",
        "synapse_channel.core",
        "synapse_channel.core.handler_context",
    ]


def test_loading_handler_registry_does_not_materialize_static_protocols() -> None:
    """Dispatch loads the real handlers without constructing their typing-only dependencies."""
    program = """
import importlib
import sys

import synapse_channel.core.handlers
import synapse_channel.core.record_keeping_source
import synapse_channel.dashboard_http_pages
import synapse_channel.dashboard_http_live

contracts = {
    "synapse_channel.core.handlers.coordination_contexts",
    "synapse_channel.core.handlers.identity_contexts",
    "synapse_channel.core.handlers.messaging_contexts",
    "synapse_channel.core.handlers.operation_contexts",
    "synapse_channel.core.handlers.peer_contexts",
    "synapse_channel.core.handlers.query_contexts",
    "synapse_channel.core.lease_contexts",
    "synapse_channel.core.record_keeping_driver",
    "synapse_channel.dashboard_http_contracts",
}
assert contracts.isdisjoint(sys.modules), contracts.intersection(sys.modules)
before = set(sys.modules)
for name in contracts:
    module = importlib.import_module(name)
    assert not any(isinstance(value, type) for value in vars(module).values()), name
assert set(sys.modules) - before == contracts
"""
    subprocess.run([sys.executable, "-c", program], check=True, timeout=30)
