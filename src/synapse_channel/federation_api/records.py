# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Read-only event records and retention
"""Read-only event records and retention."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ._public import resolve_export

if TYPE_CHECKING:
    from synapse_channel.federation_api._records import (
        DEFAULT_MAX_EVENTS,
        DEFAULT_MAX_PAYLOAD_BYTES,
        EventLogReader,
        assess_retention,
        build_export,
        export_to_json,
        iter_record_source,
        render_human,
        render_retention,
        retention_to_json,
        utc_event_time,
    )

__all__ = [
    "DEFAULT_MAX_EVENTS",
    "DEFAULT_MAX_PAYLOAD_BYTES",
    "EventLogReader",
    "assess_retention",
    "build_export",
    "export_to_json",
    "iter_record_source",
    "render_human",
    "render_retention",
    "retention_to_json",
    "utc_event_time",
]

__getattr__ = partial(resolve_export, __name__, dict.fromkeys(__all__, "._records"))
__dir__ = __all__.copy
