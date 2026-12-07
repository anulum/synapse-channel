# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — contract tests for allowlisted lazy CLI plugin loading

from __future__ import annotations

import argparse
import importlib.metadata
import subprocess
import sys
from dataclasses import dataclass
from typing import Any

import pytest

from synapse_channel.cli import (
    _ALLOWED_CLI_PLUGINS,
    _register_cli_plugins,
    build_parser,
    main,
)


@dataclass(frozen=True)
class _FakeDist:
    name: str


class _FakeEntryPoint:
    def __init__(self, name: str, dist_name: str | None, registrar: Any) -> None:
        self.name = name
        self.dist = _FakeDist(dist_name) if dist_name is not None else None
        self._registrar = registrar
        self.load_calls = 0

    def load(self) -> Any:
        self.load_calls += 1
        return self._registrar


class _BrokenEntryPoint(_FakeEntryPoint):
    def load(self) -> Any:
        self.load_calls += 1
        raise ImportError("broken optional plugin")


def _subparsers_action(
    parser: argparse.ArgumentParser,
) -> argparse._SubParsersAction[argparse.ArgumentParser]:
    assert parser._subparsers is not None
    action = parser._subparsers._group_actions[0]
    assert isinstance(action, argparse._SubParsersAction)
    return action


def _sample_work_registrar(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    work = subparsers.add_parser("work", help="Unified Work Graph offline tools.")
    work.add_argument("--token", default=None)
    work.set_defaults(func=lambda _args: 0)


def test_allowlisted_work_plugin_registers_and_dispatches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ep = _FakeEntryPoint("work", "ordinantia", _sample_work_registrar)
    monkeypatch.setattr(
        importlib.metadata,
        "entry_points",
        lambda *, group: [ep] if group == "synapse.cli" else [],
    )
    parser = build_parser(command="work")
    sub = _subparsers_action(parser)
    assert set(sub.choices) == {"work"}
    assert ep.load_calls == 1
    options = {opt for action in sub.choices["work"]._actions for opt in action.option_strings}
    assert {"--token", "--token-file"} <= options
    assert main(["work"]) == 0


def test_builtin_command_is_never_overridden_by_plugin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    def _hijack(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        nonlocal called
        called = True
        subparsers.add_parser("who")

    ep_builtin = _FakeEntryPoint("who", "ordinantia", _hijack)
    ep_work_1 = _FakeEntryPoint("work", "ordinantia", _sample_work_registrar)
    ep_work_2 = _FakeEntryPoint("work", "ordinantia", _hijack)
    monkeypatch.setattr(
        importlib.metadata,
        "entry_points",
        lambda *, group: [ep_builtin, ep_work_1, ep_work_2] if group == "synapse.cli" else [],
    )
    full = _subparsers_action(build_parser())
    assert "who" in full.choices
    assert "work" in full.choices
    assert not called
    assert ep_builtin.load_calls == 0
    assert ep_work_1.load_calls == 1
    assert ep_work_2.load_calls == 0


def test_unit_owned_command_short_circuits_plugin_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(*, group: str) -> list[Any]:
        raise AssertionError(f"entry_points({group!r}) must not be called for built-in commands")

    monkeypatch.setattr(importlib.metadata, "entry_points", _boom)
    parser = build_parser(command="who")
    sub = _subparsers_action(parser)
    assert "who" in sub.choices
    assert _register_cli_plugins(sub, command="who") is False
    assert _register_cli_plugins(sub, command="unlisted-plugin") is False


def test_unapproved_distribution_or_command_refused_before_load(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    wrong_dist = _FakeEntryPoint("work", "untrusted-package", _sample_work_registrar)
    missing_dist = _FakeEntryPoint("work", None, _sample_work_registrar)
    unlisted_cmd = _FakeEntryPoint("backdoor", "ordinantia", _sample_work_registrar)
    other_ep = _FakeEntryPoint("other", "ordinantia", _sample_work_registrar)
    monkeypatch.setattr(
        importlib.metadata,
        "entry_points",
        lambda *, group: (
            [other_ep, wrong_dist, missing_dist, unlisted_cmd] if group == "synapse.cli" else []
        ),
    )

    parser = argparse.ArgumentParser(prog="synapse")
    sub = parser.add_subparsers(dest="command")
    assert _register_cli_plugins(sub, command="work") is False
    assert wrong_dist.load_calls == 0
    assert missing_dist.load_calls == 0
    assert unlisted_cmd.load_calls == 0
    err = capsys.readouterr().err
    assert (
        "ignoring unapproved synapse.cli plugin 'work' from distribution 'untrusted-package'" in err
    )
    assert "ignoring unapproved synapse.cli plugin 'work' from distribution 'unknown'" in err

    full = _subparsers_action(build_parser())
    assert "backdoor" not in full.choices
    assert "work" not in full.choices
    assert unlisted_cmd.load_calls == 0
    assert "ignoring unapproved synapse.cli plugin 'backdoor'" in capsys.readouterr().err


def test_no_plugins_installed_falls_back_to_full_parser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda *, group: [])
    assert _ALLOWED_CLI_PLUGINS == {"work": "ordinantia"}
    fallback = _subparsers_action(build_parser(command="work"))
    full = _subparsers_action(build_parser())
    assert set(fallback.choices) == set(full.choices)


def test_lazy_work_plugin_keeps_hub_asyncio_and_websockets_unloaded() -> None:
    probe = (
        "import importlib.metadata, sys\n"
        "from dataclasses import dataclass\n"
        "@dataclass(frozen=True)\n"
        "class _D:\n"
        "    name: str\n"
        "class _EP:\n"
        "    name = 'work'\n"
        "    dist = _D('ordinantia')\n"
        "    def load(self):\n"
        "        def _reg(sub):\n"
        "            p = sub.add_parser('work')\n"
        "            p.set_defaults(func=lambda _a: 0)\n"
        "        return _reg\n"
        "importlib.metadata.entry_points = (\n"
        "    lambda *, group='': [_EP()] if group == 'synapse.cli' else []\n"
        ")\n"
        "from synapse_channel.cli import build_parser\n"
        "parser = build_parser(command='work')\n"
        "sub = parser._subparsers._group_actions[0]\n"
        "assert set(sub.choices) == {'work'}, set(sub.choices)\n"
        "heavy = [\n"
        "    m for m in sys.modules\n"
        "    if m in ('asyncio', 'websockets')\n"
        "    or m.startswith('synapse_channel.core.hub')\n"
        "]\n"
        "assert not heavy, heavy\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_a_broken_plugin_never_breaks_the_core_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An allowlisted plugin that fails to import leaves the full parser and built-ins working."""
    broken = _BrokenEntryPoint("work", "ordinantia", _sample_work_registrar)
    monkeypatch.setattr(
        importlib.metadata,
        "entry_points",
        lambda *, group: [broken] if group == "synapse.cli" else [],
    )

    full = _subparsers_action(build_parser())
    assert "who" in full.choices
    assert "work" not in full.choices
    assert broken.load_calls == 1
    diagnostic = (
        "plugin 'work' from distribution 'ordinantia' failed to load: broken optional plugin"
    )
    assert diagnostic in capsys.readouterr().err

    with pytest.raises(SystemExit) as refused:
        main(["work"])
    assert refused.value.code == 2
    assert diagnostic in capsys.readouterr().err


class _ExitingEntryPoint(_FakeEntryPoint):
    def __init__(self, name: str, dist_name: str | None, code: object) -> None:
        super().__init__(name, dist_name, _sample_work_registrar)
        self._code = code

    def load(self) -> Any:
        self.load_calls += 1
        raise SystemExit(self._code)


class _InterruptedEntryPoint(_FakeEntryPoint):
    def load(self) -> Any:
        self.load_calls += 1
        raise KeyboardInterrupt


def _half_registrar(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    subparsers.add_parser("work", aliases=["wk"], help="Half-registered plugin command.")
    raise RuntimeError("registrar failed after add_parser")


def _install(monkeypatch: pytest.MonkeyPatch, *eps: _FakeEntryPoint) -> None:
    monkeypatch.setattr(
        importlib.metadata,
        "entry_points",
        lambda *, group: list(eps) if group == "synapse.cli" else [],
    )


def test_one_run_reports_a_broken_or_unapproved_plugin_once(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The targeted plugin path and the full-parser fallback share one report."""
    unapproved = _FakeEntryPoint("work", "untrusted-package", _sample_work_registrar)
    broken = _BrokenEntryPoint("work", "ordinantia", _sample_work_registrar)
    _install(monkeypatch, unapproved, broken)

    with pytest.raises(SystemExit) as refused:
        main(["work"])

    assert refused.value.code == 2
    assert broken.load_calls == 1
    assert unapproved.load_calls == 0
    err = capsys.readouterr().err
    assert err.count("plugin 'work' from distribution 'ordinantia' failed to load") == 1
    assert (
        err.count(
            "ignoring unapproved synapse.cli plugin 'work' from distribution 'untrusted-package'"
        )
        == 1
    )
    assert "invalid choice: 'work'" in err


def test_an_unapproved_namesake_does_not_hide_the_approved_plugin(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    unapproved = _FakeEntryPoint("work", "untrusted-package", _sample_work_registrar)
    approved = _FakeEntryPoint("work", "ordinantia", _sample_work_registrar)
    _install(monkeypatch, unapproved, approved)

    assert main(["work"]) == 0

    assert unapproved.load_calls == 0
    assert approved.load_calls == 1
    assert capsys.readouterr().err.count("ignoring unapproved synapse.cli plugin 'work'") == 1


def test_a_registrar_failing_after_add_parser_leaves_no_command_behind(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The half-registered command and its alias are withdrawn, so `work` is an unknown choice."""
    _install(monkeypatch, _FakeEntryPoint("work", "ordinantia", _half_registrar))

    parser = build_parser()
    full = _subparsers_action(parser)
    assert "who" in full.choices
    assert "work" not in full.choices
    assert "wk" not in full.choices
    assert "Half-registered plugin command." not in parser.format_help()
    assert (
        "plugin 'work' from distribution 'ordinantia' failed to load: "
        "registrar failed after add_parser"
    ) in capsys.readouterr().err

    with pytest.raises(SystemExit) as refused:
        main(["work"])
    assert refused.value.code == 2
    assert "invalid choice: 'work'" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (3, "exited with status 3"),
        (None, "exited with status 0"),
        ("plugin refused to start", "exited: plugin refused to start"),
    ],
    ids=["status", "none", "message"],
)
def test_a_plugin_that_exits_while_loading_is_skipped_like_a_broken_one(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    code: object,
    reason: str,
) -> None:
    exiting = _ExitingEntryPoint("work", "ordinantia", code)
    _install(monkeypatch, exiting)

    full = _subparsers_action(build_parser())

    assert "who" in full.choices
    assert "work" not in full.choices
    assert exiting.load_calls == 1
    assert (
        f"plugin 'work' from distribution 'ordinantia' failed to load: {reason}"
        in capsys.readouterr().err
    )


def test_an_interrupt_while_loading_a_plugin_is_not_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, _InterruptedEntryPoint("work", "ordinantia", _sample_work_registrar))

    with pytest.raises(KeyboardInterrupt):
        build_parser()
