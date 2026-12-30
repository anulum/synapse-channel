# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests of the owner-local rows about the wakes of a waiter
"""A row says what woke a waiter; the wake itself never changes."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from _platform_caps import requires_posix_mode_bits
from cli_e2e_helpers import WAIT_FOR_THE_HUB, CliResult, isolated_hub, run_cli
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.persistence import EventStore
from synapse_channel.wake_observations import (
    WAKE_OBSERVATION_SCHEMA,
    WAKE_OBSERVATIONS_DIR_ENV,
    append_observation,
    observation_file,
    observation_row,
)

SEAT, WAITER, PEER = "ALPHA/claude-1", "ALPHA/claude-1-rx", "BETA/codex-2"
AT = datetime(2026, 12, 30, 20, 15, 1, 250_000, tzinfo=timezone(timedelta(hours=1)))


def row_of(*messages: dict[str, Any], connection: str = WAITER) -> dict[str, Any]:
    """Return a row for ``messages`` as the waiter writes it."""
    return observation_row(
        messages, waiter=SEAT, connection=connection, capability="passive", hub_id="syn-1", at=AT
    )


def rows_in(path: Path) -> list[dict[str, Any]]:
    """Return every whole row of a file."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_a_row_names_the_messages_and_never_their_text() -> None:
    row = row_of(
        {"seq": 7, "sender": PEER, "notice": True, "payload": "the text stays out"},
        {"seq": 9, "sender": PEER, "payload": "this too"},
    )
    assert row == {
        "schema": WAKE_OBSERVATION_SCHEMA,
        "at": "2026-12-30T19:15:01.250+00:00",
        "waiter": SEAT,
        "connection": WAITER,
        "capability": "passive",
        "hub_id": "syn-1",
        "messages": [
            {"seq": 7, "sender": PEER, "mark": "notice"},
            {"seq": 9, "sender": PEER, "mark": "unmarked"},
        ],
        "only_notices": False,
    }


@pytest.mark.parametrize("seq", [None, True, "7", 7.0])
def test_a_message_without_a_usable_number_is_written_without_one(seq: object) -> None:
    row = row_of({"seq": seq, "sender": PEER, "notice": True})
    assert row["messages"] == [{"seq": None, "sender": PEER, "mark": "notice"}]
    assert row["only_notices"] is True


def test_each_connection_has_a_file_of_its_own(tmp_path: Path) -> None:
    names = [WAITER, "ALPHA/claude-1_rx", "ALPHA-claude-1-rx", "../../outside", "/", "x" * 300]
    files = {observation_file(tmp_path, name) for name in names}
    assert len(files) == len(names)
    assert {file.parent for file in files} == {tmp_path}
    assert all(len(file.name) < 120 for file in files)


def test_rows_are_appended_in_a_folder_that_only_the_owner_reads(tmp_path: Path) -> None:
    folder = tmp_path / "new" / "rows"
    first = append_observation(folder, row_of({"seq": 1, "sender": PEER}))
    second = append_observation(folder, row_of({"seq": 2, "sender": PEER, "notice": True}))
    assert first == second == observation_file(folder, WAITER)
    assert [row["messages"][0]["seq"] for row in rows_in(first)] == [1, 2]
    if sys.platform != "win32":
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
        assert stat.S_IMODE(first.stat().st_mode) == 0o600


def test_a_row_after_a_torn_one_stays_readable(tmp_path: Path) -> None:
    path = append_observation(tmp_path / "rows", row_of({"seq": 1, "sender": PEER}))
    with path.open("ab") as handle:
        handle.write(b'{"schema":"synapse.wake-obs')
    append_observation(tmp_path / "rows", row_of({"seq": 3, "sender": PEER}))
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["messages"][0]["seq"] for line in (lines[0], lines[2])] == [1, 3]
    assert len(lines) == 3


