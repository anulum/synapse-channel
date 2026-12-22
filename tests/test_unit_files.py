# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for keeping the unit text an installer replaces
"""Check that installing units again never loses what an operator changed."""

from __future__ import annotations

from pathlib import Path

import pytest

from cli_e2e_helpers import run_cli
from synapse_channel.service_setup import (
    install_arm_service,
    install_ledger_timer,
    install_user_services,
    render_hub_unit,
)
from synapse_channel.unit_files import keep_former_text, lost_start_options, write_unit

UNITS = Path(".config") / "systemd" / "user"
OPERATOR_START = "/bin/synapse hub --port 8876 --max-connections-per-host 128 --verbose"


def _with_start(command: str) -> str:
    """Return the generated hub unit with an operator's own start command."""
    lines = render_hub_unit(synapse_bin="/bin/synapse").splitlines(keepends=True)
    return "".join(
        f"ExecStart={command}\n" if line.startswith("ExecStart=") else line for line in lines
    )


def _install(home: Path) -> list[str]:
    """Install the three user services below ``home`` without starting them."""
    return install_user_services(
        project="repo", identity="repo/ux", synapse_bin="/bin/synapse", home=home
    )


def test_installing_again_keeps_the_operators_hub_unit(tmp_path: Path) -> None:
    _install(tmp_path)
    hub_unit = tmp_path / UNITS / "synapse-hub.service"
    generated = hub_unit.read_text(encoding="utf-8")
    former = _with_start(OPERATOR_START)
    hub_unit.write_text(former, encoding="utf-8")

    lines = _install(tmp_path)

    assert hub_unit.read_text(encoding="utf-8") == generated
    (copy,) = (tmp_path / UNITS).glob("*.before-*")
    assert copy.read_text(encoding="utf-8") == former
    assert f"kept the former text in {copy}" in lines
    (attention,) = [line for line in lines if line.startswith("attention: ")]
    assert "--max-connections-per-host, --verbose;" in attention
    assert "--port" not in attention
    assert "systemctl --user edit synapse-hub.service" in attention


def test_installing_the_same_units_again_keeps_no_copy(tmp_path: Path) -> None:
    first = _install(tmp_path)
    assert _install(tmp_path) == first
    assert not list((tmp_path / UNITS).glob("*.before-*"))
    assert not [line for line in first if line.startswith(("kept", "attention"))]


def test_the_command_line_names_the_lost_option_but_not_its_value(tmp_path: Path) -> None:
    units = tmp_path / UNITS
    units.mkdir(parents=True)
    (units / "synapse-hub.service").write_text(
        _with_start("/bin/synapse hub --token s3cret-value"), encoding="utf-8"
    )
    arguments = ["init", "--project", "repo", "--install-user-services"]

    finished = run_cli(*arguments, "--synapse-bin", "/bin/synapse", env={"HOME": str(tmp_path)})

    assert finished.ok(), finished.output
    assert "or sets otherwise: --token;" in finished.stdout
    assert "s3cret-value" not in finished.output


def test_a_waiter_with_another_hub_address_is_named(tmp_path: Path) -> None:
    def install(uri: str) -> tuple[str, ...]:
        result = install_arm_service(
            identity="repo/ux", uri=uri, synapse_bin="/bin/synapse", home=tmp_path
        )
        assert result.ok
        return result.lines

    install("ws://127.0.0.1:8876")
    lines = install("ws://localhost:8876")

    assert [line for line in lines if "or sets otherwise: --uri;" in line]
    assert len(list((tmp_path / UNITS).glob("synapse-arm@.service.before-*"))) == 1


def test_a_changed_timer_is_kept_without_naming_options(tmp_path: Path) -> None:
    for interval in (60, 90):
        result = install_ledger_timer(synapse_bin="/bin/synapse", interval=interval, home=tmp_path)
        assert result.ok
    (copy,) = (tmp_path / UNITS).glob("*.before-*")
    assert copy.name.startswith("synapse-ledger.timer.before-")
    assert not [line for line in result.lines if line.startswith("attention: ")]


@pytest.mark.parametrize(
    ("former", "present", "lost"),
    [
        ("ExecStart=/s hub --a 1", "ExecStart=/s hub --a=1", ()),
        ("ExecStart=/s hub --a 1", "ExecStart=/s hub --a=2", ("--a",)),
        ("ExecStart=/s hub --a=1 --a=2", "ExecStart=/s hub --a=1", ("--a",)),
        ("ExecStart=/s hub --a --b", "ExecStart=/s hub --b", ("--a",)),
        ("ExecStart=/s hub \\\n  --a 1", "ExecStart=/s hub", ("--a",)),
        ("ExecStart=/s hub --a='x y'", 'ExecStart=/s hub --a "x y"', ()),
        ("ExecStart=/s hub --a 'open", "ExecStart=/s hub", ("--a",)),
        ("ExecStart=/s hub\nExecStop=/s stop --a", "ExecStart=/s hub", ()),
        ("Description=hub --a", "", ()),
    ],
    ids=[
        "joined-value",
        "other-value",
        "repeated-option",
        "flag",
        "continued-line",
        "quoted-value",
        "open-quote",
        "other-command",
        "other-key",
    ],
)
def test_lost_start_options(former: str, present: str, lost: tuple[str, ...]) -> None:
    assert lost_start_options(former, present) == lost


def test_an_option_name_cannot_control_the_terminal(tmp_path: Path) -> None:
    unit = tmp_path / "synapse-hub.service"
    unit.write_text("ExecStart=/s hub --a\x1b]52;c;YQ==\x07", encoding="utf-8")
    assert not [line for line in write_unit(unit, "ExecStart=/s hub") if "\x1b" in line]


def test_the_same_former_text_is_kept_once_and_as_private_as_the_unit(tmp_path: Path) -> None:
    unit = tmp_path / "synapse-hub.service"
    unit.write_bytes(b"\xff former")
    unit.chmod(0o600)

    copy = keep_former_text(unit, unit.read_bytes())
    assert (copy.read_bytes(), copy.stat().st_mode & 0o777) == (b"\xff former", 0o600)
    copy.write_bytes(b"left alone")
    assert keep_former_text(unit, unit.read_bytes()) == copy
    assert copy.read_bytes() == b"left alone"


def test_a_unit_that_is_a_folder_is_refused_and_left_alone(tmp_path: Path) -> None:
    unit = tmp_path / "synapse-hub.service"
    unit.mkdir()
    with pytest.raises(IsADirectoryError, match=unit.name):
        write_unit(unit, "[Service]\n")
    assert list(tmp_path.iterdir()) == [unit]
