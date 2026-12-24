# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — which version of an agent host an installer may use
"""One tested version and one named version are admitted, and nothing that resembles them."""

from __future__ import annotations

import pytest

from synapse_channel.host_versions import host_admitted


@pytest.mark.parametrize(
    ("observed", "accepted", "admitted"),
    [
        ("2.1.311 (host)", None, True),
        ("2.1.311 (host)", "2.1.999", True),
        ("2.1.311", None, True),
        ("host 2.1.311", None, True),
        ("2.1.999 (host)", None, False),
        ("2.1.999 (host)", "2.1.999", True),
        ("2.1.999 (host)", "2.1.99", False),
        ("2.1.99 (host)", "2.1.999", False),
        ("2.1.999 (host)", "2.1.999 (host)", True),
        ("", "", False),
        ("None", None, False),
        (None, "2.1.999", False),
    ],
)
def test_only_the_tested_or_the_exactly_named_version_is_admitted(
    observed: str | None, accepted: str | None, admitted: bool
) -> None:
    """Accepting one version accepts no other version, not even one that begins like it."""
    assert host_admitted(observed, "2.1.311", accepted) is admitted


def test_a_host_without_a_tested_version_needs_a_named_one() -> None:
    """A package that nobody tested admits no host by itself."""
    assert host_admitted("1.2.3", None, None) is False
    assert host_admitted("1.2.3", None, "1.2.3") is True
