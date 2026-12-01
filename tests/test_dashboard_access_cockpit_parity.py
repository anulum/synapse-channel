# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the cockpit reads exactly the capabilities the dashboard serves
"""The cockpit's and the Studio's strict access parsers name the dashboard's capabilities.

Both clients refuse an access descriptor whose capability set is not exactly the
one they know, so a capability the server adds without them locks every user out
of the cockpit and the Studio. This test reads the three lists from source.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

from synapse_channel.dashboard_access import DashboardCapabilities, DashboardCapability

ROOT = Path(__file__).resolve().parents[1]
ACCESS_TS = ROOT / "clients" / "cockpit" / "src" / "lib" / "access.ts"
STUDIO_ACCESS_JS = ROOT / "src" / "synapse_channel" / "dashboard_assets" / "studio-access.js"


def _cockpit_capability_keys() -> list[str]:
    """Return the cockpit's ``CAPABILITY_KEYS``, in source order."""
    text = ACCESS_TS.read_text(encoding="utf-8")
    match = re.search(r"const CAPABILITY_KEYS = \[(?P<body>[^\]]*)\] as const;", text)
    assert match is not None, "CAPABILITY_KEYS not found in access.ts"
    return re.findall(r'"([a-z_]+)"', match.group("body"))


def _studio_capability_names() -> list[str]:
    """Return the Studio script's ``capabilityNames``, in source order."""
    text = STUDIO_ACCESS_JS.read_text(encoding="utf-8")
    match = re.search(r"const capabilityNames = \[(?P<body>[^\]]*)\];", text)
    assert match is not None, "capabilityNames not found in studio-access.js"
    return re.findall(r'"([a-z_]+)"', match.group("body"))


def test_the_cockpit_knows_every_capability_the_dashboard_serves() -> None:
    """The served descriptor's keys, the capability names and both clients' keys are one set."""
    served = DashboardCapabilities(
        read=True, message_send=False, task_declare=False, task_update=False
    ).as_dict()
    keys = _cockpit_capability_keys()

    assert len(keys) == len(set(keys))
    assert keys == sorted(keys)
    assert set(keys) == set(served) == set(get_args(DashboardCapability))
    studio = _studio_capability_names()
    assert len(studio) == len(set(studio))
    assert set(studio) == set(served)
