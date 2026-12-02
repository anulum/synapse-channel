# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Causal graphs and OpenTelemetry evidence
"""Causal graphs and OpenTelemetry evidence."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ._public import resolve_export

if TYPE_CHECKING:
    from synapse_channel.federation_api._evidence import (
        CONTRACT_RESOURCE_ATTRIBUTE,
        CORRELATION_CONTRACT,
        CORRELATION_KINDS,
        CORRELATION_SCHEMA_URL,
        DEFAULT_EXPORT_TIMEOUT,
        DEFAULT_MAX_GRAPH_NODES,
        FEDERATION,
        GRAPH_KINDS,
        LIFECYCLE,
        SERVICE_NAME,
        SPAN_ID_HEX_LENGTH,
        SPAN_STATUS_ERROR,
        SPAN_STATUS_UNSET,
        TASK_CAUSAL_PARENT_FIELD,
        CorrelationPoint,
        FederatedCausalGraph,
        FederatedNode,
        HubEventRef,
        OtelProjection,
        OtelSpanRecord,
        SpanAttributeValue,
        SpanLinkRecord,
        TaskStatus,
        build_federated_graph,
        correlation_points,
        parse_task_causal_parent,
        projection_to_json,
        push_projection,
        span_id_for_root,
        trace_id_for_task,
    )

__all__ = [
    "CONTRACT_RESOURCE_ATTRIBUTE",
    "CORRELATION_CONTRACT",
    "CORRELATION_KINDS",
    "CORRELATION_SCHEMA_URL",
    "CorrelationPoint",
    "DEFAULT_EXPORT_TIMEOUT",
    "DEFAULT_MAX_GRAPH_NODES",
    "FEDERATION",
    "FederatedCausalGraph",
    "FederatedNode",
    "GRAPH_KINDS",
    "HubEventRef",
    "LIFECYCLE",
    "OtelProjection",
    "OtelSpanRecord",
    "SERVICE_NAME",
    "SPAN_ID_HEX_LENGTH",
    "SPAN_STATUS_ERROR",
    "SPAN_STATUS_UNSET",
    "SpanAttributeValue",
    "SpanLinkRecord",
    "TASK_CAUSAL_PARENT_FIELD",
    "TaskStatus",
    "build_federated_graph",
    "correlation_points",
    "parse_task_causal_parent",
    "projection_to_json",
    "push_projection",
    "span_id_for_root",
    "trace_id_for_task",
]

__getattr__ = partial(resolve_export, __name__, dict.fromkeys(__all__, "._evidence"))
__dir__ = __all__.copy
