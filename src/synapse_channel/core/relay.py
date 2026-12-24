# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — kernel-owned NDJSON relay log and compact wire format
"""Append-only NDJSON relay-log helpers and command normalisation.

The lite/heavy relay lets a token-budgeted agent observe and drive the channel
through newline-delimited JSON files instead of a live socket. This module
provides the filesystem half of that bridge and re-exports the dedicated codec
for import compatibility:

* :mod:`synapse_channel.core.relay_codec` owns the versioned compact envelope;
* append-only log helpers (:func:`append_jsonl`, :func:`read_jsonl_since`,
  :func:`trim_jsonl_tail`) with a resumable byte cursor (:func:`load_offset`,
  :func:`save_offset`) that survives partial writes and file truncation;
* a command normaliser (:func:`normalize_core_command`) that maps the verbose
  and short spellings an agent might emit onto one canonical short form.

Every function is filesystem- or dict-pure and fully unit-testable.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections import deque
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from synapse_channel.core.numeric_coercion import safe_int
from synapse_channel.core.owner_only_output import replace_owner_only
from synapse_channel.core.private_file import close_private_file, create_private_file
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.relay_codec import LITE_KEYS, LITE_VERSION, decode_lite, encode_lite

__all__ = (
    "LITE_KEYS",
    "LITE_VERSION",
    "append_jsonl",
    "decode_lite",
    "encode_lite",
    "load_offset",
    "normalize_core_command",
    "read_jsonl_since",
    "save_offset",
    "trim_jsonl_tail",
)

_COPY_BLOCK_BYTES = 1 << 16
"""Bytes of a log that a trim holds at a time while it copies the tail."""


def append_jsonl(path: str | Path, payload: dict[str, Any]) -> None:
    """Append one JSON object as a line to an NDJSON log, creating parents.

    Parameters
    ----------
    path : str | Path
        Destination log file. Missing parent directories are created.
    payload : dict[str, Any]
        The object to serialise; written compactly with ASCII escaping.
    """
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    newly_created = not out_path.exists()
    if newly_created:
        with contextlib.suppress(FileExistsError):
            create_private_file(out_path)
    with out_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + "\n")
    if newly_created:
        # The relay log mirrors chat in plaintext. A link to a target that did not
        # exist is followed only by the write above, so its new target is closed here.
        close_private_file(out_path)


def read_jsonl_since(path: str | Path, offset: int) -> tuple[list[dict[str, Any]], int]:
    """Read NDJSON objects appended after a byte ``offset``.

    The returned cursor is resilient: a partial final line (no trailing newline
    and not yet valid JSON) leaves the cursor before it for a later retry, and a
    cursor beyond the current file size is treated as truncation and reset to
    the start.

    Parameters
    ----------
    path : str | Path
        NDJSON log to read.
    offset : int
        Byte position returned by a previous call (``0`` to read from the start).

    Returns
    -------
    tuple[list[dict[str, Any]], int]
        The consumed objects and updated cursor. Skip blank lines, non-objects
        and records deeper than 512 levels. Retry an invalid unterminated tail.
    """
    src = Path(path)
    try:
        with src.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()

            start = max(int(offset), 0)
            # A cursor past EOF means the file was truncated/rotated; restart so relay
            # consumers do not get stuck forever beyond the new end.
            if start > size:
                start = 0

            handle.seek(start)
            chunk = handle.read()
            end_offset = handle.tell()
    except FileNotFoundError:
        return [], offset
    except OSError:
        return [], offset

    rows: list[dict[str, Any]] = []
    if not chunk:
        return [], end_offset

    consumed_offset = start
    for raw_line in chunk.splitlines(keepends=True):
        has_newline = raw_line.endswith(b"\n") or raw_line.endswith(b"\r")
        is_tail = consumed_offset + len(raw_line) == end_offset

        # A final line without a newline that is not yet valid JSON is a partial
        # write: keep the cursor before it so it can be retried on the next poll.
        if is_tail and not has_newline:
            text = raw_line.decode("utf-8", errors="replace").strip()
            if not text:
                break
            try:
                obj = loads_document(text)
            except json.JSONDecodeError:
                break
            if isinstance(obj, dict):
                rows.append(obj)
            consumed_offset = end_offset
            break

        consumed_offset += len(raw_line)
        text = raw_line.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        try:
            obj = loads_document(text)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows, consumed_offset


def load_offset(path: str | Path) -> int:
    """Read a persisted byte cursor, returning ``0`` when absent or unreadable.

    Parameters
    ----------
    path : str | Path
        File holding a single integer cursor value.

    Returns
    -------
    int
        The stored cursor, or ``0`` on a missing/corrupt/unreadable file.
    """
    marker = Path(path)
    if not marker.exists():
        return 0
    try:
        return int(marker.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        return 0


def save_offset(path: str | Path, offset: int) -> None:
    """Persist a byte cursor (clamped to be non-negative), creating parents.

    Parameters
    ----------
    path : str | Path
        Destination cursor file.
    offset : int
        Cursor value to store; negative values are clamped to ``0``.
    """
    marker = Path(path)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(str(max(int(offset), 0)), encoding="utf-8")


def trim_jsonl_tail(path: str | Path, max_lines: int) -> int:
    """Truncate an NDJSON log to its last ``max_lines`` lines, atomically.

    The kept tail is written to a new file, closed to other accounts like the log,
    and renamed over it, so a crash mid-trim never leaves the relay log half-written:
    a reader always sees either the old log or the trimmed one. The log is read line by
    line and copied block by block, so its size does not count: a hub trims in a worker
    thread, and what one thread once took from the system does not come back.

    Parameters
    ----------
    path : str | Path
        NDJSON log to trim.
    max_lines : int
        Maximum number of trailing lines to keep. Values ``<= 0`` are a no-op.

    Returns
    -------
    int
        The number of leading lines dropped (``0`` when nothing was trimmed).
    """
    if max_lines <= 0:
        return 0
    src = Path(path)
    if not src.exists():
        return 0
    starts: deque[int] = deque(maxlen=max_lines)
    lines = offset = 0
    with src.open("rb") as handle:
        for line in handle:
            starts.append(offset)
            offset += len(line)
            lines += 1
    if lines <= max_lines:
        return 0
    replace_owner_only(src, _lines_from(src, starts[0]))
    return lines - max_lines


def _lines_from(path: Path, offset: int) -> Iterator[bytes]:
    """Yield the bytes of a log from ``offset`` on, and an end for a last line without one."""
    block = b"\n"
    with path.open("rb") as handle:
        handle.seek(offset)
        while part := handle.read(_COPY_BLOCK_BYTES):
            block = part
            yield block
    if not block.endswith(b"\n"):
        yield b"\n"


def normalize_core_command(data: dict[str, Any]) -> dict[str, Any]:
    """Map a verbose or short command spelling onto one canonical short form.

    Agents may emit commands with long keys (``payload``, ``task_id``) or the
    short relay keys (``p``, ``id``); this normaliser accepts either and returns
    the canonical short form the relay core consumes.

    Parameters
    ----------
    data : dict[str, Any]
        Raw command mapping. Must carry a command kind under ``k`` or ``kind``.

    Returns
    -------
    dict[str, Any]
        The canonical command with a ``k`` kind and kind-specific short keys.

    Raises
    ------
    ValueError
        If the kind is missing or unsupported, or a ``spawn``/``stop`` command
        omits required fields.
    """
    kind = str(data.get("k") or data.get("kind") or "").strip().lower()
    if not kind:
        raise ValueError("Missing command kind.")

    out: dict[str, Any] = {"k": kind}
    if kind == "chat":
        out["p"] = str(data.get("p") or data.get("payload") or "").strip()
        out["to"] = str(data.get("to") or data.get("target") or "all")
        return out
    if kind == "claim":
        out["id"] = str(data.get("id") or data.get("task_id") or "").strip()
        out["n"] = str(data.get("n") or data.get("note") or "")
        return out
    if kind == "release":
        out["id"] = str(data.get("id") or data.get("task_id") or "").strip()
        return out
    if kind in {"who", "state"}:
        return out
    if kind == "history":
        raw = data.get("n") if "n" in data else data.get("limit")
        if isinstance(raw, str) and raw.strip().lower() == "all":
            return {"k": "history", "n": "all"}
        try:
            out["n"] = max(1, int(raw)) if raw is not None else 20
        except (TypeError, ValueError):
            out["n"] = 20
        return out
    if kind == "task_update":
        out["id"] = str(data.get("id") or data.get("task_id") or "").strip()
        if data.get("status"):
            out["status"] = str(data.get("status"))
        if data.get("note") is not None:
            out["note"] = str(data.get("note"))
        if data.get("data_ref") is not None:
            out["data_ref"] = str(data.get("data_ref"))
        return out
    if kind in {"resource", "resource_offer"}:
        out["kind"] = str(data.get("kind") or data.get("resource_kind") or "").strip()
        out["name"] = str(data.get("name") or data.get("resource_name") or "").strip()
        capacity = safe_int(data.get("capacity", 1))
        if capacity is None:
            raise ValueError("Resource capacity is not an integer.")
        out["capacity"] = capacity
        if data.get("meta"):
            out["meta"] = data.get("meta")
        return out
    raise ValueError(f"Unsupported command kind '{kind}'.")
