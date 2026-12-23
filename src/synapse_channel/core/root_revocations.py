# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the list of role keys that the root key has revoked
"""Make the next list of revoked role keys from the current one.

The root key signs one list for every group. A new list keeps every entry of the
one before it, so the current list is needed and its signature is checked first.
A root key is never on the list: it is replaced in a new ceremony.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime

from synapse_channel.core.hybrid_keys import ROLE_DAYS, key_stem, read_document, verify
from synapse_channel.core.root_ceremony import (
    REVOCATIONS_TYPE,
    UTC_FORMAT,
    RootCeremonyError,
    revocation_list,
)

_ROLE_STEM = re.compile(
    rf"gotm:key:(?:{'|'.join(sorted(ROLE_DAYS))}):e[1-9][0-9]{{0,15}}:[0-9a-f]{{64}}"
)


def longer_list(
    current: dict[str, object],
    statement: dict[str, object],
    revoked: Sequence[tuple[str, str]],
    *,
    start: datetime,
) -> dict[str, object]:
    """Return the current list with more revoked keys, for the owner to approve.

    An envelope that the root key did not sign raises
    :class:`~synapse_channel.core.hybrid_keys.HybridKeyError`.

    Parameters
    ----------
    current : dict[str, object]
        The signed list that is in force.
    statement : dict[str, object]
        The statement of the root key.
    revoked : Sequence[tuple[str, str]]
        Full name of each role key and the reason why it is revoked.
    start : datetime
        From when the keys are revoked, in UTC.

    Returns
    -------
    dict[str, object]
        The new list for :func:`~synapse_channel.core.root_ceremony.plan_more`.

    Raises
    ------
    RootCeremonyError
        If the root statement or the list is not usable, or a key cannot be revoked.
    """
    bundle = statement.get("root_key_bundle")
    if not isinstance(bundle, dict) or key_stem(bundle) != statement.get("root_stem"):
        raise RootCeremonyError("this is not a root statement")
    trial = statement.get("dry_run") is True
    listed = read_document(verify(current, bundle, REVOCATIONS_TYPE, trial=trial))
    entries, moment = listed.get("entries"), start.strftime(UTC_FORMAT)
    if not isinstance(entries, list) or str(listed.get("issued_at_utc")) > moment:
        raise RootCeremonyError("the current list is malformed or newer than the new one")
    known = {str(entry["revoked_stem"]) for entry in entries}
    for stem, reason in revoked:
        if _ROLE_STEM.fullmatch(stem) is None or stem in known or not reason.strip():
            raise RootCeremonyError(f"give the name of a role key once, and a reason: {stem}")
        known.add(stem)
        entries.append(
            {
                "revoked_stem": stem,
                "revoked_scope": "*",
                "reason": reason,
                "effective_at_utc": moment,
            }
        )
    return revocation_list(entries, start)
