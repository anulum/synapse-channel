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

from synapse_channel import cli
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


@pytest.mark.parametrize(
    ("detached", "arguments", "exit_code", "expected"),
    [
        ("stdout", ["git-claim", "--limit", "invalid"], 2, "--limit"),
        ("stderr", ["--version"], 0, "synapse-channel"),
    ],
)
def test_main_preserves_the_other_stream_after_detach(
    monkeypatch: pytest.MonkeyPatch,
    detached: str,
    arguments: list[str],
    exit_code: int,
    expected: str,
) -> None:
    """A supervisor may retain the detached buffer while CLI output continues."""
    active = "stderr" if detached == "stdout" else "stdout"
    wrapper = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    with (
        wrapper.detach() as retained,
        io.TextIOWrapper(io.BytesIO(), encoding="ascii") as output,
        monkeypatch.context() as patch,
    ):
        patch.setenv("SYNAPSE_NO_UPDATE_CHECK", "1")
        patch.setattr(sys, "argv", ["synapse", *arguments])
        patch.setattr(sys, detached, wrapper)
        patch.setattr(sys, active, output)
        with pytest.raises(SystemExit) as caught:
            cli.main()
        assert caught.value.code == exit_code
        assert getattr(sys, active) is output
        output.seek(0)
        assert expected in output.read()
        replacement = getattr(sys, detached)
        assert replacement is not wrapper
        replacement.write("discarded → ✓")
        replacement.flush()
        replacement.close()
        assert not retained.closed
        assert retained.tell() == 0


def test_main_keeps_an_open_stream_that_cannot_change_encoding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reading from an update stream prevents reconfiguration but still permits writes."""
    with (
        io.TextIOWrapper(io.BytesIO(b"x"), encoding="ascii") as stream,
        monkeypatch.context() as patch,
    ):
        assert stream.read(1) == "x"
        with pytest.raises(io.UnsupportedOperation):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        patch.setenv("SYNAPSE_NO_UPDATE_CHECK", "1")
        patch.setattr(sys, "argv", ["synapse", "--version"])
        patch.setattr(sys, "stdout", stream)
        patch.setattr(sys, "stderr", io.StringIO())
        with pytest.raises(SystemExit) as caught:
            cli.main()
        assert caught.value.code == 0
        assert sys.stdout is stream
        stream.seek(0)
        assert stream.read().startswith("xsynapse-channel ")
