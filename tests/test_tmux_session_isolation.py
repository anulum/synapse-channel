# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the test session's tmux server is its own
"""Prove that tests reach a private tmux server, never the one of the shell running them."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import uuid
from pathlib import Path

from hang_guard import HANG_GUARD_SECONDS


def test_the_session_reaches_only_a_private_tmux_server() -> None:
    """Tmux commands from a test land on a server in an owner-only directory made for this run.

    The run may start inside a pane of a shared server, with ``TMUX`` and
    ``TMUX_PANE`` naming it. The session fixture drops both and points
    ``TMUX_TMPDIR`` at a fresh directory, so a session a test creates with the
    plain default socket exists only on the private server.
    """
    assert "TMUX" not in os.environ
    assert "TMUX_PANE" not in os.environ
    private = Path(os.environ["TMUX_TMPDIR"])
    assert private.parent == Path("/tmp")
    assert private.name.startswith("syn-tmux-")
    assert stat.S_IMODE(private.stat().st_mode) == 0o700
    tmux = shutil.which("tmux")
    if tmux is None:
        return
    name = f"isolation-{uuid.uuid4().hex[:12]}"
    subprocess.run(
        [tmux, "new-session", "-d", "-s", name, "sleep 600"],
        capture_output=True,
        check=True,
        timeout=HANG_GUARD_SECONDS,
    )
    try:
        server = private / f"tmux-{os.getuid()}" / "default"
        assert server.is_socket()
        listed = subprocess.run(
            [tmux, "-S", str(server), "list-sessions", "-F", "#{session_name}"],
            capture_output=True,
            check=True,
            text=True,
            timeout=HANG_GUARD_SECONDS,
        )
        assert name in listed.stdout.split()
    finally:
        subprocess.run(
            [tmux, "kill-session", "-t", name],
            capture_output=True,
            check=False,
            timeout=HANG_GUARD_SECONDS,
        )
