# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the session ledger's placement adapters
"""Placement adapters: the host's choice, kitty's layout read, and windows opened again.

The kitty layouts are built in the shape ``kitty @ ls`` gives (kitty 0.32.2),
with made-up names.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core import process_launch
from synapse_channel.ledger_placement import (
    DEFAULT_SOCKET,
    NO_PLACEMENT,
    Placement,
    attach_argv,
    kitty_layout,
    kitty_pids,
    load_placement,
    open_seats,
    placement_path,
    run_kitty,
    seat_placements,
    window_name,
)

HOST = "ws"
KITTY = Placement("kitty")
ARGVS: dict[int, Sequence[str]] = {
    900: ("/usr/bin/kitty", "--class", "Seats-A"),
    901: ("kitty", "+kitten", "icat"),  # a kitten, not a kitty
    902: ("vim",),
    903: (),
    904: ("kitty",),
}
LAYOUT: list[dict[str, Any]] = [
    {
        "id": 1,
        "wm_name": "Seats-A",
        "wm_class": "Seats-A",
        "tabs": [
            {
                "id": 11,
                "title": "P · a",
                "windows": [
                    {
                        "id": 101,
                        "pid": 5001,
                        "foreground_processes": [
                            "not a process",
                            {"pid": 5002, "cmdline": ["tmux", "attach-session", "-t", "x"]},
                        ],
                    }
                ],
            },
            {"id": 12, "title": "P · b", "windows": [{"id": 102, "pid": 5003}, "not a window"]},
            "not a tab",
        ],
    },
    {"id": 2, "wm_name": "", "wm_class": "", "tabs": [{"id": 21, "windows": [{"pid": 6001}]}]},
]
CLIENTS = {5002: "synapse-P_a", 5003: "synapse-P_b", 6001: "synapse-P_c", 7000: "synapse-P_d"}


class Kitty:
    """Answers ``kitty @``: a layout per kitty process for ``ls``, a code for ``launch``."""

    def __init__(
        self,
        layouts: Mapping[int, object] | None = None,
        *,
        launch_code: int = 0,
        raises: BaseException | None = None,
    ) -> None:
        self.layouts = layouts if layouts is not None else {900: LAYOUT}
        self.launch_code = launch_code
        self.raises = raises
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], *, timeout: float) -> process_launch.CompletedProcess[str]:
        self.calls.append(args)
        assert timeout > 0
        if self.raises is not None:
            raise self.raises
        if args[4] == "launch":
            return process_launch.CompletedProcess(args, self.launch_code, "", "")
        socket = args[3]
        pid = int(socket.rsplit("-", 1)[1]) if socket.startswith("unix:@kitty-") else 900
        layout = self.layouts.get(pid)
        if layout is None:
            return process_launch.CompletedProcess(args, 1, "", "no such socket")
        text = layout if isinstance(layout, str) else json.dumps(layout)
        return process_launch.CompletedProcess(args, 0, text, "")


# --- the host's choice ---------------------------------------------------------------------


def test_the_file_lies_in_the_users_configuration() -> None:
    assert placement_path({"XDG_CONFIG_HOME": "/cfg"}) == Path("/cfg/synapse/placement.json")
    assert placement_path({"XDG_CONFIG_HOME": "rel", "HOME": "/h"}) == Path(
        "/h/.config/synapse/placement.json"
    )
    assert placement_path({}) is None


def test_no_file_or_no_entry_means_no_adapter(tmp_path: Path) -> None:
    assert load_placement(None, HOST) is NO_PLACEMENT
    assert load_placement(tmp_path / "placement.json", HOST) is NO_PLACEMENT
    path = tmp_path / "placement.json"
    path.write_text(json.dumps({"hosts": {"other": {"adapter": "kitty"}}}), encoding="utf-8")
    assert load_placement(path, HOST) == Placement("none", DEFAULT_SOCKET)


def test_a_host_chooses_kitty_and_its_socket(tmp_path: Path) -> None:
    path = tmp_path / "placement.json"
    entry = {"adapter": "kitty", "socket": "unix:/run/user/1000/kitty"}
    path.write_text(json.dumps({"hosts": {HOST: entry}}), encoding="utf-8")
    assert load_placement(path, HOST) == Placement("kitty", "unix:/run/user/1000/kitty")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{", "cannot be read"),
        ("[]", "a 'hosts' object"),
        (json.dumps({"hosts": {HOST: []}}), f"hosts.{HOST} must be an object"),
        (json.dumps({"hosts": {HOST: {"window": "x"}}}), "unknown key: window"),
        (json.dumps({"hosts": {HOST: {"adapter": "wezterm"}}}), "one of kitty, none"),
        (json.dumps({"hosts": {HOST: {"socket": 7}}}), "a kitty address"),
        (json.dumps({"hosts": {HOST: {"socket": "/tmp/kitty"}}}), "a kitty address"),
        (json.dumps({"hosts": {HOST: {"socket": "unix:@a\nb"}}}), "a kitty address"),
        (json.dumps({"hosts": {HOST: {"socket": "unix:" + "x" * 300}}}), "a kitty address"),
    ],
)
def test_a_file_not_as_described_is_refused(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "placement.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_placement(path, HOST)


# --- reading kitty -------------------------------------------------------------------------


def test_only_kitty_processes_are_asked_never_a_kitten() -> None:
    assert kitty_pids(ARGVS) == [900, 904]


def test_a_kitty_that_does_not_answer_gives_no_layout() -> None:
    assert kitty_layout(900, KITTY, Kitty()) == [item for item in LAYOUT]
    assert kitty_layout(904, KITTY, Kitty()) == []  # no socket answers
    assert kitty_layout(900, KITTY, Kitty({900: "not json"})) == []
    assert kitty_layout(900, KITTY, Kitty({900: {"not": "a list"}})) == []
    assert kitty_layout(900, KITTY, Kitty({900: [1, {"tabs": []}]})) == [{"tabs": []}]
    assert kitty_layout(900, KITTY, Kitty(raises=OSError("no kitty"))) == []
    timeout = process_launch.TimeoutExpired(["kitty"], 5)
    assert kitty_layout(900, KITTY, Kitty(raises=timeout)) == []


def test_each_kitty_is_asked_on_its_own_socket() -> None:
    kitty = Kitty()
    kitty_layout(900, Placement("kitty", "unix:@kitty-{kitty_pid}"), kitty)
    kitty_layout(900, Placement("kitty", "tcp:localhost:5000"), kitty)
    assert kitty.calls == [
        ["kitty", "@", "--to", "unix:@kitty-900", "ls"],
        ["kitty", "@", "--to", "tcp:localhost:5000", "ls"],
    ]


def test_a_window_is_known_by_its_name_or_its_class_or_its_kitty() -> None:
    assert window_name({"wm_name": "A", "wm_class": "B"}, 9) == "A"
    assert window_name({"wm_name": "", "wm_class": "B"}, 9) == "B"
    assert window_name({"wm_name": None}, 9) == "kitty-9"


def test_each_session_a_kitty_window_shows_gets_its_place() -> None:
    places = seat_placements(ARGVS, CLIENTS, KITTY, Kitty())
    assert places == {
        "synapse-P_a": {"adapter": "kitty", "os_window": "Seats-A", "tab": 0, "tab_title": "P · a"},
        "synapse-P_b": {"adapter": "kitty", "os_window": "Seats-A", "tab": 1, "tab_title": "P · b"},
        "synapse-P_c": {"adapter": "kitty", "os_window": "kitty-900", "tab": 0, "tab_title": ""},
    }


def test_a_session_shown_twice_keeps_its_first_place() -> None:
    twice = {900: LAYOUT, 904: [{"wm_name": "Seats-B", "tabs": LAYOUT[0]["tabs"]}]}
    places = seat_placements(ARGVS, CLIENTS, KITTY, Kitty(twice))
    assert places["synapse-P_a"]["os_window"] == "Seats-A"


def test_nothing_is_read_without_the_kitty_adapter_or_a_client() -> None:
    kitty = Kitty()
    assert seat_placements(ARGVS, CLIENTS, NO_PLACEMENT, kitty) == {}
    assert seat_placements(ARGVS, {}, KITTY, kitty) == {}
    assert kitty.calls == []


def test_the_production_runner_keeps_the_output_as_text() -> None:
    done = run_kitty([sys.executable, "-c", "print('layout')"], timeout=HANG_GUARD_SECONDS)
    assert (done.returncode, done.stdout) == (0, "layout\n")


# --- opening windows again -----------------------------------------------------------------


def _open(
    seats: Sequence[tuple[str, Mapping[str, Any] | None]],
    kitty: Kitty,
    *,
    placement: Placement = KITTY,
    argvs: Mapping[int, Sequence[str]] = ARGVS,
    shown: frozenset[str] = frozenset(),
) -> list[str]:
    return open_seats(
        seats,
        placement=placement,
        argvs=argvs,
        attached=lambda session: session in shown,
        tmux_bin="/usr/bin/tmux",
        runner=kitty,
    )


def test_a_seat_opens_as_a_tab_in_the_live_window_of_its_recorded_name() -> None:
    kitty = Kitty()
    recorded = {"adapter": "kitty", "os_window": "Seats-A", "tab": 1, "tab_title": "P · b"}
    assert _open([("synapse-P_b", recorded)], kitty) == [
        "placement: synapse-P_b opened in a tab in Seats-A"
    ]
    assert kitty.calls[-1] == [
        "kitty",
        "@",
        "--to",
        "unix:@kitty-900",
        "launch",
        "--type=tab",
        "--match=id:12",
        "--tab-title=P · b",
        "/usr/bin/tmux",
        "attach-session",
        "-t",
        "=synapse-P_b",
    ]


def test_a_seat_whose_window_is_gone_opens_a_new_os_window_of_that_name() -> None:
    kitty = Kitty()
    recorded = {"adapter": "kitty", "os_window": "Seats-Z", "tab": 0, "tab_title": ""}
    assert _open([("synapse-P_z", recorded)], kitty) == [
        "placement: synapse-P_z opened in a new OS window Seats-Z"
    ]
    assert kitty.calls[-1][4:9] == [
        "launch",
        "--type=os-window",
        "--os-window-name=Seats-Z",
        "--os-window-class=Seats-Z",
        "--os-window-title=Seats-Z",
    ]
    assert kitty.calls[-1][9:] == attach_argv("/usr/bin/tmux", "synapse-P_z")


def test_a_seat_without_a_recorded_place_opens_an_unnamed_os_window() -> None:
    kitty = Kitty()
    assert _open([("synapse-P_n", None)], kitty) == [
        "placement: synapse-P_n opened in a new OS window (unnamed)"
    ]
    assert kitty.calls[-1][4:6] == ["launch", "--type=os-window"]
    assert kitty.calls[-1][6] == "/usr/bin/tmux"


def test_seats_open_in_their_recorded_order() -> None:
    kitty = Kitty()
    seats = [
        ("synapse-P_none", None),
        ("synapse-P_b", {"os_window": "Seats-A", "tab": 1}),
        ("synapse-P_x", {"os_window": "Seats-A", "tab": "first"}),
        ("synapse-P_a", {"os_window": "Seats-A", "tab": 0}),
    ]
    lines = _open(seats, kitty)
    assert [line.split()[1] for line in lines] == [
        "synapse-P_none",
        "synapse-P_a",
        "synapse-P_b",
        "synapse-P_x",
    ]


def test_a_shown_seat_is_left_and_without_kitty_the_attach_command_is_named() -> None:
    kitty = Kitty()
    assert _open([("synapse-P_a", None)], kitty, shown=frozenset({"synapse-P_a"})) == [
        "placement: synapse-P_a is shown already"
    ]
    assert _open([("synapse-P_a", None)], kitty, argvs={902: ("vim",)}) == [
        "placement: no kitty runs; attach with: /usr/bin/tmux attach-session -t =synapse-P_a"
    ]
    assert kitty.calls == []


@pytest.mark.parametrize(
    "kitty",
    [Kitty(launch_code=1), Kitty(raises=OSError("gone"))],
    ids=["refused", "no-kitty-binary"],
)
def test_a_launch_that_fails_names_the_attach_command(kitty: Kitty) -> None:
    lines = _open([("synapse-P_a", {"os_window": "Seats-A", "tab": 0})], kitty)
    assert lines == [
        "placement: synapse-P_a could not be opened; "
        "attach with: /usr/bin/tmux attach-session -t =synapse-P_a"
    ]


def test_a_window_without_a_tab_to_match_gets_a_new_os_window() -> None:
    kitty = Kitty({900: [{"wm_name": "Seats-A", "tabs": [{"title": "no id"}, "not a tab"]}]})
    lines = _open([("synapse-P_a", {"os_window": "Seats-A", "tab": 0})], kitty)
    assert lines == ["placement: synapse-P_a opened in a new OS window Seats-A"]


def test_without_the_kitty_adapter_nothing_is_opened_or_said() -> None:
    kitty = Kitty()
    assert _open([("synapse-P_a", None)], kitty, placement=NO_PLACEMENT) == []
    assert kitty.calls == []
