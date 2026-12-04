# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner-local guardrail policy file
"""Read a guardrail policy with the owner-only file checks."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from synapse_channel.core.repository_boundary import discover_repository_root
from synapse_channel.core.secret_files import read_secret_file
from synapse_channel.guardrail_policy import MAX_POLICY_BYTES, Policy
from synapse_channel.guardrail_text import GuardrailError
from synapse_channel.guardrails import read_policy


def load_guardrail_policy_file(path: Path) -> Policy:
    """Read an owner-only policy outside a repository."""
    candidate = path.expanduser().absolute()
    for entry in (*reversed(candidate.parents), candidate):
        info = entry.lstat()
        attributes = getattr(info, "st_file_attributes", 0)
        if stat.S_ISLNK(info.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise GuardrailError("guardrail policy path is unavailable")
    parent = Path(os.path.realpath(candidate, strict=True)).parent
    if discover_repository_root(parent) is not None:
        raise GuardrailError("guardrail policy must be outside Git repositories")
    return read_policy(
        read_secret_file(
            candidate,
            flag="guardrail policy",
            require_single_link=True,
            limit=MAX_POLICY_BYTES,
        )
    )
