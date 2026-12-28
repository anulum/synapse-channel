# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — immutable plan item and registration digest on a ledger task
"""The spine that ties a Core ledger task to an opaque plan item.

Core stores the plan item as text and never reads planning state. The
registration digest is SHA-256 of the canonical intake document when that
document is presented. Once the pair is written, a later write cannot change it.

One kind of intake document is read as well: a document that calls itself the
registration record of a governed run must be one, for this task and this plan item.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from synapse_channel.core.aef_canonical import AefCanonicalizationError, canonical_json
from synapse_channel.core.run_registration import (
    RUN_REGISTRATION_CONTRACT,
    run_registration_fault,
)

_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_ITEM_LIMIT = 256
_OMITTED = object()


@dataclass(frozen=True)
class PlanSpine:
    """The plan item and registration digest stored on one ledger task.

    Attributes
    ----------
    plan_item : str
        Opaque reference. Core does not interpret it.
    registration_sha256 : str
        Lower-case SHA-256 of the canonical intake document.
    """

    plan_item: str
    registration_sha256: str


def registration_digest(intake_doc: Mapping[str, Any]) -> str:
    """Return SHA-256 of the canonical form of ``intake_doc``.

    Parameters
    ----------
    intake_doc : Mapping[str, Any]
        The intake document a caller presents. It must be a JSON object the
        canonical encoder accepts.

    Returns
    -------
    str
        64 lower-case hexadecimal characters.
    """
    return hashlib.sha256(canonical_json(dict(intake_doc))).hexdigest()


def spine_from_frame(
    task_id: str,
    frame: Mapping[str, Any],
    *,
    current_item: str = "",
    current_digest: str = "",
) -> tuple[PlanSpine | None, str | None]:
    """Read a task frame and decide whether its spine may be written.

    Parameters
    ----------
    task_id : str
        Ledger task the refusal names.
    frame : Mapping[str, Any]
        The declared fields. Absent spine fields leave that part unstated.
    current_item : str, default=""
        Plan item already stored; empty when the task has no spine yet.
    current_digest : str, default=""
        Registration digest already stored; empty when the task has none.

    Returns
    -------
    tuple[PlanSpine | None, str | None]
        ``(spine, None)`` when the write should store ``spine``,
        ``(None, None)`` when the stored pair stays as it is, or
        ``(None, reason)`` when the write is refused.
    """
    return bind_plan_spine(
        task_id=task_id,
        current_item=current_item,
        current_digest=current_digest,
        plan_item=frame["plan_item"] if "plan_item" in frame else _OMITTED,
        registration_sha256=(
            frame["registration_sha256"] if "registration_sha256" in frame else _OMITTED
        ),
        intake_doc=frame["intake_doc"] if "intake_doc" in frame else _OMITTED,
    )


def bind_plan_spine(
    *,
    task_id: str,
    current_item: str = "",
    current_digest: str = "",
    plan_item: object = _OMITTED,
    registration_sha256: object = _OMITTED,
    intake_doc: object = _OMITTED,
) -> tuple[PlanSpine | None, str | None]:
    """Decide the spine one write may store.

    Parameters
    ----------
    task_id : str
        Ledger task the refusal names.
    current_item : str, default=""
        Plan item already stored; empty when the task has none.
    current_digest : str, default=""
        Registration digest already stored; empty when the task has none.
    plan_item : object, default=_OMITTED
        Plan item the caller presented; the default leaves it unstated.
    registration_sha256 : object, default=_OMITTED
        Registration digest the caller presented; the default leaves it
        unstated.
    intake_doc : object, default=_OMITTED
        Intake document the caller presented; checked only when presented.

    Returns
    -------
    tuple[PlanSpine | None, str | None]
        ``(spine, None)`` to store ``spine``, ``(None, None)`` to leave the
        stored pair untouched, or ``(None, reason)`` to refuse the write.
    """
    item, item_error = _plan_item(task_id, plan_item)
    if item_error is not None:
        return None, item_error
    stated, stated_error = _registration(task_id, registration_sha256)
    if stated_error is not None:
        return None, stated_error
    derived, doc_error = _intake(task_id, intake_doc, item or current_item)
    if doc_error is not None:
        return None, doc_error
    checked, check_error = _checked_digest(task_id, stated, derived)
    if check_error is not None:
        return None, check_error
    if current_item or current_digest:
        return _bound(task_id, current_item, current_digest, item, stated, derived)
    return _fresh(task_id, item, checked)


def _plan_item(task_id: str, value: object) -> tuple[str | None, str | None]:
    """Return the presented plan item, or a refusal. ``None`` means unstated."""
    if value is _OMITTED:
        return None, None
    if not isinstance(value, str):
        return None, f"Task '{task_id}' plan item must be text."
    item = value.strip()
    if not item:
        return "", None
    if len(item) > _ITEM_LIMIT:
        return None, f"Task '{task_id}' plan item is too long."
    return item, None


def _registration(task_id: str, value: object) -> tuple[str | None, str | None]:
    """Return a presented digest, or a refusal. ``None`` means unstated."""
    if value is _OMITTED:
        return None, None
    if isinstance(value, str) and _DIGEST.fullmatch(value):
        return value, None
    return None, f"Task '{task_id}' registration digest must be 64 hexadecimal characters."


def _intake(task_id: str, value: object, item: str) -> tuple[str | None, str | None]:
    """Return the digest of a presented intake document, or a refusal."""
    if value is _OMITTED or value is None:
        return None, None
    if not isinstance(value, dict):
        return None, f"Task '{task_id}' intake document must be an object."
    if value.get("contract") == RUN_REGISTRATION_CONTRACT:
        fault = run_registration_fault(value) or _elsewhere(value, task_id, item)
        if fault is not None:
            return None, f"Task '{task_id}' registration of a run is refused: {fault}."
    try:
        return registration_digest(value), None
    except AefCanonicalizationError:
        return None, f"Task '{task_id}' intake document cannot be canonicalised."


def _elsewhere(record: Mapping[str, Any], task_id: str, item: str) -> str | None:
    """Return why a registration of a run belongs to another task, or ``None``."""
    if record["task_id"] != task_id:
        return "it names another task"
    if record["plan_item"] != item:
        return "it names another plan item"
    return None


def _checked_digest(
    task_id: str, stated: str | None, derived: str | None
) -> tuple[str | None, str | None]:
    """Return the digest to store after comparing a stated digest with a document."""
    if derived is not None and stated is not None and derived != stated:
        return None, f"Task '{task_id}' registration digest does not match the intake document."
    if stated is not None:
        return stated, None
    return derived, None


def _bound(
    task_id: str,
    current_item: str,
    current_digest: str,
    item: str | None,
    stated: str | None,
    derived: str | None,
) -> tuple[PlanSpine | None, str | None]:
    """Refuse a change to a spine that is already written."""
    if item == "":
        return None, f"Task '{task_id}' plan item is immutable."
    if item is not None and item != current_item:
        return None, f"Task '{task_id}' plan item is immutable."
    if stated is not None and stated != current_digest:
        return None, f"Task '{task_id}' plan item is immutable."
    if derived is not None and derived != current_digest:
        return None, (f"Task '{task_id}' registration digest does not match the intake document.")
    return None, None


def _fresh(
    task_id: str, item: str | None, digest: str | None
) -> tuple[PlanSpine | None, str | None]:
    """Accept the first pair, or refuse a half-written spine."""
    if item is None and digest is None:
        return None, None
    if not item or digest is None:
        return None, (f"Task '{task_id}' needs both a plan item and its registration digest.")
    return PlanSpine(item, digest), None
