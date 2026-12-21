# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — authorised attachment API over bounded WebSocket frames
"""Attachment frame handler; all policy decisions precede storage lookup."""

from __future__ import annotations

import base64
import binascii
import html
import sqlite3
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Final

from synapse_channel.core.acl import (
    ATTACHMENT_ADMIN,
    ATTACHMENT_READ,
    ATTACHMENT_WRITE,
    WOULD_ALLOW,
    Target,
    evaluate_access,
)
from synapse_channel.core.attachment_store import MAX_CHUNK_BYTES, AttachmentError, AttachmentStore
from synapse_channel.core.identity_namespace import project_of
from synapse_channel.core.protocol import MIN_ATTACHMENT_PROTOCOL_VERSION, MessageType
from synapse_channel.core.verb_access import field_access
from synapse_channel.core.verb_registry import VerbSpec

if TYPE_CHECKING:
    from synapse_channel.core.handlers.peer_contexts import AttachmentsContext as AttachmentsContext


Operation = Callable[[AttachmentStore, str, str, dict[str, Any], dict[str, Any]], None]
"""One attachment operation: store, project scope, session owner, request and result."""


def _begin(
    store: AttachmentStore, scope: str, owner: str, data: dict[str, Any], result: dict[str, Any]
) -> None:
    """Open an upload session and return its token."""
    token = store.begin(
        scope=scope,
        sender=owner,
        digest=data["digest"],
        length=data["length"],
        media_type=data["media_type"],
        provenance=data["provenance"],
        expires_at=data["expires_at"],
    )
    result.update(upload_id=token)


def _chunk(
    store: AttachmentStore, scope: str, owner: str, data: dict[str, Any], result: dict[str, Any]
) -> None:
    """Append one bounded base64 chunk to the session's upload."""
    encoded = data.get("body")
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_CHUNK_BYTES + 2) // 3):
        raise AttachmentError("invalid attachment chunk")
    try:
        body = base64.b64decode(encoded, validate=True)
    except binascii.Error as exc:
        raise AttachmentError("invalid attachment chunk") from exc
    result["received"] = store.chunk(data["upload_id"], owner, data["offset"], body)


def _commit(
    store: AttachmentStore, scope: str, owner: str, data: dict[str, Any], result: dict[str, Any]
) -> None:
    """Commit the session's upload and return its metadata."""
    result["metadata"] = store.commit(data["upload_id"], owner)


def _abort(
    store: AttachmentStore, scope: str, owner: str, data: dict[str, Any], result: dict[str, Any]
) -> None:
    """Abort the session's upload."""
    store.abort(data["upload_id"], owner)


def _info(
    store: AttachmentStore, scope: str, owner: str, data: dict[str, Any], result: dict[str, Any]
) -> None:
    """Return one stored attachment's metadata."""
    result["metadata"] = store.info(scope, data["digest"])


def _read(
    store: AttachmentStore, scope: str, owner: str, data: dict[str, Any], result: dict[str, Any]
) -> None:
    """Return one chunk of a stored attachment, with an escaped text preview when asked."""
    digest = data["digest"]
    chunk, eof = store.read(scope, digest, data["offset"])
    result.update(
        body=base64.b64encode(chunk).decode("ascii"),
        eof=eof,
        offset=data.get("offset"),
        digest=digest,
    )
    if data.get("preview") is True and data.get("offset") == 0:
        metadata = store.info(scope, digest)
        if metadata["media_type"] == "text/plain":
            result["preview_html"] = html.escape(chunk[:512].decode("utf-8", errors="replace"))


def _reference(
    store: AttachmentStore, scope: str, owner: str, data: dict[str, Any], result: dict[str, Any]
) -> None:
    """Add or remove one reference to a stored attachment."""
    store.reference(scope, data["digest"], data["ref"], remove=data.get("remove") is True)


def _gc(
    store: AttachmentStore, scope: str, owner: str, data: dict[str, Any], result: dict[str, Any]
) -> None:
    """Collect unreferenced attachments, as a dry run unless ``dry_run`` is exactly false."""
    result["digests"] = store.gc(scope, dry_run=data.get("dry_run") is not False)


_OPERATIONS: Final[dict[str, tuple[str, Operation]]] = {
    MessageType.ATTACHMENT_BEGIN: (ATTACHMENT_WRITE, _begin),
    MessageType.ATTACHMENT_CHUNK: (ATTACHMENT_WRITE, _chunk),
    MessageType.ATTACHMENT_COMMIT: (ATTACHMENT_WRITE, _commit),
    MessageType.ATTACHMENT_ABORT: (ATTACHMENT_WRITE, _abort),
    MessageType.ATTACHMENT_REF: (ATTACHMENT_WRITE, _reference),
    MessageType.ATTACHMENT_INFO: (ATTACHMENT_READ, _info),
    MessageType.ATTACHMENT_READ: (ATTACHMENT_READ, _read),
    MessageType.ATTACHMENT_GC: (ATTACHMENT_ADMIN, _gc),
}
"""Each attachment verb's required permission and operation, in one table."""


async def handle_attachment(
    hub: AttachmentsContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Authorise one project-local operation and return a private result frame."""
    kind = str(data["type"])
    scope = data.get("scope")
    result: dict[str, Any] = {"operation": kind, "ok": False}
    try:
        store = hub.attachment_store
        if store is None:
            raise AttachmentError("attachments disabled")
        if hub.clients.protocol_version_of(sender) < MIN_ATTACHMENT_PROTOCOL_VERSION:
            raise AttachmentError("attachment protocol version four required")
        project = project_of(sender)
        if not isinstance(scope, str) or scope != project:
            raise AttachmentError("attachment access denied")
        permission, operation = _OPERATIONS[kind]
        role = f"{scope}/{permission}"
        grants = hub.role_grants
        policy = hub.acl_policy
        if (
            grants is None
            or not grants.may_claim(sender, role)
            or policy is None
            or (
                evaluate_access(
                    subject=sender,
                    project=scope,
                    permission=permission,
                    target=Target("attachment", scope),
                    policy=policy,
                ).decision
                != WOULD_ALLOW
            )
        ):
            raise AttachmentError("attachment access denied")
        # No digest, upload token, or file is inspected before the above checks.
        session_owner = f"{sender}@{id(websocket)}"
        operation(store, scope, session_owner, data, result)
        result["ok"] = True
    except (
        AttachmentError,
        KeyError,
        OSError,
        sqlite3.DatabaseError,
        TypeError,
        ValueError,
    ) as exc:
        result["error"] = str(exc) if isinstance(exc, AttachmentError) else "attachment unavailable"
    await hub.send_json(
        websocket,
        hub.system("", msg_type=MessageType.ATTACHMENT_RESULT, target=sender, **result),
    )


VERB_SPECS = tuple(
    VerbSpec(
        request_types=(request,),
        handler=handle_attachment,
        reply_types=(MessageType.ATTACHMENT_RESULT,),
        mutates=permission != ATTACHMENT_READ,
        replay_protected=False,
        mutation_guarded=True,
        accesses=field_access(permission, "attachment", "scope"),
        event_kinds=(),
        minimum_wire_version=MIN_ATTACHMENT_PROTOCOL_VERSION,
        commands=(),
    )
    for request, (permission, _operation) in _OPERATIONS.items()
)
