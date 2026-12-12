# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — `synapse sandbox` CLI regressions

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from wasmtime import wat2wasm

from cli_e2e_helpers import run_cli
from synapse_channel.cli_sandbox import _cmd_run, _cmd_test, add_parsers
from synapse_channel.core.sandbox_paths import PreopenCheck, check_preopen_host
from synapse_channel.core.sandbox_policy import CapabilityManifest
from synapse_channel.core.sandbox_receipt import (
    EXIT_ERROR,
    EXIT_OK,
    PreflightReport,
    RunReceipt,
    build_run_receipt,
    digest_bytes,
)

_WASM = bytes(wat2wasm('(module (func (export "run") (result i32) i32.const 7))'))
_CUSTOM_WASM = bytes(wat2wasm('(module (func (export "other") (result i32) i32.const 7))'))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    add_parsers(parser.add_subparsers())
    return parser


def _args(*argv: str) -> argparse.Namespace:
    return _parser().parse_args(["sandbox", *argv])


def _tool(tmp_path: Path, module: bytes = _WASM) -> Path:
    """Write an inert tool fixture with a pure numeric entrypoint."""
    path = tmp_path / "tool.wasm"
    path.write_bytes(module)
    return path


def _manifest_file(tmp_path: Path, **overrides: object) -> Path:
    data: dict[str, object] = {
        "tool_id": "calc",
        "content_digest": digest_bytes(_WASM),
        "resources": {"memory_bytes": 1 << 20, "fuel": 100_000, "wall_clock_ms": 2_000},
    }
    data.update(overrides)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_validate_reports_a_valid_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _args("validate", str(_manifest_file(tmp_path)))
    assert args.func(args) == 0
    assert "manifest for 'calc' is valid" in capsys.readouterr().out

    json_args = _args("validate", str(_manifest_file(tmp_path)), "--json")
    assert json_args.func(json_args) == 0
    assert json.loads(capsys.readouterr().out)["tool_id"] == "calc"


def _fs_grant(
    host_path: str, guest_path: str = "/data", *, write: bool = False
) -> dict[str, object]:
    return {"host_path": host_path, "guest_path": guest_path, "write": write}


def test_validate_check_paths_passes_a_real_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    manifest = _manifest_file(tmp_path, filesystem=[_fs_grant(str(work))])
    args = _args("validate", str(manifest), "--check-paths")
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert "host paths (pre-flight against the live filesystem):" in out
    assert "OK" in out and str(work) in out


def test_validate_check_paths_refuses_a_symlinked_grant(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target, target_is_directory=True)
    manifest = _manifest_file(tmp_path, filesystem=[_fs_grant(str(link))])
    args = _args("validate", str(manifest), "--check-paths")
    assert args.func(args) == 1
    out = capsys.readouterr().out
    assert "REFUSED" in out and "symlink" in out


def test_validate_check_paths_emits_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    missing = tmp_path / "gone"
    manifest = _manifest_file(
        tmp_path, filesystem=[_fs_grant(str(work)), _fs_grant(str(missing), "/more")]
    )
    args = _args("validate", str(manifest), "--check-paths", "--json")
    assert args.func(args) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["all_paths_ok"] is False
    assert payload["manifest"]["tool_id"] == "calc"
    first, second = payload["host_paths"]
    assert first["ok"] is True and first["resolved"]
    assert second["ok"] is False and "not an existing directory" in second["reason"]


