# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — stand-ins for standard streams a command was started with closed
"""Replace a closed or detached standard output or error with a stream that discards.

A command can be started with its standard output already closed, for example
by a supervisor that closed the output file. Writing to that stream raises
:class:`ValueError`, and from Python 3.14 even building an
:class:`argparse.ArgumentParser` does: the parser asks whether standard output
is a terminal before it decides on coloured help, and the closed stream answers
with that error. The command then dies before it can parse its arguments or
report a usage error on the still-open standard error.

A supervisor can also detach a text wrapper to keep its binary buffer. Even
checking whether that wrapper is closed raises ValueError. The console entry
point leaves the retained buffer alone and replaces the unusable wrapper with
a text stream whose writes succeed and are dropped. The stand-in holds no file
descriptor, keeps nothing in memory, and reports itself as no terminal, so
argparse decides on plain help.
"""

from __future__ import annotations

import io
import sys
from typing import Any

__all__ = ["discarding_text_stream", "replace_closed_standard_streams"]


class _DiscardingSink(io.RawIOBase):
    """A raw byte sink that accepts every write and keeps none of it."""

    def writable(self) -> bool:
        """Report the sink as writable, so text streams accept it."""
        return True

    def write(self, data: Any, /) -> int:
        """Accept ``data`` and drop it.

        Parameters
        ----------
        data : Any
            Bytes-like data, counted and discarded.

        Returns
        -------
        int
            The number of bytes accepted: all of them.
        """
        return memoryview(data).nbytes


def discarding_text_stream() -> io.TextIOWrapper:
    """Return a UTF-8 text stream whose writes succeed and are dropped.

    Returns
    -------
    io.TextIOWrapper
        A stream with no file descriptor and no terminal.
    """
    return io.TextIOWrapper(
        io.BufferedWriter(_DiscardingSink()),
        encoding="utf-8",
        errors="backslashreplace",
        write_through=True,
    )


def _unusable(stream: object) -> bool:
    """Detect detached text wrappers without accessing their former buffer."""
    if isinstance(stream, io.TextIOWrapper):
        try:
            return stream.closed
        except ValueError:
            return True
    return bool(getattr(stream, "closed", False))


def replace_closed_standard_streams() -> None:
    """Replace closed or detached output streams with discarding streams.

    An open stream, or one the interpreter never provided (``None``), is left
    exactly as it is.
    """
    if _unusable(sys.stdout):
        sys.stdout = discarding_text_stream()
    if _unusable(sys.stderr):
        sys.stderr = discarding_text_stream()
