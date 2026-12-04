# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — evidence handler family registration
"""Collect all ``acl.EVIDENCE`` hub handler verb specs in one family module."""

from __future__ import annotations

from synapse_channel.core.handlers.guard_evidence import VERB_SPECS as GUARD_EVIDENCE_VERBS
from synapse_channel.core.handlers.guardrail import VERB_SPECS as GUARDRAIL_VERBS
from synapse_channel.core.handlers.release_receipt_binding import (
    VERB_SPECS as RELEASE_RECEIPT_BINDING_VERBS,
)

VERB_SPECS = (*GUARD_EVIDENCE_VERBS, *RELEASE_RECEIPT_BINDING_VERBS, *GUARDRAIL_VERBS)

__all__ = ["VERB_SPECS"]
