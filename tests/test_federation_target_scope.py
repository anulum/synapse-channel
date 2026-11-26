# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a cross-domain grant covers only the namespace each access target lies in
"""Each access target lies in one namespace, and a peering's grant covers only that one."""

from __future__ import annotations

import pytest

from synapse_channel.core.acl import (
    CLAIM,
    FEED_READ,
    MESSAGE,
    OPERATION_LEVEL,
    OPERATOR_RELAY,
    RECALL,
    RELEASE,
    Target,
)
from synapse_channel.core.federation import ScopeGrant, scope_authorises

ACME = tuple(
    ScopeGrant(verb, "acme")
    for verb in (CLAIM, RELEASE, MESSAGE, OPERATION_LEVEL, OPERATOR_RELAY, FEED_READ, RECALL)
)
"""Every verb a remote subject acting in ``acme`` is granted there, and nowhere else."""


@pytest.mark.parametrize(
    ("accesses", "allowed"),
    [
        ([(CLAIM, Target("claim", "T-1"))], True),
        ([(CLAIM, Target("claim", "acme/T-1"))], True),
        ([(CLAIM, Target("claim", "T-1")), (CLAIM, Target("path", "internal/secret.py"))], True),
        ([(MESSAGE, Target("agent", "acme/bob"))], True),
        ([(MESSAGE, Target("channel", "general"))], True),
        ([(OPERATION_LEVEL, Target("level-scope", "project:acme"))], True),
        ([(OPERATOR_RELAY, Target("namespace", "acme"))], True),
        ([(FEED_READ, Target("feed", "ack"))], True),
        ([(CLAIM, Target("claim", "internal/prod-x"))], False),
        ([(RELEASE, Target("claim", "internal/prod-x"))], False),
        ([(MESSAGE, Target("agent", "internal/alice"))], False),
        ([(MESSAGE, Target("agent", "all"))], False),
        ([(MESSAGE, Target("agent", "acme/*", glob=True))], False),
        ([(MESSAGE, Target("agent", "bob"))], False),
        ([(MESSAGE, Target("agent", "acme"))], False),
        ([(MESSAGE, Target("hub_agent", "syn-b::acme/bob"))], False),
        ([(MESSAGE, Target("channel", "internal/ops"))], False),
        ([(OPERATION_LEVEL, Target("level-scope", "project:internal"))], False),
        ([(OPERATION_LEVEL, Target("stop-scope", "installation"))], False),
        ([(OPERATOR_RELAY, Target("namespace", "internal"))], False),
        ([(RECALL, Target("history", "global"))], False),
        ([(CLAIM, Target("unplaced-kind", "acme"))], False),
        ([(MESSAGE, Target("agent", "acme/bob")), (MESSAGE, Target("agent", "internal/a"))], False),
    ],
)
def test_a_grant_covers_only_the_namespace_each_target_lies_in(
    accesses: list[tuple[str, Target]], allowed: bool
) -> None:
    """A target in another namespace, or in none, is refused although the verb is granted.

    Parameters
    ----------
    accesses : list[tuple[str, Target]]
        The frame's required accesses.
    allowed : bool
        Whether the ``acme`` grants authorise them for a subject acting in ``acme``.
    """
    assert scope_authorises(accesses, scope=ACME, namespace="acme") is allowed


def test_a_grant_on_a_namespace_covers_the_targets_under_it_and_no_sibling() -> None:
    """A grant on ``acme/shared`` covers ``acme/shared/…`` targets, not ``acme/other/…``."""
    scope = (ScopeGrant(MESSAGE, "acme/shared"), ScopeGrant(MESSAGE, "internal"))
    assert scope_authorises(
        [(MESSAGE, Target("agent", "acme/shared/bob"))], scope=scope, namespace="acme"
    )
    assert scope_authorises(
        [(MESSAGE, Target("agent", "internal/alice"))], scope=scope, namespace="acme"
    )
    assert not scope_authorises(
        [(MESSAGE, Target("agent", "acme/other/bob"))], scope=scope, namespace="acme"
    )
    assert not scope_authorises(
        [(MESSAGE, Target("agent", "acme/sharedx/bob"))], scope=scope, namespace="acme"
    )
