# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — public integration catalog checks
"""Keep accepted capabilities explicit and unsupported hosts fail closed."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from _platform_caps import requires_script_launch
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel import cli
from synapse_channel.integration_catalog import HOSTS, host_capability


def _exact_pi_host() -> Path | None:
    """Locate the installed 0.87.1 RPC host used by the public diagnosis command."""
    candidate = os.environ.get("SYNAPSE_TEST_PI_BIN")
    host = (
        Path(candidate)
        if candidate
        else Path(__file__).resolve().parents[1] / "integrations/pi/node_modules/.bin/pi"
    )
    if not host.is_file():
        return None
    result = subprocess.run(
        [str(host), "--version"], capture_output=True, text=True, timeout=HANG_GUARD_SECONDS
    )
    return host if result.returncode == 0 and result.stdout.strip() == "0.87.1" else None


def _long_profile(root: Path) -> Path:
    """Create a valid path whose JSON spelling exceeds the catalog detail limit."""
    # JSON escapes each middle dot into six characters. Its UTF-8 path stays
    # short enough for the host's staging directory on macOS.
    return root.joinpath(*(["·" * 70] * 5))


def test_claude_inspection_bounds_details_after_reading_the_child_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Report an absent long profile through the public CLI without creating it."""
    profile = _long_profile(tmp_path)
    assert len(json.dumps(str(profile))) > 2_000
    result = cli.main(
        [
            "integrations",
            "inspect",
            "claude-code",
            "--profile-root",
            str(profile),
            "--host-bin",
            str(tmp_path / "unavailable"),
        ]
    )
    report = json.loads(capsys.readouterr().out)
    assert result == 0, report["state"]
    assert report["state"] == "absent"
    assert len(report["details"]) == 2_000
    assert not profile.exists()


