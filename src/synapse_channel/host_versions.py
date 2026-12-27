# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — which version of an agent host an installer may use
"""Decide whether an installer may use the agent host that answered.

The project tests each host package on one exact version. Hosts update themselves within days,
so a person may name one other exact version for one command. Nothing else is admitted.
"""

from __future__ import annotations

HOST_COMMAND_SECONDS = 60.0
"""How long one version, help or validation command of an installed program may take.

A busy machine needs many seconds to start a program. The limit only ends one that hangs,
so it is the same on every host: it measures nothing, and a sound program never reaches it.
"""


def host_admitted(observed: str | None, tested: str | None, accepted: str | None) -> bool:
    """Return whether the answer of a host names the tested version or the accepted one.

    Parameters
    ----------
    observed : str | None
        What the host answered to ``--version``, or ``None`` without an answer.
    tested : str | None
        The version on which the project tested the package, or ``None`` without a test.
    accepted : str | None
        The one other version that the person accepts, or ``None``.

    Returns
    -------
    bool
        True when the whole answer, or one word of it, is one of the two versions.
    """
    versions = {tested, accepted} - {None, ""}
    return observed is not None and not versions.isdisjoint((observed, *observed.split()))
