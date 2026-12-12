# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — native editor publication and concurrent file changes
"""Exercise native readback with real file changes at reproducible I/O boundaries."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from fixtures.opencode.composer import native_composer
from synapse_channel.opencode_composer_files import (
    DRAFT_LIMIT,
    ComposerError,
    probe_lock,
    publish_readback,
    read_document,
    read_native_draft,
    write_document,
)
from synapse_channel.opencode_composer_probe import profile_directory


@contextmanager
def _after_operation(operation: object, change: Callable[[], None]) -> Iterator[None]:
    """Perform one real competing write after the first successful matching system call."""
    previous = sys.getprofile()
    changed = False

    def change_once() -> None:
        """Disarm the observer before the competing writer performs its own I/O."""
        nonlocal changed
        sys.setprofile(None)
        change()
        changed = True

    try:
        # Python suspends tracing in profile hooks. Run the writer under
        # the caller's normal tracing so the competing operation is observable.
        sys.setprofile(
            lambda _frame, event, argument: (
                sys.call_tracing(change_once, ())
                if event == "c_return" and argument is operation
                else None
            )
        )
        yield
    finally:
        sys.setprofile(previous)
    assert changed


@pytest.mark.parametrize(
    ("suffix", "reason"),
    [(b" continued", "changed during readback"), (b"x" * DRAFT_LIMIT, "exceeds its bound")],
    ids=["edited", "oversize"],
)
def test_export_growth_during_read_is_refused(tmp_path: Path, suffix: bytes, reason: str) -> None:
    """A late append must not become part of a supposedly stable observation."""
    temporary = tmp_path / "tmp"
    temporary.mkdir(mode=0o700)
    path = temporary / "42.md"
    original = b"initial text"
    path.write_bytes(original)

    def append_text() -> None:
        """Change the export through an independent file descriptor."""
        with path.open("ab") as stream:
            stream.write(suffix)

    with _after_operation(os.read, append_text), pytest.raises(ComposerError, match=reason):
        read_native_draft(tmp_path, path)
    assert path.read_bytes() == original + suffix


def test_late_native_observation_cannot_replace_the_next_readback(tmp_path: Path) -> None:
    """A delayed publisher must leave the latest native observation and draft intact."""
    with native_composer(tmp_path) as native:
        native.seed()
        root = profile_directory(native.config)
        native.paste("draft π")
        assert native.readback().matches("draft π")
        original = read_document(root / "request.json")
        response = read_document(root / "response.json")
        native.paste(" continued")
        assert native.readback().matches("draft π continued")
        latest = read_document(root / "request.json")
        saved = (root / "response.json").read_bytes()
        assert latest["nonce"] != original["nonce"]
        # The replacement happens after the old response has reached disk.
        # A check before staging would incorrectly admit the old observation.
        write_document(root, "request.json", original)
        with (
            _after_operation(os.fsync, lambda: write_document(root, "request.json", latest)),
            pytest.raises(ComposerError, match="replaced or expired"),
        ):
            publish_readback(root, original, response)
        with pytest.raises(ComposerError, match="does not match"):
            publish_readback(root, latest, response)
        with probe_lock(root, name="publication.lock"):
            with pytest.raises(ComposerError, match="another native composer probe"):
                write_document(root, "request.json", original)
            with pytest.raises(ComposerError, match="another native composer probe"):
                publish_readback(root, original, response)
        assert read_document(root / "request.json") == latest
        request = dict(original, deadline_ns=time.monotonic_ns() + 4_000_000_000)
        changed = dict(request, pane_pid=float(str(original["pane_pid"])))
        write_document(root, "request.json", changed)
        with pytest.raises(ComposerError, match="replaced or expired"):
            publish_readback(root, request, response)
        for expired in (time.monotonic_ns() - 1, True):
            late = dict(original, deadline_ns=expired)
            write_document(root, "request.json", late)
            with pytest.raises(ComposerError, match="replaced or expired"):
                publish_readback(root, late, response)
        assert (root / "response.json").read_bytes() == saved
        assert not list(root.glob(".probe-*"))
        assert native.readback().matches("draft π continued")
        assert len(native.provider.prompt_requests) == 1
