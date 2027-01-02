# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — what the calling thread asks of the file system
"""Observe the real file calls of one thread, such as the one that serves a hub."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType
from typing import Any

FILE_CALLS = frozenset({"stat", "lstat", "open", "open_code", "scandir"})
"""The functions of the interpreter that look at a file or open one."""


@contextmanager
def file_calls() -> Iterator[list[str]]:
    """Note each of :data:`FILE_CALLS` that this thread makes; other threads stay unseen.

    Yields
    ------
    list[str]
        The names of the functions called so far, in order.
    """
    calls: list[str] = []

    def note(_frame: FrameType, event: str, called: Any) -> None:
        name = getattr(called, "__name__", "")
        if event == "c_call" and name in FILE_CALLS:
            calls.append(name)

    sys.setprofile(note)
    try:
        yield calls
    finally:
        sys.setprofile(None)
