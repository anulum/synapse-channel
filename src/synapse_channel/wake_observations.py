# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner-local rows about the messages that woke a waiter
"""Write down what woke a waiter, without changing the wake.

An operator who names a folder in ``SYNAPSE_WAKE_OBSERVATIONS_DIR`` gets one line of
JSON for each wake: when it came, whom it woke, and for each message its sequence
number, its sender and its mark (:mod:`synapse_channel.core.wake_marks`). With these
rows the operator can count how many wakes brought notices alone. No text of a message
is written, and nothing is sent to the hub.

The row is written after the messages are printed. Nothing reads it back, so it can
neither hold nor repeat a message, and a row that cannot be written is reported on
standard error while the wake goes on. A missing row is found by comparing the numbers
with the journal of the hub.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from synapse_channel.core.private_dir import PrivateDirError, ensure_private_dir
from synapse_channel.core.utf8_text import text_bytes
from synapse_channel.core.wake_marks import only_notices, wake_mark

WAKE_OBSERVATIONS_DIR_ENV: Final = "SYNAPSE_WAKE_OBSERVATIONS_DIR"
"""Environment variable that names the folder of the rows; without it none is written."""

WAKE_OBSERVATION_SCHEMA: Final = "synapse.wake-observation.v1"
"""Schema name that every row carries."""

_UNSAFE: Final = re.compile(r"[^A-Za-z0-9_-]+")


def observation_file(folder: Path, connection: str) -> Path:
    """Return the file that holds the rows of one waiter connection.

    Parameters
    ----------
    folder : Path
        The folder that the operator named.
    connection : str
        Connection name of the waiter. The hub admits one holder of a name, so one
        process at a time writes the file.

    Returns
    -------
    Path
        ``<folder>/<readable name>-<digest of the name>.jsonl``.
    """
    digest = hashlib.sha256(text_bytes(connection)).hexdigest()[:12]
    return folder / f"{_UNSAFE.sub('-', connection).strip('-')[:80]}-{digest}.jsonl"


def observation_row(
    messages: Sequence[Mapping[str, Any]],
    *,
    waiter: str,
    connection: str,
    capability: str,
    hub_id: str,
    at: datetime,
) -> dict[str, Any]:
    """Return the row of one wake.

    Parameters
    ----------
    messages : Sequence[Mapping[str, Any]]
        The chat frames that the wake surfaced, in their order.
    waiter : str
        Identity whose messages wake the waiter.
    connection : str
        Name under which the waiter is connected.
    capability : str
        Receiver capability that the waiter declared.
    hub_id : str
        Identity of the hub, empty when the hub named none.
    at : datetime
        Time of the wake, with a time zone.

    Returns
    -------
    dict[str, Any]
        Schema, time, names, one entry for each message and ``only_notices``. A message
        without a usable sequence number carries ``None`` there.
    """
    marks = [wake_mark(message) for message in messages]
    entries = [
        {
            "seq": seq if type(seq := message.get("seq")) is int else None,
            "sender": str(message.get("sender", "")),
            "mark": mark.value,
        }
        for message, mark in zip(messages, marks, strict=True)
    ]
    return {
        "schema": WAKE_OBSERVATION_SCHEMA,
        "at": at.astimezone(UTC).isoformat(timespec="milliseconds"),
        "waiter": waiter,
        "connection": connection,
        "capability": capability,
        "hub_id": hub_id,
        "messages": entries,
        "only_notices": only_notices(marks),
    }


def append_observation(folder: Path, row: Mapping[str, Any]) -> Path:
    """Append one row to the file of its connection.

    Parameters
    ----------
    folder : Path
        The folder that the operator named; created and kept closed to other accounts.
        :func:`~synapse_channel.core.private_dir.ensure_private_dir` refuses one that it
        cannot close, with a ``PrivateDirError``.
    row : Mapping[str, Any]
        A row of :func:`observation_row`.

    Returns
    -------
    Path
        The file that holds the row.

    Raises
    ------
    OSError
        If the row cannot be written whole.
    """
    path = observation_file(ensure_private_dir(folder, parents=True), str(row["connection"]))
    line = json.dumps(row, separators=(",", ":")).encode("ascii") + b"\n"
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        size = os.fstat(descriptor).st_size
        if size:
            os.lseek(descriptor, size - 1, os.SEEK_SET)
            if os.read(descriptor, 1) != b"\n":
                line = b"\n" + line  # an earlier writer ended in the middle of its row
        if os.write(descriptor, line) != len(line):
            raise OSError("the row was not written whole")
    finally:
        os.close(descriptor)
    return path


def observe_wake(
    messages: Sequence[Mapping[str, Any]],
    *,
    waiter: str,
    connection: str,
    capability: str,
    hub_id: str,
) -> None:
    """Write the row of a wake when the operator asked for it; never fail the wake.

    Parameters
    ----------
    messages : Sequence[Mapping[str, Any]]
        The chat frames that the wake surfaced.
    waiter : str
        Identity whose messages wake the waiter.
    connection : str
        Name under which the waiter is connected.
    capability : str
        Receiver capability that the waiter declared.
    hub_id : str
        Identity of the hub.
    """
    folder = os.environ.get(WAKE_OBSERVATIONS_DIR_ENV)
    if not folder:
        return
    row = observation_row(
        messages,
        waiter=waiter,
        connection=connection,
        capability=capability,
        hub_id=hub_id,
        at=datetime.now(UTC),
    )
    try:
        append_observation(Path(folder), row)
    except (OSError, PrivateDirError):
        print("synapse-wait: this wake was not written to its observations", file=sys.stderr)