def test_validate_check_paths_with_no_filesystem_grants(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _args("validate", str(_manifest_file(tmp_path)), "--check-paths")
    assert args.func(args) == 0
    assert "none to pre-flight" in capsys.readouterr().out


def test_validate_workspace_root_refuses_a_grant_outside_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    manifest = _manifest_file(tmp_path, filesystem=[_fs_grant(str(outside))])
    # --workspace-root implies the path pre-flight even without --check-paths.
    args = _args("validate", str(manifest), "--workspace-root", str(root))
    assert args.func(args) == 1
    out = capsys.readouterr().out
    assert "REFUSED" in out and "outside the approved workspace" in out


def test_validate_workspace_root_admits_a_grant_under_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "workspace"
    inside = root / "in"
    inside.mkdir(parents=True)
    manifest = _manifest_file(tmp_path, filesystem=[_fs_grant(str(inside))])
    args = _args("validate", str(manifest), "--workspace-root", str(root))
    assert args.func(args) == 0
    assert "OK" in capsys.readouterr().out


def test_run_threads_the_workspace_root_to_the_runner(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Report the real read-only preopen only under the approved root."""
    root = tmp_path / "workspace"
    data = root / "data"
    data.mkdir(parents=True)
    elsewhere = tmp_path / "other-workspace"
    elsewhere.mkdir()
    manifest = _manifest_file(tmp_path, filesystem=[_fs_grant(str(data))])
    command = (
        "run",
        str(_tool(tmp_path)),
        "--manifest",
        str(manifest),
        "--approve",
        "--json",
    )

    allowed = _args(*command, "--workspace-root", str(root))
    assert allowed.func(allowed) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["exit"] == EXIT_OK
    assert receipt["preopened_paths"] == [str(data.resolve())]

    refused = _args(*command, "--workspace-root", str(elsewhere))
    assert refused.func(refused) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["exit"] == EXIT_ERROR
    assert receipt["preopened_paths"] == []
    assert "outside the approved workspace" in receipt["reason"]


def test_validate_refuses_a_non_boolean_write_before_any_preopen(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write flag that is not a boolean is malformed, so no host path is preopened."""
    preopened: list[str] = []

    def _preopen(host_path: str, *, approved_roots: Sequence[str] = ()) -> PreopenCheck:
        """Record each path and run the real host check."""
        preopened.append(host_path)
        return check_preopen_host(host_path, approved_roots=approved_roots)

    monkeypatch.setattr("synapse_channel.cli_sandbox.check_preopen_host", _preopen)
    work = tmp_path / "work"
    work.mkdir()
    for stored in ("false", "yes", 1):
        manifest = _manifest_file(
            tmp_path,
            filesystem=[{"host_path": str(work), "guest_path": "/data", "write": stored}],
        )
        args = _args("validate", str(manifest), "--check-paths")
        assert args.func(args) == 2
        assert "boolean" in capsys.readouterr().err
    assert preopened == []

    # A valid boolean must reach the same observer and pass the real directory check.
    valid = _manifest_file(tmp_path, filesystem=[_fs_grant(str(work), write=False)])
    args = _args("validate", str(valid), "--check-paths")
    assert args.func(args) == 0
    assert preopened == [str(work)]


def test_run_refuses_a_non_boolean_write_before_preopening(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Report the invalid manifest before opening the missing tool."""
    work = tmp_path / "work"
    work.mkdir()
    tool = tmp_path / "unused.wasm"
    for stored in ("false", 1):
        manifest = _manifest_file(
            tmp_path,
            filesystem=[{"host_path": str(work), "guest_path": "/data", "write": stored}],
        )
        args = _args("run", str(tool), "--manifest", str(manifest), "--approve")
        assert args.func(args) == 2
        assert "boolean" in capsys.readouterr().err


def test_validate_rejects_a_broken_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = _args("validate", str(tmp_path / "nope.json"))
    assert missing.func(missing) == 2
    assert "could not read manifest" in capsys.readouterr().err

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    bad_args = _args("validate", str(bad))
    assert bad_args.func(bad_args) == 2
    assert "not valid JSON" in capsys.readouterr().err

    wrong_digest = _manifest_file(tmp_path, content_digest="md5:nope")
    digest_args = _args("validate", str(wrong_digest))
    assert digest_args.func(digest_args) == 2
    assert "sha256:" in capsys.readouterr().err


def test_run_requires_explicit_approval(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = _args("run", str(_tool(tmp_path)), "--manifest", str(_manifest_file(tmp_path)))
    assert args.func(args) == 2
    assert "re-run with --approve" in capsys.readouterr().err


def test_run_refuses_a_module_that_does_not_match_its_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = _manifest_file(tmp_path, content_digest="sha256:" + "0" * 64)
    args = _args("run", str(_tool(tmp_path)), "--manifest", str(manifest), "--approve")
    assert args.func(args) == 2
    err = capsys.readouterr().err
    assert "refused: digest_mismatch" in err


def test_run_executes_and_prints_a_receipt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Run the numeric entrypoint and render its real run receipt."""
    args = _args(
        "run", str(_tool(tmp_path)), "--manifest", str(_manifest_file(tmp_path)), "--approve"
    )
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert "ran 'calc' — exit ok" in out and "granted:" in out

    json_args = _args(
        "run",
        str(_tool(tmp_path)),
        "--manifest",
        str(_manifest_file(tmp_path)),
        "--approve",
        "--json",
    )
    assert json_args.func(json_args) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["exit"] == EXIT_OK
    assert receipt["output_digest"] == digest_bytes(b"7")


def test_run_passes_an_input_file_to_the_tool(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bind the supplied input bytes to the sandbox run receipt."""
    input_file = tmp_path / "in.bin"
    input_file.write_bytes(b"payload")
    args = _args(
        "run",
        str(_tool(tmp_path)),
        "--manifest",
        str(_manifest_file(tmp_path)),
        "--input",
        str(input_file),
        "--approve",
        "--json",
    )
    assert args.func(args) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["exit"] == EXIT_OK
    assert receipt["inputs_digest"] == digest_bytes(b"payload")


def test_run_reports_missing_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing_tool = _args(
        "run", str(tmp_path / "nope.wasm"), "--manifest", str(_manifest_file(tmp_path)), "--approve"
    )
    assert missing_tool.func(missing_tool) == 2
    assert "could not read tool module" in capsys.readouterr().err

    bad_manifest = _args(
        "run", str(_tool(tmp_path)), "--manifest", str(tmp_path / "no.json"), "--approve"
    )
    assert bad_manifest.func(bad_manifest) == 2
    assert "could not read manifest" in capsys.readouterr().err

    missing_input = _args(
        "run",
        str(_tool(tmp_path)),
        "--manifest",
        str(_manifest_file(tmp_path)),
        "--input",
        str(tmp_path / "no.bin"),
        "--approve",
    )
    assert missing_input.func(missing_input) == 2
    assert "could not read input file" in capsys.readouterr().err


def test_run_reports_a_missing_wasm_extra(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def _no_runtime(*_args: object, **_kwargs: object) -> RunReceipt:
        raise RuntimeError(
            "the WASM sandbox needs the optional extra: pip install 'synapse-channel[wasm]'"
        )

    args = _args(
        "run", str(_tool(tmp_path)), "--manifest", str(_manifest_file(tmp_path)), "--approve"
    )
    assert _cmd_run(args, runner=_no_runtime) == 2
    assert "synapse-channel[wasm]" in capsys.readouterr().err


def test_run_prints_a_failure_reason(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Render the native runtime's receipt for an absent default entrypoint."""
    tool = _tool(tmp_path, _CUSTOM_WASM)
    manifest = _manifest_file(tmp_path, content_digest=digest_bytes(_CUSTOM_WASM))
    args = _args("run", str(tool), "--manifest", str(manifest), "--approve")
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert "exit error" in out and "reason: entrypoint 'run' is not exported" in out


def test_test_reports_a_ready_tool(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Read the native preflight result for the default entrypoint."""
    args = _args("test", str(_tool(tmp_path)), "--manifest", str(_manifest_file(tmp_path)))
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert "preflight for 'calc': ready to run" in out
    assert "module valid: yes" in out
    assert "entrypoint 'run' exported: yes" in out
    assert "digest matches manifest: yes" in out


def test_test_reports_a_not_ready_tool(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Report a valid module whose function has a different name."""
    tool = _tool(tmp_path, _CUSTOM_WASM)
    manifest = _manifest_file(tmp_path, content_digest=digest_bytes(_CUSTOM_WASM))
    args = _args("test", str(tool), "--manifest", str(manifest))
    assert args.func(args) == 1
    out = capsys.readouterr().out
    assert "preflight for 'calc': NOT ready" in out
    assert "entrypoint 'run' exported: no" in out
    assert "exported functions: other" in out
    assert "reason: entrypoint 'run' is not an exported function" in out


def test_test_emits_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Include native function exports and readiness in the JSON report."""
    args = _args(
        "test", str(_tool(tmp_path)), "--manifest", str(_manifest_file(tmp_path)), "--json"
    )
    assert args.func(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["exported_functions"] == ["run"]


def test_test_passes_a_custom_entrypoint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Use the selected function to preflight a differently named export."""
    tool = _tool(tmp_path, _CUSTOM_WASM)
    manifest = _manifest_file(tmp_path, content_digest=digest_bytes(_CUSTOM_WASM))
    args = _args(
        "test",
        str(tool),
        "--manifest",
        str(manifest),
        "--entrypoint",
        "other",
    )
    assert args.func(args) == 0
    assert "entrypoint 'other' exported: yes" in capsys.readouterr().out


def test_test_reports_missing_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing_tool = _args(
        "test", str(tmp_path / "nope.wasm"), "--manifest", str(_manifest_file(tmp_path))
    )
    assert missing_tool.func(missing_tool) == 2
    assert "could not read tool module" in capsys.readouterr().err

    bad_manifest = _args("test", str(_tool(tmp_path)), "--manifest", str(tmp_path / "no.json"))
    assert bad_manifest.func(bad_manifest) == 2
    assert "could not read manifest" in capsys.readouterr().err


def test_test_reports_a_missing_wasm_extra(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def _no_runtime(*_args: object, **_kwargs: object) -> PreflightReport:
        raise RuntimeError(
            "the WASM sandbox needs the optional extra: pip install 'synapse-channel[wasm]'"
        )

    args = _args("test", str(_tool(tmp_path)), "--manifest", str(_manifest_file(tmp_path)))
    assert _cmd_test(args, preflight=_no_runtime) == 2
    assert "synapse-channel[wasm]" in capsys.readouterr().err


def test_test_runs_end_to_end_against_the_real_runtime(tmp_path: Path) -> None:
    """Reach Wasmtime through the packaged CLI's normal entry point."""
    tool = _tool(tmp_path)
    manifest = _manifest_file(tmp_path)
    result = run_cli("sandbox", "test", str(tool), "--manifest", str(manifest))
    assert result.returncode == 0
    assert "ready to run" in result.stdout


# -- attestation -----------------------------------------------------------


@pytest.mark.parametrize("json_out", [False, True], ids=["text", "json"])
def test_run_attests_the_receipt_to_a_durable_store(tmp_path: Path, json_out: bool) -> None:
    """Persist the real run result in the CLI's chosen audit journal."""
    from synapse_channel.core.journal import EventKind
    from synapse_channel.core.persistence import EventStore

    db = tmp_path / "audit.db"
    result = run_cli(
        "sandbox",
        "run",
        str(_tool(tmp_path)),
        "--manifest",
        str(_manifest_file(tmp_path)),
        "--approve",
        "--attest",
        str(db),
        *(["--json"] if json_out else []),
    )

    assert result.returncode == 0, result.stderr

    store = EventStore(db)
    try:
        events = list(store.iter_events(kinds=[EventKind.SANDBOX_RUN]))
    finally:
        store.close()
    assert len(events) == 1
    if json_out:
        assert json.loads(result.stdout) == events[0].payload
        assert f"attested to {db}" in result.stderr
    else:
        assert f"attested to {db}" in result.stdout
        assert "ran 'calc'" in result.stdout
    assert events[0].payload["tool_id"] == "calc"
    assert events[0].payload["exit"] == EXIT_OK
    assert events[0].payload["content_digest"] == digest_bytes(_WASM)
    assert events[0].payload["output_digest"] == digest_bytes(b"7")


def test_run_without_attest_writes_no_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep a real run without an attestation flag free of journal files."""
    tool = _tool(tmp_path)
    manifest = _manifest_file(tmp_path)
    monkeypatch.chdir(tmp_path)
    args = _args("run", str(tool), "--manifest", str(manifest), "--approve")

    assert args.func(args) == 0
    assert set(tmp_path.iterdir()) == {tool, manifest}


@pytest.mark.parametrize("json_out", [False, True], ids=["text", "json"])
def test_run_reports_an_unwritable_attestation_target(tmp_path: Path, json_out: bool) -> None:
    """Report a real successful run followed by a journal write failure."""
    blocker = tmp_path / "occupied"
    blocker.write_text("not a directory", encoding="utf-8")
    result = run_cli(
        "sandbox",
        "run",
        str(_tool(tmp_path)),
        "--manifest",
        str(_manifest_file(tmp_path)),
        "--approve",
        "--attest",
        str(blocker / "audit.db"),
        *(["--json"] if json_out else []),
    )

    assert result.returncode == 2
    assert "could not attest it" in result.stderr
    assert result.stdout == ""


def test_record_sandbox_run_round_trips_through_the_journal(tmp_path: Path) -> None:
    """Preserve the historical fuel exit token in the journal."""
    from synapse_channel.core.journal import EventKind, record_sandbox_run
    from synapse_channel.core.persistence import EventStore

    manifest = CapabilityManifest(tool_id="calc", content_digest=digest_bytes(_WASM))
    receipt = build_run_receipt(
        manifest=manifest, inputs=b"", output=b"", exit="out_of_fuel", fuel_used=2, reason="ran out"
    )
    store = EventStore(tmp_path / "j.db")
    try:
        record_sandbox_run(store, dict(receipt))
        events = list(store.iter_events(kinds=[EventKind.SANDBOX_RUN]))
    finally:
        store.close()

    assert len(events) == 1
    assert events[0].payload["exit"] == "out_of_fuel"
    assert events[0].payload["reason"] == "ran out"