def test_public_catalog_lists_each_reviewed_host(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["integrations", "list"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {row["host"] for row in rows} == {host.key for host in HOSTS}
    assert host_capability("codex-cli").verified_version == "0.156.0"
    assert host_capability("pi").verified_version == "0.87.1"
    assert host_capability("claude-code").verified_version == "2.1.311"
    assert host_capability("opencode").verified_version == "1.18.32"
    assert all(
        row["version_accepted"] is False for row in rows if row["capability"] == "unsupported"
    )


@pytest.mark.parametrize("host", ["gemini-cli", "agy", "claude-desktop"])
def test_unsupported_package_operations_are_explicit(
    host: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Inspect unsupported hosts without enabling any package operations."""
    assert cli.main(["integrations", "inspect", host]) == 0
    inspected = json.loads(capsys.readouterr().out)
    assert inspected["state"] == "unsupported"
    assert inspected["lifecycle"] == ["inspect"]
    for action in ("install", "diagnose", "uninstall"):
        assert cli.main(["integrations", action, host]) == 2
        row = json.loads(capsys.readouterr().out)
        assert row["state"] == "unsupported"
        assert action not in row["lifecycle"]


def test_agy_catalog_inspect_reports_unsupported_and_reads_observed_version(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Antigravity CLI stays inspect-only in the package catalogue without claiming admission."""
    capability = host_capability("agy")
    assert capability.capability == "unsupported"
    assert capability.verified_version is None
    assert capability.lifecycle == ("inspect",)

    assert (
        cli.main(["integrations", "inspect", "agy", "--host-bin", str(tmp_path / "missing")]) == 0
    )
    absent = json.loads(capsys.readouterr().out)
    assert absent["host"] == "agy"
    assert absent["state"] == "unsupported"
    assert absent["observed_version"] is None
    assert absent["version_accepted"] is False

    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    assert cli.main(["integrations", "inspect", "agy"]) == 0
    absent_default = json.loads(capsys.readouterr().out)
    assert absent_default["host"] == "agy"
    assert absent_default["state"] == "unsupported"
    assert absent_default["observed_version"] is None
    assert absent_default["version_accepted"] is False

    scripts_dir = sysconfig.get_path("scripts")
    resolved_synapse = shutil.which("synapse", path=scripts_dir)
    assert resolved_synapse is not None
    synapse_bin = Path(resolved_synapse)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    placed_agy = bin_dir / f"agy{synapse_bin.suffix}"
    shutil.copy2(synapse_bin, placed_agy)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    assert cli.main(["integrations", "inspect", "agy"]) == 0
    present = json.loads(capsys.readouterr().out)
    assert present["host"] == "agy"
    assert present["state"] == "unsupported"
    assert isinstance(present["observed_version"], str)
    assert present["observed_version"].startswith("synapse-channel ")
    assert present["version_accepted"] is False


@requires_script_launch
def test_a_host_that_starts_slowly_still_names_its_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A busy machine needs many seconds to start a program, and the catalogue waits for it."""
    host = tmp_path / "slow-host"
    host.write_text("#!/bin/sh\nsleep 11\necho 9.9.9\n", encoding="utf-8")
    host.chmod(0o700)
    assert cli.main(["integrations", "inspect", "agy", "--host-bin", str(host)]) == 0
    assert json.loads(capsys.readouterr().out)["observed_version"] == "9.9.9"


def test_missing_and_unknown_host_return_clear_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["integrations", "inspect"]) == 2
    assert "host is required" in capsys.readouterr().err
    assert cli.main(["integrations", "inspect", "unknown-host"]) == 2
    assert "unknown integration host" in capsys.readouterr().err


def test_opencode_status_parsing_ignores_path_words() -> None:
    from synapse_channel.cli_integration_catalog import _opencode_state, _row

    row = _row(host_capability("opencode"), "opencode 1.18.32")
    assert row["verified_version"] == "1.18.32"
    assert row["version_accepted"] is True
    assert (
        _opencode_state("config: installed (/tmp/absent)\nplugin: installed (/tmp/absent)")
        == "installed"
    )
    assert (
        _opencode_state("config: absent (/tmp/installed)\nplugin: absent (/tmp/installed)")
        == "absent"
    )
    assert _opencode_state("config: installed (x)\nplugin: absent (y)") == "partial"


@pytest.mark.parametrize("host", ["claude-code", "opencode"])
def test_native_inspect_uses_isolated_profile_without_a_host_binary(
    host: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The public inventory must inspect a clean profile without touching the user's profile."""
    profile = tmp_path / host
    assert (
        cli.main(
            [
                "integrations",
                "inspect",
                host,
                "--profile-root",
                str(profile),
                "--host-bin",
                str(tmp_path / "missing-host"),
            ]
        )
        == 0
    )
    row = json.loads(capsys.readouterr().out)
    assert row["state"] == "absent"
    assert row["observed_version"] is None
    assert not profile.exists()


@pytest.mark.parametrize(
    ("host", "environment"),
    [("claude-code", "CLAUDE_CONFIG_DIR"), ("opencode", "XDG_CONFIG_HOME")],
)
def test_native_inspect_honours_isolated_host_default_profile(
    host: str,
    environment: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The default profile also works when PATH supplies no host executable."""
    profile = tmp_path / host
    monkeypatch.setenv(environment, str(profile))
    monkeypatch.setenv("PATH", str(tmp_path))
    assert cli.main(["integrations", "inspect", host]) == 0
    implicit = json.loads(capsys.readouterr().out)
    assert implicit["state"] == "absent"
    assert implicit["observed_version"] is None
    assert (
        cli.main(["integrations", "inspect", host, "--host-bin", str(tmp_path / "missing-host")])
        == 0
    )
    row = json.loads(capsys.readouterr().out)
    assert row["state"] == "absent"
    assert not profile.exists()


def test_the_named_host_version_reaches_the_native_adapter(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The adapter admits the named version as well and stops only at the next check.

    The interpreter stands in for a host of an untested version: it answers ``--version``.
    """
    profile = tmp_path / "profile"
    version = platform.python_version()
    install = ["integrations", "install", "claude-code", "--profile-root", str(profile)]
    install += ["--host-bin", sys.executable, "--synapse-bin", str(tmp_path / "missing")]
    assert cli.main(install) == 2
    assert json.loads(capsys.readouterr().out)["state"] == "unverified_version"
    assert cli.main([*install, "--accept-host-version", version]) == 2
    admitted = json.loads(capsys.readouterr().out)
    assert admitted["version_accepted"] is True
    assert admitted["state"] == "error"
    assert "selected Synapse command must be version" in admitted["details"]
    assert not profile.exists()


@pytest.mark.parametrize("host", ["claude-code", "opencode", "codex-cli", "pi"])
def test_install_or_diagnose_requires_an_admitted_host_version(
    host: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unavailable binary cannot turn an accepted catalog row into an installation."""
    action = "diagnose" if host == "pi" else "install"
    assert (
        cli.main(
            [
                "integrations",
                action,
                host,
                "--profile-root",
                str(tmp_path / host),
                "--host-bin",
                str(tmp_path / "missing-host"),
            ]
        )
        == 2
    )
    row = json.loads(capsys.readouterr().out)
    assert row["state"] == "unverified_version"
    assert not (tmp_path / host).exists()


@pytest.mark.parametrize("host", ["codex-cli", "pi"])
def test_manual_and_bound_hosts_report_unavailable_without_mutation(
    host: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = tmp_path / host
    assert cli.main(
        [
            "integrations",
            "inspect",
            host,
            "--profile-root",
            str(profile),
            "--host-bin",
            str(tmp_path / "missing-host"),
        ]
    ) == (2 if host == "codex-cli" else 0)
    row = json.loads(capsys.readouterr().out)
    assert row["state"] == "host_unavailable"
    assert not profile.exists()


@pytest.mark.parametrize(("host", "state"), [("claude-code", "absent"), ("opencode", "ok")])
def test_native_uninstall_of_an_absent_isolated_profile_is_idempotent(
    host: str, state: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = tmp_path / host
    assert (
        cli.main(
            [
                "integrations",
                "uninstall",
                host,
                "--profile-root",
                str(profile),
                "--host-bin",
                str(tmp_path / "missing-host"),
            ]
        )
        == 0
    )
    row = json.loads(capsys.readouterr().out)
    assert row["state"] == state
    assert not profile.exists()


def test_public_pi_diagnosis_loads_the_exact_extension_in_a_real_offline_host(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Diagnose the shipped guard through Pi RPC without a model or hub request."""
    host = _exact_pi_host()
    if host is None:
        pytest.skip("exact Pi 0.87.1 host unavailable")
    profile = tmp_path / "agent"
    profile.mkdir()
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(profile))
    (profile / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    "ollama": {
                        "baseUrl": "http://127.0.0.1:11434/v1",
                        "api": "openai-completions",
                        "apiKey": "local",
                        "models": [{"id": "gemma3:1b"}],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    extension = Path(__file__).resolve().parents[1] / "integrations/pi/index.ts"
    common = [
        "--host-bin",
        str(host),
        "--pi-model",
        "ollama/gemma3:1b",
    ]
    assert cli.main(["integrations", "diagnose", "pi", *common]) == 2
    missing = json.loads(capsys.readouterr().out)
    assert missing["state"] == "error"
    assert "--pi-extension" in missing["reason"]
    assert (
        cli.main(
            [
                "integrations",
                "diagnose",
                "pi",
                *common,
                "--pi-extension",
                str(tmp_path / "absent.ts"),
            ]
        )
        == 2
    )
    assert json.loads(capsys.readouterr().out)["state"] == "error"
    writable = tmp_path / "writable.ts"
    writable.write_text(extension.read_text(encoding="utf-8"), encoding="utf-8")
    writable.chmod(0o666)
    assert (
        cli.main(["integrations", "diagnose", "pi", *common, "--pi-extension", str(writable)]) == 2
    )
    unsafe = json.loads(capsys.readouterr().out)
    assert unsafe["state"] == "error"
    assert "private regular file" in unsafe["reason"]
    no_guard = tmp_path / "no-guard.ts"
    no_guard.write_text("export default function () {}\n", encoding="utf-8")
    no_guard.chmod(0o600)
    assert (
        cli.main(["integrations", "diagnose", "pi", *common, "--pi-extension", str(no_guard)]) == 2
    )
    unloaded = json.loads(capsys.readouterr().out)
    assert unloaded["state"] == "error"
    assert "claim guard did not load" in unloaded["reason"]
    assert (
        cli.main(["integrations", "diagnose", "pi", *common, "--pi-extension", str(extension)]) == 0
    )
    loaded = json.loads(capsys.readouterr().out)
    assert loaded["state"] == "loaded"
    assert loaded["observed_version"] == "0.87.1"
    assert not (profile / "sessions").exists()


@pytest.mark.parametrize("mode", [(), ("--native-session",), ("--no-native-session",)])
def test_public_claude_lifecycle_validates_and_removes_an_isolated_plugin(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: tuple[str, ...]
) -> None:
    """Exercise the accepted host package through its public lifecycle verbs."""
    selected = shutil.which("claude")
    if selected is None:
        pytest.skip("exact Claude Code host unavailable")
    host = Path(selected)
    version = subprocess.run(
        [str(host), "--version"], capture_output=True, text=True, timeout=HANG_GUARD_SECONDS
    )
    assert version.returncode == 0, version.stderr
    installed_version = version.stdout.split()[0]
    synapse = Path(sysconfig.get_path("scripts")) / "synapse"
    assert synapse.is_file()
    native = mode == ("--native-session",)
    profile = _long_profile(tmp_path) if native else tmp_path / "claude"
    profile.mkdir(parents=True)
    unrelated = profile / "keep.txt"
    unrelated.write_text("preserve", encoding="utf-8")
    common = ["--profile-root", str(profile), "--host-bin", str(host)]
    if installed_version != host_capability("claude-code").verified_version:
        common += ["--accept-host-version", installed_version]
    assert cli.main(["integrations", "inspect", "claude-code", *common]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "absent"
    assert cli.main(["integrations", "diagnose", "claude-code", *common]) == 1
    absent = json.loads(capsys.readouterr().out)
    assert absent["state"] == "absent"
    assert json.loads(absent["details"])["host_valid"] is False
    assert (
        cli.main(
            [
                "integrations",
                "install",
                "claude-code",
                *common,
                *mode,
                "--synapse-bin",
                str(synapse),
                "--identity",
                "C25/review",
                "--uri",
                "ws://127.0.0.1:8876",
            ]
        )
        == 0
    )
    installed = json.loads(capsys.readouterr().out)
    assert installed["state"] == "owned"
    if native:
        assert len(installed["details"]) == 2_000
    plugin = profile / "skills/synapse-channel"
    bridge = json.loads((plugin / ".mcp.json").read_bytes())["mcpServers"]["synapse"]["args"]
    hook = json.loads((plugin / "hooks/hooks.json").read_bytes())["hooks"]["PreToolUse"][0][
        "hooks"
    ][0]
    assert (bridge[-2:] == ["--native-client", "claude"]) == native
    assert ("--native-session" in hook["args"]) == native
    assert cli.main(["integrations", "diagnose", "claude-code", *common]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "owned"
    assert cli.main(["integrations", "uninstall", "claude-code", *common]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "absent"
    assert unrelated.read_text(encoding="utf-8") == "preserve"


def _check_opencode_lifecycle(
    profile: Path, binary: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Round trip the installed OpenCode profile through the catalog CLI."""
    profile.mkdir(mode=0o700)
    config = profile / "opencode/opencode.json"
    config.parent.mkdir(mode=0o700)
    original = {"theme": "dark"}
    config.write_text('{"mcp":false}', encoding="utf-8")
    config.chmod(0o600)
    token_file = profile / "owner token"
    token_value = "local-adapter-test-value"
    token_file.write_text(token_value, encoding="utf-8")
    token_file.chmod(0o600)
    synapse = Path(sysconfig.get_path("scripts")) / "synapse"
    assert synapse.is_file()
    common = ["opencode", "--profile-root", str(profile), "--host-bin", binary]
    assert cli.main(["integrations", "diagnose", *common]) == 2
    failed = json.loads(capsys.readouterr().out)
    assert failed["state"] == "error"
    assert "cannot inspect OpenCode adapter" in failed["details"]
    assert config.read_text(encoding="utf-8") == '{"mcp":false}'
    config.write_text(json.dumps(original), encoding="utf-8")
    missing = ["--identity", "ADAPTER/test", "--token-file", str(profile / "missing-token")]
    assert cli.main(["integrations", "install", *common, *missing]) == 2
    refused = json.loads(capsys.readouterr().out)
    assert refused["state"] == "error"
    assert "cannot read token file" in refused["details"]
    assert "missing-token" in refused["details"]
    assert json.loads(config.read_text(encoding="utf-8")) == original
    assert not (config.parent / "plugins").exists()
    install = [
        "--synapse-bin",
        str(synapse),
        "--identity",
        "ADAPTER/test",
        "--uri",
        "ws://127.0.0.1:8876",
        "--token-file",
        str(token_file),
    ]
    assert cli.main(["integrations", "install", *common, *install]) == 0
    response = capsys.readouterr().out
    assert json.loads(response)["state"] == "ok"
    assert token_value not in response
    written = config.read_text(encoding="utf-8")
    installed = json.loads(written)
    assert installed["theme"] == original["theme"]
    assert installed["mcp"]["synapse"]["command"][-2:] == ["--token-file", str(token_file)]
    plugin = config.parent / "plugins/synapse-claim-guard.js"
    plugin_source = plugin.read_text(encoding="utf-8")
    assert json.dumps(str(token_file)) in plugin_source
    assert token_value not in written
    assert token_value not in plugin_source
    assert cli.main(["integrations", "diagnose", *common]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "installed"
    assert cli.main(["integrations", "uninstall", *common]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "ok"
    assert json.loads(config.read_text(encoding="utf-8")) == original
    assert not plugin.exists()
    assert token_file.read_text(encoding="utf-8") == token_value


def test_installed_host_binaries_are_read_on_an_isolated_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Read the Claude and OpenCode binaries that are actually installed."""
    for host, binary_name in (("claude-code", "claude"), ("opencode", "opencode")):
        configured = os.environ.get("OPENCODE_BIN") if host == "opencode" else None
        binary = configured or shutil.which(binary_name)
        if binary is None:
            continue
        profile = tmp_path / host
        assert (
            cli.main(
                [
                    "integrations",
                    "inspect",
                    host,
                    "--profile-root",
                    str(profile),
                    "--host-bin",
                    binary,
                ]
            )
            == 0
        )
        row = json.loads(capsys.readouterr().out)
        assert row["host"] == host
        observed = str(row["observed_version"])
        verified = row["verified_version"]
        expected = isinstance(verified, str) and (
            verified in observed.split() or observed == verified
        )
        assert row["version_accepted"] is expected
        if expected and host != "opencode":
            continue
        diagnosis_profile = profile / "diagnose"
        assert cli.main(
            [
                "integrations",
                "diagnose",
                host,
                "--profile-root",
                str(diagnosis_profile),
                "--host-bin",
                binary,
            ]
        ) == (1 if expected else 2)
        diagnosed = json.loads(capsys.readouterr().out)
        assert diagnosed["state"] == ("absent" if expected else "unverified_version")
        assert diagnosed["observed_version"] == row["observed_version"]
        assert not diagnosis_profile.exists()
        if expected and host == "opencode" and os.name == "posix":
            _check_opencode_lifecycle(profile, binary, capsys)
