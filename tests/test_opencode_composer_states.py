# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — native foreground and typed attachment wake boundaries
"""Exercise foreground work, native file mentions and a full disk before wake admission."""

from __future__ import annotations

import json
import sqlite3
import threading
import urllib.error
import urllib.request
from collections.abc import Sequence
from contextlib import ExitStack, closing
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

import pytest

from _platform_caps import requires_linux, requires_posix_mode_bits
from fixtures.opencode.composer import native_composer
from fixtures.opencode.llm import ScriptedLlmServer
from full_disk import no_room_for_files
from synapse_channel.agent_tmux import (
    inject_wake,
    start_session,
    status,
)
from synapse_channel.agent_tmux_registry import registry_path
from synapse_channel.agent_tmux_types import run_tmux_command
from synapse_channel.opencode_composer_probe import footer_is_probeable, profile_directory


def test_unreleased_foreground_provider_response_has_a_finite_deadline() -> None:
    """A failed release cannot leave the real HTTP fixture or its teardown hanging."""
    with ScriptedLlmServer() as provider:
        provider.enqueue_text("must not be emitted", release=threading.Event())
        request = urllib.request.Request(
            provider.url + "/chat/completions",
            data=json.dumps({"messages": [{"role": "user", "content": "held request"}]}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(request, timeout=15)
        refused.value.close()
        assert refused.value.code == 504
        assert len(provider.prompt_requests) == 1


def test_busy_native_turn_defers_and_coalesces_wakes_until_completion(tmp_path: Path) -> None:
    """A real outstanding model request receives no editor or submission keys."""
    with native_composer(tmp_path) as native:
        native.seed()
        release = threading.Event()
        native.provider.enqueue_text("OWNED_FOREGROUND_COMPLETED", release=release)
        native.text("Reply OWNED_FOREGROUND_COMPLETED without tools.")
        native.keys("Enter")
        try:
            native.wait(
                lambda: len(native.provider.prompt_requests) == 2 and "interrupt" in native.screen()
            )
            request = profile_directory(native.config) / "request.json"
            original = request.read_bytes()
            assert status(native.config).pane_state == "blocked"
            for _ in range(2):
                deferred = inject_wake(native.config)
                assert deferred.returncode == 0 and not deferred.injected, deferred.detail
                assert request.read_bytes() == original
                assert len(native.provider.prompt_requests) == 2
                assert json.loads(registry_path(native.config).read_text())["pending_wake"]
        finally:
            release.set()
        native.wait(
            lambda: (
                "OWNED_FOREGROUND_COMPLETED" in native.screen()
                and "interrupt" not in native.screen()
            )
        )
        native.provider.enqueue_text("COALESCED_BUSY_WAKE_COMPLETED")
        delivered = inject_wake(native.config)
        assert delivered.returncode == 0 and delivered.injected, delivered.detail
        native.wait_requests(3)
        record = json.loads(registry_path(native.config).read_text())
        assert not record["pending_wake"] and not record["wake_prompt_staged"]


def test_file_picker_and_typed_attachment_survive_a_refused_wake(tmp_path: Path) -> None:
    """A native file part stays bound through refusal and the owner's explicit submit."""
    with native_composer(tmp_path) as native:
        content = "NATIVE_OWNED_FILE_CONTENT_qualification\n"
        attachment = native.config.cwd / "owned-note.txt"
        attachment.write_text(content)
        native.seed()
        request = profile_directory(native.config) / "request.json"
        original = request.read_bytes()
        native.text("@owned-note")
        native.wait(lambda: "owned-note.txt" in native.screen())
        picker = inject_wake(native.config)
        assert picker.returncode == 0 and not picker.injected, picker.detail
        assert request.read_bytes() == original, native.screen()
        assert len(native.provider.prompt_requests) == 1
        native.keys("Enter")
        native.wait(lambda: "@owned-note.txt" in native.screen())
        native.text("Reply FILE_ATTACHMENT_COMPLETED without tools.")
        native.wait(lambda: footer_is_probeable(native.screen()))
        before = native.readback()
        refused = inject_wake(native.config)
        assert refused.returncode == 0 and not refused.injected, refused.detail
        assert native.readback() == before
        assert len(native.provider.prompt_requests) == 1
        native.provider.enqueue_text("FILE_ATTACHMENT_COMPLETED")
        native.keys("Enter")
        native.wait_requests(2)
        database = tmp_path / "home/.local/share/opencode/opencode.db"
        assert database.is_file()
        with (
            closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection,
            connection,
        ):
            parts = [json.loads(row[0]) for row in connection.execute("SELECT data FROM part")]
        files = [part for part in parts if part.get("type") == "file"]
        assert len(files) == 1, parts
        assert files[0]["url"] == attachment.as_uri()
        assert files[0]["source"]["text"]["value"] == "@owned-note.txt"
        requests = list(native.provider.prompt_requests)
        assert len(requests) == 2
        assert content.strip() in json.dumps(requests[-1])


@requires_linux
def test_a_disk_that_fills_before_the_paste_defers_the_native_wake(tmp_path: Path) -> None:
    """The stage document fails for want of room: nothing is typed, and the wake is kept."""
    with native_composer(tmp_path) as native, ExitStack() as outage:
        native.seed()

        def fill_the_disk(args: Sequence[str], **kwargs: Any) -> CompletedProcess[str]:
            done = run_tmux_command(args, **kwargs)
            if args[1] == "set-buffer":
                outage.enter_context(no_room_for_files())
            return done

        deferred = inject_wake(native.config, runner=fill_the_disk)
        assert deferred.returncode == 0 and not deferred.injected
        assert deferred.detail == "wake deferred: the native profile cannot be written for now"
        assert "Synapse wake for" not in native.screen()
        assert not json.loads(registry_path(native.config).read_text())["pending_wake"]

        outage.close()
        assert start_session(native.config).returncode == 0  # it writes the entry of its pane
        record = json.loads(registry_path(native.config).read_text())
        assert record["pending_wake"] and not record["wake_prompt_staged"]
        native.provider.enqueue_text("DEFERRED_WAKE_COMPLETED")
        delivered = inject_wake(native.config)
        assert delivered.returncode == 0 and delivered.injected, delivered.detail
        native.wait_requests(2)
        assert not json.loads(registry_path(native.config).read_text())["pending_wake"]


@requires_posix_mode_bits
def test_a_profile_that_refuses_writes_for_good_is_an_error_and_types_nothing(
    tmp_path: Path,
) -> None:
    """Only storage that may have room again defers a wake; the caller learns of the rest."""
    with native_composer(tmp_path) as native, ExitStack() as locked:
        native.seed()
        profile = profile_directory(native.config)

        def lock_the_profile(args: Sequence[str], **kwargs: Any) -> CompletedProcess[str]:
            done = run_tmux_command(args, **kwargs)
            if args[1] == "set-buffer":
                locked.callback(profile.chmod, profile.stat().st_mode & 0o777)
                profile.chmod(0o500)
            return done

        with pytest.raises(PermissionError):
            inject_wake(native.config, runner=lock_the_profile)
        assert "Synapse wake for" not in native.screen()
        assert len(native.provider.prompt_requests) == 1
