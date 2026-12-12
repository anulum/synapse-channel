# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — configuration-only active waker CLI lifecycle
"""Verify configuration changes in a disposable home without starting a service."""

from __future__ import annotations

from pathlib import Path

import pytest

from _platform_caps import requires_linux
from home_redirect import bind_home
from synapse_channel.cli import main
from synapse_channel.waker_config import load_waker_config, waker_config_path

pytestmark = requires_linux
IDENTITY = "repo/codex-1"


def test_cli_reconfiguration_keeps_readback_until_explicitly_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Use the real unit formatter and persist only compatible configuration changes."""
    bind_home(monkeypatch, tmp_path)
    args = [
        "waker",
        "install",
        "--identity",
        IDENTITY,
        "--session",
        "repo-codex-1",
        "--cwd",
        str(tmp_path),
        "--synapse-bin",
        "/usr/bin/synapse",
        "--agent-command",
    ]
    mini = [*args, "opencode --mini"]
    assert main(mini) == 0
    initial = load_waker_config(IDENTITY, home=tmp_path)
    assert initial.generation == 1
    assert initial.opencode_editor_readback is False

    assert main([*mini, "--opencode-editor-readback"]) == 0
    enabled = load_waker_config(IDENTITY, home=tmp_path)
    assert enabled.generation == 2
    assert enabled.agent_tmux_config().opencode_editor_readback is True

    assert main(mini) == 0
    preserved = load_waker_config(IDENTITY, home=tmp_path)
    assert preserved.generation == 3
    assert preserved.opencode_editor_readback is True
    path = waker_config_path(IDENTITY, home=tmp_path)
    unit = tmp_path / ".config/systemd/user/synapse-waker@.service"
    previous_config, previous_unit = path.read_bytes(), unit.read_bytes()
    capsys.readouterr()

    assert main([*args, "codex"]) == 1
    failure = capsys.readouterr()
    assert "requires an opencode --mini command" in failure.out + failure.err
    assert path.read_bytes() == previous_config
    assert unit.read_bytes() == previous_unit

    assert main([*args, "codex", "--no-opencode-editor-readback"]) == 0
    switched = load_waker_config(IDENTITY, home=tmp_path)
    assert switched.generation == 4
    assert switched.agent_command == ("codex",)
    assert switched.agent_tmux_config().opencode_editor_readback is False
