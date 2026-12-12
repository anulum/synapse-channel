# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li

import argparse
import io
import json
import os
from pathlib import Path

import pytest

from synapse_channel import cli_opencode_adapter
from synapse_channel.cli import main
from synapse_channel.core.protocol import MAX_DOCUMENT_DEPTH
from synapse_channel.file_claim_guard import GuardVerdict
from synapse_channel.opencode_claim_guard import MAX_HOOK_EVENT_BYTES


def _install_args(tmp_path: Path, **overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "scope": "project",
        "project": str(tmp_path),
        "home": None,
        "config_root": None,
        "identity": "seat/one",
        "uri": "ws://127.0.0.1:8876",
        "token": None,
        "token_file": None,
        "synapse_bin": "synapse",
        "ready_timeout": 2.0,
        "mcp_timeout_ms": 30_000,
        "dry_run": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def _path_args(tmp_path: Path) -> argparse.Namespace:
    return argparse.Namespace(scope="project", project=str(tmp_path), home=None, config_root=None)


def _stdin(value: str) -> io.TextIOWrapper:
    return io.TextIOWrapper(io.BytesIO(value.encode("utf-8")), encoding="utf-8")


def test_install_status_uninstall_round_trip_preserves_user_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / ".opencode" / "opencode.json"
    config.parent.mkdir(mode=0o700)
    config.write_text('{"theme":"dark"}\n')
    os.chmod(config, 0o600)
    assert cli_opencode_adapter._cmd_install(_install_args(tmp_path)) == 0
    installed = json.loads(config.read_text())
    assert installed["theme"] == "dark"
    assert installed["mcp"]["synapse"]["environment"] == {
        "SYNAPSE_ADAPTER_OWNER": "synapse-channel"
    }
    plugin = tmp_path / ".opencode" / "plugins" / "synapse-claim-guard.js"
    assert "Bun.spawn(HOOK_ARGV" in plugin.read_text()
    assert cli_opencode_adapter._cmd_status(_path_args(tmp_path)) == 0
    assert cli_opencode_adapter._cmd_uninstall(_path_args(tmp_path)) == 0
    assert json.loads(config.read_text()) == {"theme": "dark"}
    assert not plugin.exists()
    assert "installed OpenCode" in capsys.readouterr().out


def test_cli_install_refuses_overdepth_config_without_writes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Dry-run the bounded config and refuse an unreadable profile on install."""
    directory = tmp_path / ".opencode"
    directory.mkdir(mode=0o700)
    config = directory / "opencode.json"
    prefix = '{"theme":"dark","inventory":'
    note = "[" * (MAX_DOCUMENT_DEPTH - 1) + '"fixture"' + "]" * (MAX_DOCUMENT_DEPTH - 1)
    config.write_text(prefix + note + "}", encoding="utf-8")
    config.chmod(0o600)
    argv = [
        "adapters",
        "opencode",
        "install",
        "--project",
        str(tmp_path),
        "--identity",
        "E2E/opencode",
    ]
    assert main([*argv, "--dry-run"]) == 0
    assert "would write OpenCode MCP config" in capsys.readouterr().out

    deeper = (prefix + "[" + note + "]}").encode()
    config.write_bytes(deeper)
    assert main(argv) == 2
    assert "automatic-edit JSON depth limit" in capsys.readouterr().err
    assert config.read_bytes() == deeper
    assert sorted(path.name for path in directory.iterdir()) == ["opencode.json"]


def test_install_is_idempotent_and_token_file_path_is_persisted_not_secret(tmp_path: Path) -> None:
    token_file = tmp_path / "token"
    token_file.write_text("private-secret\n")
    os.chmod(token_file, 0o600)
    args = _install_args(tmp_path, token_file=str(token_file))
    assert cli_opencode_adapter._cmd_install(args) == 0
    assert cli_opencode_adapter._cmd_install(args) == 0
    combined = "\n".join(
        path.read_text() for path in (tmp_path / ".opencode").rglob("*") if path.is_file()
    )
    assert str(token_file.resolve()) in combined
    assert "private-secret" not in combined


def test_dry_run_and_raw_token_refusal_do_not_write(tmp_path: Path) -> None:
    assert cli_opencode_adapter._cmd_install(_install_args(tmp_path, dry_run=True)) == 0
    assert not (tmp_path / ".opencode").exists()
    assert (
        cli_opencode_adapter._cmd_install(
            _install_args(tmp_path, token="raw-secret", token_file=None)
        )
        == 2
    )
    assert not (tmp_path / ".opencode").exists()


def test_print_config_never_contains_raw_token(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _install_args(tmp_path)
    args.asset = "config"
    assert cli_opencode_adapter._cmd_print_config(args) == 0
    output = capsys.readouterr().out
    assert "SYNAPSE_ADAPTER_OWNER" in output
    assert '--token"' not in output


def test_print_plugin_and_render_failure_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _install_args(tmp_path)
    args.asset = "plugin"
    assert cli_opencode_adapter._cmd_print_config(args) == 0
    assert "Bun.spawn(HOOK_ARGV" in capsys.readouterr().out
    args.synapse_bin = "definitely-missing-synapse"
    assert cli_opencode_adapter._cmd_print_config(args) == 2


def test_claim_hook_emits_one_explicit_verdict(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def deny(*args: object, **kwargs: object) -> GuardVerdict:
        del args, kwargs
        return GuardVerdict(False, "claim required")

    monkeypatch.setattr(cli_opencode_adapter, "_evaluate", deny)
    monkeypatch.setattr("sys.stdin", _stdin("{}"))
    args = argparse.Namespace(identity="seat/one", uri="ws://unused", token=None, ready_timeout=1.0)
    assert cli_opencode_adapter._cmd_opencode_claim_hook(args) == 0
    assert json.loads(capsys.readouterr().out) == {
        "allowed": False,
        "reason": "claim required",
    }


def test_claim_hook_allow_and_exception_are_explicit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def allow(*args: object, **kwargs: object) -> GuardVerdict:
        del args, kwargs
        return GuardVerdict(True)

    args = argparse.Namespace(identity="seat/one", uri="ws://unused", token=None, ready_timeout=1.0)
    monkeypatch.setattr("sys.stdin", _stdin("{}"))
    monkeypatch.setattr(cli_opencode_adapter, "_evaluate", allow)
    assert cli_opencode_adapter._cmd_opencode_claim_hook(args) == 0
    assert json.loads(capsys.readouterr().out) == {"allowed": True}

    async def fail(*args: object, **kwargs: object) -> GuardVerdict:
        del args, kwargs
        raise RuntimeError("private")

    monkeypatch.setattr("sys.stdin", _stdin("{}"))
    monkeypatch.setattr(cli_opencode_adapter, "_evaluate", fail)
    assert cli_opencode_adapter._cmd_opencode_claim_hook(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result == {
        "allowed": False,
        "reason": "Synapse claim verification failed closed.",
    }

    called = False

    async def record_call(*args: object, **kwargs: object) -> GuardVerdict:
        nonlocal called
        del args, kwargs
        called = True
        return GuardVerdict(True)

    monkeypatch.setattr("sys.stdin", _stdin("x" * (MAX_HOOK_EVENT_BYTES + 1)))
    monkeypatch.setattr(cli_opencode_adapter, "_evaluate", record_call)
    assert cli_opencode_adapter._cmd_opencode_claim_hook(args) == 0
    assert called is False
    assert json.loads(capsys.readouterr().out) == {
        "allowed": False,
        "reason": "Synapse claim verification failed closed.",
    }


def test_status_detects_partial_or_invalid_install(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli_opencode_adapter._cmd_install(_install_args(tmp_path)) == 0
    plugin = tmp_path / ".opencode" / "plugins" / "synapse-claim-guard.js"
    plugin.unlink()
    assert cli_opencode_adapter._cmd_status(_path_args(tmp_path)) == 1
    config = tmp_path / ".opencode" / "opencode.json"
    config.write_text("not-json")
    assert cli_opencode_adapter._cmd_status(_path_args(tmp_path)) == 2
    config.write_text('{"mcp": []}')
    assert cli_opencode_adapter._cmd_status(_path_args(tmp_path)) == 2
    assert "cannot inspect" in capsys.readouterr().err


def test_uninstall_removes_empty_owned_config_and_refuses_unowned_plugin(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli_opencode_adapter._cmd_install(_install_args(tmp_path)) == 0
    config = tmp_path / ".opencode" / "opencode.json"
    plugin = tmp_path / ".opencode" / "plugins" / "synapse-claim-guard.js"
    assert cli_opencode_adapter._cmd_uninstall(_path_args(tmp_path)) == 0
    assert not config.exists()
    plugin.parent.mkdir(parents=True, exist_ok=True)
    plugin.write_text("export const user = 1;")
    os.chmod(plugin.parent, 0o700)
    os.chmod(plugin, 0o600)
    assert cli_opencode_adapter._cmd_uninstall(_path_args(tmp_path)) == 2
    assert plugin.exists()
    assert "cannot uninstall" in capsys.readouterr().err


def test_private_token_file_rejects_permissive_mode(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("secret")
    os.chmod(token, 0o644)
    assert cli_opencode_adapter._cmd_install(_install_args(tmp_path, token_file=str(token))) == 2


def test_nested_parsers_register_lifecycle_and_hook_commands() -> None:
    parser = argparse.ArgumentParser()
    root = parser.add_subparsers(dest="root", required=True)
    cli_opencode_adapter.add_opencode_claim_hook_parser(root)
    cli_opencode_adapter.add_opencode_adapter_parser(root)
    hook = parser.parse_args(
        ["opencode-claim-hook", "--identity", "seat/one", "--ready-timeout", "1"]
    )
    install = parser.parse_args(["opencode", "install", "--identity", "seat/one"])
    assert hook.func is cli_opencode_adapter._cmd_opencode_claim_hook
    assert install.func is cli_opencode_adapter._cmd_install


@pytest.mark.parametrize("action", ["install", "uninstall"])
def test_cli_preserves_empty_plugin_and_owned_config(
    tmp_path: Path, action: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """An existing empty plugin has no owner, even beside an owned config."""
    args = ["--project", str(tmp_path)]
    install = ["adapters", "opencode", "install", *args, "--identity", "seat/one"]
    assert main(install) == 0
    config = tmp_path / ".opencode" / "opencode.json"
    original = config.read_bytes()
    plugin = config.parent / "plugins" / "synapse-claim-guard.js"
    plugin.write_bytes(b"")
    command = install if action == "install" else ["adapters", "opencode", action, *args]
    assert main(command) == 2
    assert "not Synapse-owned" in capsys.readouterr().err
    assert config.read_bytes() == original
    assert plugin.read_bytes() == b""


@pytest.mark.parametrize("content", [b"", b'{"theme": "dark"}\n', b'{"mcp":{"other":{}}}'])
def test_cli_uninstall_preserves_unrelated_config(tmp_path: Path, content: bytes) -> None:
    """Removing an owned plugin must leave unrelated config bytes and inode intact."""
    args = ["--project", str(tmp_path)]
    assert main(["adapters", "opencode", "install", *args, "--identity", "seat/one"]) == 0
    config = tmp_path / ".opencode" / "opencode.json"
    config.write_bytes(content)
    before = config.stat()
    assert main(["adapters", "opencode", "uninstall", *args]) == 0
    assert config.read_bytes() == content
    assert config.stat().st_ino == before.st_ino
    assert not (config.parent / "plugins" / "synapse-claim-guard.js").exists()


@pytest.mark.parametrize("content", [b'{"mcp":null}', b'{"mcp":{"synapse":null}}'])
def test_cli_refuses_null_config_slots(tmp_path: Path, content: bytes) -> None:
    """Explicit JSON null does not make a user key available to the installer."""
    config = tmp_path / ".opencode" / "opencode.json"
    config.parent.mkdir(mode=0o700)
    config.write_bytes(content)
    config.chmod(0o600)
    args = ["--project", str(tmp_path)]
    assert main(["adapters", "opencode", "install", *args, "--identity", "seat/one"]) == 2
    assert main(["adapters", "opencode", "uninstall", *args]) == 2
    assert config.read_bytes() == content
    assert not (config.parent / "plugins").exists()


def test_cli_directory_is_not_a_config_input_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Refuse a directory before creating either installation asset."""
    argv = [
        "opencode",
        "install",
        "--project",
        str(tmp_path),
        "--identity",
        "seat/one",
        "--token-file",
        str(tmp_path),
    ]
    assert main(["adapters", *argv]) == 2
    assert "cannot read token file" in capsys.readouterr().err
    parser = argparse.ArgumentParser()
    cli_opencode_adapter.add_opencode_adapter_parser(parser.add_subparsers(required=True))
    args = parser.parse_args(argv)
    assert args.func(args) == 2
    assert "user-owned regular file" in capsys.readouterr().err
    assert not (tmp_path / ".opencode").exists()


@pytest.mark.parametrize("content", [b"", b"  \n"])
def test_cli_does_not_adopt_blank_config(tmp_path: Path, content: bytes) -> None:
    """Preserve a pre-existing blank file on both a preview and an install."""
    config = tmp_path / ".opencode" / "opencode.json"
    config.parent.mkdir(mode=0o700)
    config.write_bytes(content)
    config.chmod(0o600)
    argv = ["adapters", "opencode", "install", "--identity", "seat/one", "--project", str(tmp_path)]
    assert main([*argv, "--dry-run"]) == 2
    assert main(argv) == 2
    assert config.read_bytes() == content
    assert not (config.parent / "plugins").exists()


def test_cli_uninstall_is_idempotent_with_an_empty_profile(tmp_path: Path) -> None:
    """A second uninstall must keep both previously removed assets absent."""
    args = ["--project", str(tmp_path)]
    assert main(["adapters", "opencode", "install", *args, "--identity", "seat/one"]) == 0
    for _ in range(2):
        assert main(["adapters", "opencode", "uninstall", *args]) == 0
        assert not (tmp_path / ".opencode" / "opencode.json").exists()
        assert not (tmp_path / ".opencode" / "plugins" / "synapse-claim-guard.js").exists()