@requires_posix_mode_bits
def test_a_row_that_fits_only_in_part_is_an_error_and_costs_no_other_row(tmp_path: Path) -> None:
    folder = tmp_path / "rows"
    program = """
import json, resource, sys
from pathlib import Path
from synapse_channel.wake_observations import append_observation, observation_file
folder, row = Path(sys.argv[1]), json.loads(sys.argv[2])
size = append_observation(folder, row).stat().st_size
hard = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
resource.setrlimit(resource.RLIMIT_FSIZE, (size + 9, hard))
try:
    append_observation(folder, row)
except OSError as error:
    print(error)
resource.setrlimit(resource.RLIMIT_FSIZE, (hard, hard))
append_observation(folder, row)
"""
    row = row_of({"seq": 1, "sender": PEER, "notice": True})
    done = subprocess.run(
        [sys.executable, "-c", program, str(folder), json.dumps(row)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=HANG_GUARD_SECONDS,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout == "the row was not written whole\n"
    file = observation_file(folder, WAITER)
    lines = file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 and stat.S_IMODE(file.stat().st_mode) == 0o600
    assert [json.loads(line) for line in (lines[0], lines[2])] == [row, row]


def observe(folder: Path, *, seat: str, sender: str) -> subprocess.CompletedProcess[str]:
    """Observe one wake in a process whose environment names ``folder``."""
    program = """
import json, sys
from synapse_channel.wake_observations import observe_wake
seat, sender = json.loads(sys.argv[1])
message = {"seq": 1, "sender": sender, "notice": True, "payload": "a private sentence"}
observe_wake([message], waiter=seat, connection=f"{seat}-rx", capability="passive", hub_id="syn-1")
"""
    return subprocess.run(
        [sys.executable, "-c", program, json.dumps([seat, sender])],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, WAKE_OBSERVATIONS_DIR_ENV: str(folder)},
        timeout=HANG_GUARD_SECONDS,
    )


def test_a_folder_that_cannot_be_made_is_reported_and_the_wake_goes_on(tmp_path: Path) -> None:
    taken = tmp_path / "file"
    taken.write_text("not a folder", encoding="utf-8")
    done = observe(taken, seat=SEAT, sender=PEER)
    assert (done.returncode, done.stdout) == (0, "")
    assert done.stderr == "synapse-wait: this wake was not written to its observations\n"
    assert taken.read_text(encoding="utf-8") == "not a folder"


def test_a_name_with_half_of_a_character_pair_costs_no_wake(tmp_path: Path) -> None:
    folder, seat, sender = tmp_path / "rows", "ALPHA/\ud800", "BETA/\udfff"
    done = observe(folder, seat=seat, sender=sender)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
    (row,) = rows_in(observation_file(folder, f"{seat}-rx"))
    assert (row["waiter"], row["messages"][0]["sender"]) == (seat, sender)


def send(uri: str, text: str, *marks: str, env: dict[str, str] | None = None) -> CliResult:
    """Send one directed message through the real command."""
    return run_cli(
        "send", "--name", PEER, "--target", SEAT, "--wait-seconds", "0", *marks,
        *WAIT_FOR_THE_HUB, text, uri=uri, env=env,
    )  # fmt: skip


def wake(uri: str, env: dict[str, str] | None = None) -> CliResult:
    """Let the real waiter surface everything that the hub kept for the seat."""
    return run_cli(
        "arm", "--name", WAITER, "--for", SEAT, "--mailbox", "--since", "0", "--max-wakes", "1",
        "--wake-jitter", "0", uri=uri, env=env,
    )  # fmt: skip


def test_the_marks_travel_to_the_waiter_and_its_wake_stays_the_same(tmp_path: Path) -> None:
    folder = tmp_path / "rows"
    observed = {WAKE_OBSERVATIONS_DIR_ENV: str(folder)}
    with isolated_hub(tmp_path) as hub:
        uri = hub.uri
        send(uri, "first landed", "--notice")
        send(uri, "second landed", "--notice")
        before, watched = wake(uri), wake(uri, observed)
        unmarked = send(uri, "is this right?", env=observed)
        asked = send(uri, "please read it", "--expect-ack", env=observed)
        after = wake(uri, observed)
    store = EventStore(hub.db_path)
    try:
        sent = [event for event in store.read_since(0) if event.kind == "chat"]
    finally:
        store.close()
    assert before.returncode == watched.returncode == after.returncode == 0
    assert before.stdout == watched.stdout
    assert before.stdout.count("landed") == 2
    assert not before.stderr.count("observations")
    assert [event.payload.get("notice") for event in sent] == [True, True, None, None]
    assert [event.payload.get("ack_requested") for event in sent] == [None, None, None, True]
    assert "no mark; add --expect-ack" in unmarked.stderr
    assert "no mark" not in asked.stderr
    (file,) = folder.iterdir()
    first, second = rows_in(file)
    numbers = [event.seq for event in sent]
    assert [entry["seq"] for entry in first["messages"]] == numbers[:2]
    assert first["only_notices"] is True
    assert [entry["seq"] for entry in second["messages"]] == numbers
    assert [entry["mark"] for entry in second["messages"]] == [
        "notice", "notice", "unmarked", "asks",
    ]  # fmt: skip
    assert second["only_notices"] is False
    assert first["waiter"] == SEAT and first["connection"] == WAITER
    assert "landed" not in file.read_text(encoding="utf-8")


@pytest.mark.parametrize("other", ["--expect-ack", "--priority"])
def test_a_notice_cannot_ask_for_attention(other: str) -> None:
    refused = send("ws://127.0.0.1:9", "both at once", "--notice", other)
    assert refused.returncode == 1
    assert refused.stdout.startswith("--notice expects nothing of the receiver")


def test_the_time_of_a_row_is_the_same_moment_in_utc() -> None:
    row = observation_row(
        [], waiter=SEAT, connection=WAITER, capability="passive", hub_id="", at=AT.astimezone(UTC)
    )
    assert row["at"] == "2026-12-30T19:15:01.250+00:00"
    assert row["messages"] == [] and row["only_notices"] is False
