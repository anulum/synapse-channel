# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — closed standard streams are replaced by a discarding stand-in
"""Pin the stand-in that replaces a closed standard output or error."""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

import pytest

from synapse_channel.console_streams import (
    discarding_text_stream,
    replace_closed_standard_streams,
)


def test_the_stand_in_accepts_text_and_keeps_nothing() -> None:
    """Writes succeed and report their length; there is no descriptor and no terminal."""
    stream = discarding_text_stream()
    try:
        assert stream.write("tick → ✓\n") == len("tick → ✓\n")
        stream.flush()
        assert stream.writable()
        assert not stream.isatty()
        with pytest.raises(io.UnsupportedOperation):
            stream.fileno()
    finally:
        stream.close()


def test_a_closed_stdout_is_replaced_and_an_open_stderr_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the closed stream is swapped; the open one keeps its identity."""
    closed = (tmp_path / "stdout.txt").open("w", encoding="utf-8")
    closed.close()
    stderr = (tmp_path / "stderr.txt").open("w", encoding="utf-8")
    try:
        monkeypatch.setattr(sys, "stdout", closed)
        monkeypatch.setattr(sys, "stderr", stderr)
        replace_closed_standard_streams()
        replaced = sys.stdout
        assert replaced is not closed
        assert not replaced.closed
        assert sys.stderr is stderr
        print("discarded")
        replaced.close()
    finally:
        stderr.close()


def test_a_closed_stderr_is_replaced_and_a_missing_stream_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A closed standard error is swapped; a stream the interpreter never gave stays None."""
    closed = (tmp_path / "stderr.txt").open("w", encoding="utf-8")
    closed.close()
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", closed)
    replace_closed_standard_streams()
    assert sys.stdout is None
    replaced = sys.stderr
    assert replaced is not closed
    replaced.close()


def test_a_parser_builds_once_a_closed_stdout_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the stand-in in place, argparse can build a parser and print plain help.

    A colour-capable terminal is declared, so Python 3.14's argparse really asks
    the stream whether it is a terminal instead of deciding from the environment.
    """
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("PYTHON_COLORS", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    closed = (tmp_path / "stdout.txt").open("w", encoding="utf-8")
    closed.close()
    monkeypatch.setattr(sys, "stdout", closed)
    replace_closed_standard_streams()
    replaced = sys.stdout
    try:
        parser = argparse.ArgumentParser(prog="probe")
        parser.add_argument("--flag")
        parser.print_help()
    finally:
        replaced.close()
