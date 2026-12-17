# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — file records for directed messages the hub could not deliver
"""Write a file record for a directed message that no recipient received.

A directed ``synapse send`` that the hub answers with a negative receipt for want
of a recipient (none online, none live, or no completed write) is otherwise only
a dead letter inside the hub. When the operator names a records folder
(``--undelivered-dir`` or ``SYNAPSE_UNDELIVERED_DIR``), the sender also writes the
message as a file there, so a recipient that reads files sees it without a live
connection. A refusal for any other reason writes nothing, so the file is never a
way around the hub's policy. Encrypted text is not written in the clear.

The record goes to ``<folder>/<recipient group>/NOTE_<UTC>_<sender>_to_<recipient>_
undelivered_<id>.md``, created exclusively, with a ``.sha256`` sidecar.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Final

from synapse_channel.core.directed_delivery_liveness import (
    NO_LIVE_RECIPIENT,
    NO_ONLINE_RECIPIENT,
    RECIPIENT_TRANSPORT_UNAVAILABLE,
)

UNDELIVERED_DIR_ENV: Final = "SYNAPSE_UNDELIVERED_DIR"
UNDELIVERED_REASONS: Final = frozenset(
    {NO_ONLINE_RECIPIENT, NO_LIVE_RECIPIENT, RECIPIENT_TRANSPORT_UNAVAILABLE}
)
_UNSAFE: Final = re.compile(r"[^A-Za-z0-9_-]+")


def _slug(text: str) -> str:
    """Return a file-name-safe form of one name part, never empty."""
    return _UNSAFE.sub("-", text).strip("-") or "unnamed"


def record_path(
    folder: Path, *, sender: str, target: str, client_msg_id: str, at: datetime
) -> Path:
    """Return where the record of one undelivered message goes.

    Parameters
    ----------
    folder : Path
        The records folder the operator configured.
    sender : str
        Sender name, ``GROUP/name`` or bare.
    target : str
        Recipient name, ``GROUP/name`` or bare.
    client_msg_id : str
        The send's correlation id; its last eight characters keep names unique.
    at : datetime
        The UTC time of the refusal.

    Returns
    -------
    Path
        ``<folder>/<recipient group>/NOTE_<UTC>_<sender>_to_<recipient>_undelivered_<id>.md``.
    """
    group, _, recipient = target.rpartition("/")
    name = (
        f"NOTE_{at:%Y%m%dT%H%M%SZ}_{_slug(sender.rpartition('/')[2])}_to_{_slug(recipient)}"
        f"_undelivered_{_slug(client_msg_id[-8:])}.md"
    )
    return folder / _slug(group or "direct") / name


def _fenced(text: str) -> str:
    """Return the text in a code fence longer than any backtick run inside it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{text}\n{fence}"


def write_undelivered_record(
    folder: Path,
    *,
    sender: str,
    target: str,
    message: str,
    client_msg_id: str,
    reason: str,
    at: datetime,
    encrypted: bool,
) -> Path:
    """Write the record of one undelivered directed message, and its digest sidecar.

    Parameters
    ----------
    folder : Path
        The records folder the operator configured.
    sender : str
        Sender name.
    target : str
        Recipient name.
    message : str
        Message text; not written for an encrypted message.
    client_msg_id : str
        The send's correlation id.
    reason : str
        The hub's negative receipt reason; one of :data:`UNDELIVERED_REASONS`.
    at : datetime
        The UTC time of the refusal.
    encrypted : bool
        Whether the message travelled encrypted; its text is then withheld.

    Returns
    -------
    Path
        The record written.

    Raises
    ------
    ValueError
        If the reason is not a missing-recipient reason.
    FileExistsError
        If a record of the same name exists; nothing is overwritten.
    """
    if reason not in UNDELIVERED_REASONS:
        raise ValueError(f"{reason!r} is not a missing-recipient reason")
    path = record_path(folder, sender=sender, target=target, client_msg_id=client_msg_id, at=at)
    body = (
        "The message was sent encrypted, so its text is not written here."
        if encrypted
        else _fenced(message)
    )
    text = "\n".join(
        [
            "# NOTE: a directed hub message no recipient received",
            "",
            f"- From: `{sender}`",
            f"- To: `{target}`",
            f"- UTC: {at:%Y-%m-%dT%H:%M:%SZ}",
            f"- Hub reason: `{reason}`",
            f"- client_msg_id: `{client_msg_id}`",
            "",
            "Written by `synapse send` because the hub could not deliver it.",
            "",
            "## Message",
            "",
            body,
            "",
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        handle.write(text)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with path.with_name(f"{path.name}.sha256").open("x", encoding="utf-8") as handle:
        handle.write(f"{digest}  {path.name}\n")
    return path
