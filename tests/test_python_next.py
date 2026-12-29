# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the prerelease lane's census, baseline, comparison and ledger
"""Pin how ``python-next`` sorts the lock and when it fails.

The lane may fail only for a real difference of the prerelease. These tests hold
each side of that line: a missing wheel is reported and never fails the run, while
a test that passed on 3.15 and fails on the prerelease always does.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from packaging.version import Version
from tools import python_next as lane

from hang_guard import HANG_GUARD_SECONDS
from https_site_support import Answer, PublicSites

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / ".github" / "ci-exception-ledger.json"
WORKFLOW = ROOT / ".github" / "workflows" / "python-next.yml"
REQUIREMENTS = ROOT / ".github" / "requirements"
SOURCE = "a" * 40

LOCK = """\
# header comment
cffi==2.1.1 ; platform_python_implementation != 'PyPy' \\
    --hash=sha256:aaa \\
    --hash=sha256:bbb
    # via cryptography
packaging==26.3 \\
    --hash=sha256:ccc
backrefs==8.2 \\
    --hash=sha256:ddd
pywin32==312 ; sys_platform == 'win32' \\
    --hash=sha256:eee
"""

FILES = {
    "cffi": ["cffi-2.1.1-cp315-cp315-manylinux_2_28_x86_64.whl", "cffi-2.1.1.tar.gz"],
    "packaging": ["packaging-26.3-py3-none-any.whl", "packaging-26.3.tar.gz"],
    "backrefs": ["backrefs-8.2-py315-none-any.whl", "backrefs-8.2.tar.gz"],
    "pywin32": ["pywin32-312-cp315-cp315-win_amd64.whl"],
}


def _census(pure: tuple[str, ...] = ("backrefs",)) -> lane.Census:
    return lane.take_census(
        lane.parse_lock(LOCK),
        fetch=lambda name, version: FILES[name],
        accepts=lambda name: "-py3-none-any" in name,
        applies=lambda marker: "win32" not in marker,
        pure_sdists=pure,
        python="3.16.0alpha2",
    )


def test_the_lock_is_split_into_pins_with_their_hash_lines() -> None:
    entries = lane.parse_lock(LOCK)
    assert [(entry.name, entry.version) for entry in entries] == [
        ("cffi", "2.1.1"),
        ("packaging", "26.3"),
        ("backrefs", "8.2"),
        ("pywin32", "312"),
    ]
    assert entries[0].marker == "platform_python_implementation != 'PyPy'"
    assert entries[0].block.endswith("    # via cryptography\n")
    assert "--hash=sha256:bbb" in entries[0].block
    assert entries[1].marker is None


def test_a_line_that_is_not_an_exact_pin_is_refused() -> None:
    with pytest.raises(ValueError, match="not an exact pin"):
        lane.parse_lock("cffi>=2\n")


def test_pins_sort_into_installable_missing_and_excluded() -> None:
    census = _census()
    assert [entry.name for entry in census.installable] == ["packaging", "backrefs"]
    assert census.missing == ["cffi==2.1.1"]
    assert census.excluded == ["pywin32==312"]


def test_a_pure_source_archive_counts_only_when_it_is_named() -> None:
    assert "backrefs==8.2" in _census(pure=()).missing


def test_the_ledger_row_expires_at_the_first_release_candidate() -> None:
    assert not lane.has_expired((3, 16, "alpha"), "3.16.0rc1")
    assert not lane.has_expired((3, 16, "beta"), "3.16.0rc1")
    assert lane.has_expired((3, 16, "candidate"), "3.16.0rc1")
    assert lane.has_expired((3, 16, "final"), "3.16.0rc1")
    assert not lane.has_expired((3, 17, "candidate"), "3.16.0rc1")
    with pytest.raises(ValueError, match="first release candidate"):
        lane.has_expired((3, 16, "alpha"), "3.16.0b1")


def test_the_live_ledger_holds_one_unexpired_row_for_the_lane() -> None:
    """The row names the workflow, its exact failure condition and its expiry."""
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    assert lane.ledger_expiry(ledger) == "3.16.0rc1"
    (row,) = [row for row in ledger["exceptions"] if row["workflow"] == lane.LEDGER_WORKFLOW]
    assert (ROOT / row["workflow"]).is_file()
    assert "passed in the green 3.15 ci lane of the same commit" in row["fails_when"]
    assert row["missing_wheels_at_record"]
    with pytest.raises(ValueError, match="exactly one row"):
        lane.ledger_expiry({"exceptions": []})


def test_the_workflow_runs_weekly_or_by_hand_and_never_blocks_a_push() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^on:\n  schedule:\n    #[^\n]*\n    - cron: ", text, re.MULTILINE)
    assert "  workflow_dispatch:\n" in text
    assert "push:" not in text and "pull_request" not in text
    assert "continue-on-error" not in text
    assert "--expected-shards 8" in text and "shard: [0, 1, 2, 3, 4, 5, 6, 7]" in text


def test_a_failing_test_does_not_end_the_step_that_records_it() -> None:
    """The runner's shell ends a step at the first failing command, so pytest's is caught."""
    text = WORKFLOW.read_text(encoding="utf-8")
    calls = text.split("bash tools/run_delegated_tests.sh ")[1:]
    assert len(calls) == 2
    for call in calls:
        command = call.split("\n", call.count("\\\n", 0, call.index("status=")) + 1)
        assert command[-2].endswith("|| status=$?")


def test_the_control_run_has_the_shards_packages_and_no_others() -> None:
    """What the shard could not install stays absent, so only the interpreter differs."""
    shard, control = (
        WORKFLOW.read_text(encoding="utf-8")
        .split('python-version: "3.16"')[-1]
        .split("- name: List the failures that name no missing wheel")
    )
    control = control.split("actions/upload-artifact")[0]
    assert 'python-version: "3.15"' in control
    for lock in ("census/installable.txt", ".github/requirements/requirements-python-next.txt"):
        assert f"-r {lock}" in shard and f"-r {lock}" in control
    assert "requirements-ci-tpm.txt" in shard and "requirements-ci-tpm.txt" not in control


def test_the_lane_replaces_the_test_plugin_only_while_the_lock_holds_an_older_one() -> None:
    """The lane's own pin comes after the lock's, and it goes with the first newer lock."""
    own = REQUIREMENTS / "requirements-python-next.txt"
    (pin,) = lane.parse_lock(own.read_text(encoding="utf-8"))
    lock = lane.parse_lock((REQUIREMENTS / "requirements-dev.txt").read_text(encoding="utf-8"))
    (locked,) = [entry for entry in lock if entry.name == pin.name]
    assert Version(locked.version) < Version(pin.version), f"remove {own.name} and its step"
    text = WORKFLOW.read_text(encoding="utf-8")
    assert text.count(own.name) == 2  # the shard and its control run
    assert text.index("-r census/installable.txt") < text.index(own.name)


def test_the_lane_collects_exactly_the_files_ci_collects() -> None:
    files = lane.ci_pytest_files((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    assert files.startswith("python_files=test_*.py ")
    with pytest.raises(ValueError, match="exactly once"):
        lane.ci_pytest_files("env:\n  OTHER: x\n")


def _artifact(index: int, called: list[str], **main: Any) -> dict[str, Any]:
    fields = {"source": SOURCE, "lane": "linux-3.15", "success": True, "count": 2}
    fields.update(main)
    return {
        "main": {"index": index, "called": called, **fields},
        "native": {"called": [f"native-{index}"]},
    }


def test_the_baseline_is_every_test_called_in_the_green_lane() -> None:
    passed = lane.baseline_passed(
        [_artifact(0, ["t::a"]), _artifact(1, ["t::b"])], source=SOURCE, lane="linux-3.15"
    )
    assert passed == {"t::a", "t::b", "native-0", "native-1"}


@pytest.mark.parametrize(
    ("artifacts", "message"),
    [
        ([_artifact(0, ["t::a"])], "incomplete"),
        ([_artifact(0, []), _artifact(1, [], source="b" * 40)], "not a green"),
        ([_artifact(0, []), _artifact(1, [], success=False)], "not a green"),
        ([_artifact(0, []), _artifact(1, [], lane="linux-3.14")], "not a green"),
    ],
    ids=["missing-shard", "other-commit", "red-shard", "other-lane"],
)
def test_a_baseline_that_is_not_one_whole_green_lane_is_refused(
    artifacts: list[dict[str, Any]], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        lane.baseline_passed(artifacts, source=SOURCE, lane="linux-3.15")


def _record(
    tests: dict[str, str],
    *,
    messages: dict[str, str] | None = None,
    errors: list[dict[str, str]] | None = None,
    exitstatus: int = 1,
) -> dict[str, Any]:
    return {
        "exitstatus": exitstatus,
        "tests": tests,
        "messages": messages or {},
        "collection_errors": errors or [],
    }


def test_only_a_test_that_passed_on_3_15_and_fails_here_is_a_delta() -> None:
    record = _record({"t::was_green": "failed", "t::was_skipped": "error", "t::fine": "passed"})
    result = lane.compare([record], baseline={"t::was_green", "t::fine"}, missing=[])
    assert result.deltas == ["t::was_green"]
    assert result.uncompared == ["t::was_skipped"]
    assert result.ran == 3
    assert result.failed


def test_a_test_that_passed_on_3_15_and_skips_here_is_listed_but_never_fails() -> None:
    record = _record({"t::optional": "skipped", "t::new_skip": "skipped"})
    result = lane.compare([record], baseline={"t::optional"}, missing=[])
    assert result.skipped_here == ["t::optional"]
    assert result.ran == 0
    assert not result.failed
    summary = lane.render_summary(result, census={"python": "3.16", "missing": []}, source=SOURCE)
    assert "### Skipped here, passed on 3.15 (1)" in summary and "`t::optional`" in summary


def test_a_missing_wheel_or_unprepared_fixture_is_reported_and_never_fails() -> None:
    yaml_error = "E   ModuleNotFoundError: No module named 'yaml'"
    record = _record(
        {"t::needs_grpc": "failed", "t::legacy": "error", "t::ok": "passed"},
        messages={
            "t::needs_grpc": "ModuleNotFoundError: No module named 'grpc.aio'",
            "t::legacy": "AssertionError: Prepare the historical hub fixture: python -m pip ...",
        },
        errors=[{"nodeid": "tests/test_yaml_config.py", "error": yaml_error}],
    )
    result = lane.compare(
        [record],
        baseline={"t::needs_grpc", "t::legacy", "t::ok"},
        missing=["grpcio==1.85.1", "pyyaml==6.0.4"],
        unavailable=["legacy-release fixture"],
    )
    assert result.not_run == {
        "pyyaml": ["tests/test_yaml_config.py"],
        "grpcio": ["t::needs_grpc"],
        "legacy-release fixture": ["t::legacy"],
    }
    assert not result.failed


def test_a_fixture_message_counts_only_when_the_shard_could_not_prepare_it() -> None:
    record = _record(
        {"t::legacy": "error"}, messages={"t::legacy": "Prepare the historical hub fixture"}
    )
    result = lane.compare([record], baseline={"t::legacy"}, missing=[])
    assert result.deltas == ["t::legacy"]


def test_what_fails_in_the_control_run_too_is_listed_and_never_fails() -> None:
    """A program that could not import a missing wheel reports only its exit status."""
    record = _record(
        {
            "t::behind_a_program": "failed",
            "t::real": "failed",
            "t::new": "failed",
            "t::ok": "passed",
        },
        messages={name: "assert 2 == 0" for name in ("t::behind_a_program", "t::real", "t::new")},
        errors=[{"nodeid": "tests/test_x.py", "error": "ImportError: the extra is missing"}],
    )
    control = _record(
        {"t::behind_a_program": "error", "t::real": "passed", "t::new": "failed"},
        errors=[{"nodeid": "tests/test_x.py", "error": "ImportError: the extra is missing"}],
    )
    baseline = {"t::behind_a_program", "t::real", "t::ok"}
    result = lane.compare([record], baseline=baseline, missing=[], controls=[control])
    assert result.failed_in_control == ["t::behind_a_program", "t::new", "tests/test_x.py"]
    assert result.deltas == ["t::real"]
    assert not result.import_failures and not result.uncompared
    summary = lane.render_summary(result, census={"python": "3.16", "missing": []}, source=SOURCE)
    assert "### Not run: fails on 3.15 too without the missing wheels (3)" in summary


@pytest.mark.parametrize(("exitstatus", "deltas"), [(1, 0), (2, 1), (3, 1), (4, 1), (5, 0)])
def test_a_control_run_that_did_not_complete_excuses_nothing(exitstatus: int, deltas: int) -> None:
    record = _record({"t::a": "failed"}, messages={"t::a": "assert 2 == 0"})
    control = _record({"t::a": "failed"}, exitstatus=exitstatus)
    result = lane.compare([record], baseline={"t::a"}, missing=[], controls=[control])
    assert (len(result.deltas), result.failed) == (deltas, bool(deltas))


def test_an_import_failure_or_an_unfinished_shard_is_a_delta() -> None:
    broken = _record(
        {},
        errors=[{"nodeid": "tests/test_x.py", "error": "SyntaxError: invalid syntax"}],
        exitstatus=2,
    )
    absent = _record({}, errors=[{"nodeid": "tests/test_y.py", "error": "No module named 'zz'"}])
    result = lane.compare([broken, absent], baseline=set(), missing=["pyyaml==6.0.4"])
    assert result.import_failures == ["tests/test_x.py", "tests/test_y.py"]
    assert result.incomplete == ["shard record 0: pytest exit 2"]
    assert result.failed


def test_unknown_or_known_capabilities_are_checked() -> None:
    assert lane.unavailable_capabilities([{"unavailable": ["legacy-release fixture"]}]) == [
        "legacy-release fixture"
    ]
    with pytest.raises(ValueError, match="unknown capabilities"):
        lane.unavailable_capabilities([{"unavailable": ["nothing like it"]}])


def _write(path: Path, payload: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _compare_args(tmp_path: Path, *, expected: int = 1) -> list[str]:
    return [
        "compare",
        "--census",
        str(tmp_path / "census.json"),
        "--outcomes",
        str(tmp_path / "next"),
        "--capabilities",
        str(tmp_path / "next"),
        "--baseline",
        str(tmp_path / "baseline"),
        "--expected-shards",
        str(expected),
        "--source",
        SOURCE,
        "--summary",
        str(tmp_path / "summary.md"),
    ]


def _lay_out(tmp_path: Path, outcome: str, *, baseline: bool = True) -> None:
    _write(tmp_path / "census.json", {"python": "3.16.0alpha2", "missing": ["pyyaml==6.0.4"]})
    _write(tmp_path / "next/s0/outcomes-0.json", _record({"t::a": outcome}, exitstatus=0))
    _write(tmp_path / "next/s0/capabilities-0.json", {"unavailable": []})
    if baseline:
        artifact = {"main": {"index": 0, "called": ["t::a"], "source": SOURCE, "count": 1}}
        artifact["main"].update(lane="linux-3.15", success=True)
        _write(tmp_path / "baseline/pytest-shard-x-3.15-0/artifact.json", artifact)


def test_the_compare_command_fails_only_on_a_delta_and_summarises(tmp_path: Path) -> None:
    _lay_out(tmp_path, "passed")
    assert lane.main(_compare_args(tmp_path)) == 0
    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "`pyyaml==6.0.4`" in summary and "Verdict: passed" in summary
    _lay_out(tmp_path, "failed")
    assert lane.main(_compare_args(tmp_path)) == 1
    assert "Failed here, passed on 3.15 (1)" in (tmp_path / "summary.md").read_text("utf-8")


def test_the_unexplained_failures_of_a_shard_run_again_and_are_compared(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The three commands of the lane agree on one shard, from its record to the verdict."""
    _lay_out(tmp_path, "failed")
    record = _record(
        {"tests/test_m.py::a[x::y]": "failed", "t::a": "failed", "t::yaml": "error"},
        messages={
            "tests/test_m.py::a[x::y]": "assert 1 == 0",
            "t::a": "assert 1 == 0",
            "t::yaml": "No module named 'yaml'",
        },
        errors=[{"nodeid": "tests/test_z.py", "error": "ImportError: no such name"}],
    )
    shard = _write(tmp_path / "next/s0/outcomes-0.json", record)
    listed, files = tmp_path / "unexplained.json", tmp_path / "files.txt"
    command = ["unexplained", "--census", str(tmp_path / "census.json"), "--outcomes", str(shard)]
    command += ["--capabilities", str(shard.parent / "capabilities-0.json")]
    assert lane.main([*command, "--output", str(listed), "--files", str(files)]) == 0
    assert capsys.readouterr().out == "count=3\n"
    names = ["t::a", "tests/test_m.py::a[x::y]", "tests/test_z.py"]
    assert json.loads(listed.read_text(encoding="utf-8")) == names
    assert files.read_text(encoding="utf-8") == "t\ntests/test_m.py\ntests/test_z.py\n"

    errors = [{"nodeid": "tests/test_z.py", "error": "ImportError: no such name"}]
    control = _record(dict.fromkeys(names[:2], "failed"), errors=errors)
    _write(tmp_path / "next/s0/control-0.json", control)
    assert lane.main(_compare_args(tmp_path)) == 0
    _write(tmp_path / "next/s0/control-0.json", control | {"exitstatus": 4})
    assert lane.main(_compare_args(tmp_path)) == 1
    assert "Control runs that did not complete, not used: pytest exit [4]." in (
        tmp_path / "summary.md"
    ).read_text("utf-8")


def test_a_missing_shard_record_is_incomplete(tmp_path: Path) -> None:
    _lay_out(tmp_path, "passed")
    assert lane.main(_compare_args(tmp_path, expected=2)) == 1
    assert "only 1 of 2 shard records" in (tmp_path / "summary.md").read_text("utf-8")


def test_without_a_baseline_the_run_says_so_and_does_not_fail(tmp_path: Path) -> None:
    _lay_out(tmp_path, "failed", baseline=False)
    assert lane.main(_compare_args(tmp_path)) == 0
    assert "No green 3.15 baseline" in (tmp_path / "summary.md").read_text("utf-8")


def test_a_refused_baseline_fails_the_run(tmp_path: Path) -> None:
    """Artifacts that are present but not one green 3.15 lane of the commit are a failure."""
    _lay_out(tmp_path, "passed")
    artifact = tmp_path / "baseline/pytest-shard-x-3.15-0/artifact.json"
    refused = json.loads(artifact.read_text(encoding="utf-8"))
    refused["main"]["success"] = False
    artifact.write_text(json.dumps(refused), encoding="utf-8")
    assert lane.main(_compare_args(tmp_path)) == 1
    assert "Baseline refused" in (tmp_path / "summary.md").read_text("utf-8")


@pytest.mark.parametrize(
    ("exitstatus", "expected", "problem"),
    [(0, 2, "only 1 of 2 shard records"), (3, 1, "shard record 0: pytest exit 3")],
    ids=["missing-record", "interrupted-shard"],
)
def test_without_a_baseline_an_incomplete_run_still_fails(
    tmp_path: Path, exitstatus: int, expected: int, problem: str
) -> None:
    """Completeness of the prerelease run does not depend on a baseline being there."""
    _lay_out(tmp_path, "passed", baseline=False)
    _write(tmp_path / "next/s0/outcomes-0.json", _record({"t::a": "passed"}, exitstatus=exitstatus))
    assert lane.main(_compare_args(tmp_path, expected=expected)) == 1
    summary = (tmp_path / "summary.md").read_text("utf-8")
    assert "Shards that did not complete" in summary and problem in summary


def _choose_step_script() -> str:
    """Return the shell of the baseline job's ``choose`` step, as the runner sees it."""
    block = WORKFLOW.read_text(encoding="utf-8").split("id: choose", 1)[1]
    body = block.split("run: |\n", 1)[1]
    lines: list[str] = []
    for line in body.splitlines():
        if line.strip() and not line.startswith(" " * 10):
            break
        lines.append(line[10:])
    return "\n".join(lines) + "\n"


def _choose(
    folder: Path, answers: str, **settings: str
) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    """Run the ``choose`` step with a run list answered by the given shell lines."""
    command = folder / "bin" / "gh"
    command.parent.mkdir()
    command.write_text(f"#!/bin/sh\n{answers}\n", encoding="utf-8")
    command.chmod(0o755)
    outputs, summary = folder / "outputs", folder / "summary"
    env = dict(
        os.environ,
        PATH=f"{command.parent}{os.pathsep}{os.environ['PATH']}",
        GITHUB_OUTPUT=str(outputs),
        GITHUB_STEP_SUMMARY=str(summary),
        REPO="owner/repository",
        GH_TOKEN="unused",
        **{"WAIT_TIMES": "100", "WAIT_SECONDS": "180", **settings},
    )
    result = subprocess.run(
        ["bash", "-c", _choose_step_script()],
        env=env,
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    return result, outputs, summary


@pytest.mark.parametrize(
    ("answer", "status"),
    [("null null", 1), (f"{SOURCE} 4242", 0)],
    ids=["no-green-ci-run", "a-green-ci-run"],
)
def test_the_baseline_step_needs_a_green_ci_run(tmp_path: Path, answer: str, status: int) -> None:
    """An empty run list (jq prints null) fails the step instead of naming a null commit."""
    result, outputs, _summary = _choose(
        tmp_path, f'case "$*" in *ci.yml*) echo "{answer}";; *) echo 0;; esac'
    )
    assert result.returncode == status, result.stderr
    if status:
        assert "No green push ci run on main" in result.stdout
        assert not outputs.exists()
    else:
        assert f"source={SOURCE}" in outputs.read_text(encoding="utf-8")
        assert "run_id=4242" in outputs.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("busy", "quiet", "asked"),
    [(["0"], True, 1), (["3", "1", "0"], True, 3), (["2", "2", "2", "2"], False, 4)],
    ids=["quiet-at-once", "quiet-after-two-waits", "busy-to-the-end"],
)
def test_the_lane_waits_for_the_other_runs_before_it_puts_itself_off(
    tmp_path: Path, busy: list[str], quiet: bool, asked: int
) -> None:
    """The run list is asked again after each wait, and the last answer decides."""
    answers = tmp_path / "answers"
    answers.write_text("".join(f"{count}\n" for count in busy), encoding="utf-8")
    result, outputs, summary = _choose(
        tmp_path,
        f'case "$*" in *ci.yml*) echo "{SOURCE} 4242";; '
        f'*) echo ask >> "{tmp_path}/asked"; head -n 1 "{answers}"; '
        f'tail -n +2 "{answers}" > "{answers}.rest"; mv "{answers}.rest" "{answers}";; esac',
        WAIT_TIMES="3",
        WAIT_SECONDS="0",
    )
    assert result.returncode == 0, result.stderr
    assert f"quiet={str(quiet).lower()}" in outputs.read_text(encoding="utf-8")
    assert (tmp_path / "asked").read_text(encoding="utf-8").count("ask") == asked
    put_off = "2 other main runs were still in progress after 3 waits"
    assert (put_off in summary.read_text(encoding="utf-8")) is not quiet


def test_without_any_shard_record_the_run_fails(tmp_path: Path) -> None:
    _lay_out(tmp_path, "passed")
    (tmp_path / "next/s0/outcomes-0.json").unlink()
    assert lane.main(_compare_args(tmp_path)) == 1


def test_extract_prints_one_pins_block_or_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lock = tmp_path / "lock.txt"
    lock.write_text(LOCK, encoding="utf-8")
    assert lane.main(["extract", "--lock", str(lock), "--name", "Packaging"]) == 0
    assert capsys.readouterr().out == "packaging==26.3 \\\n    --hash=sha256:ccc\n"
    assert lane.main(["extract", "--lock", str(lock), "--name", "absent"]) == 2


def test_census_refuses_once_the_ledger_row_has_expired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _write(tmp_path / "ledger.json", json.loads(LEDGER.read_text(encoding="utf-8")))
    lock = tmp_path / "lock.txt"
    lock.write_text(LOCK, encoding="utf-8")
    monkeypatch.setattr(lane, "has_expired", lambda release, expires: True)
    args = ["census", "--lock", str(lock), "--ledger", str(ledger)]
    args += ["--output", str(tmp_path / "c.json"), "--filtered", str(tmp_path / "f.txt")]
    assert lane.main(args) == 1
    assert not (tmp_path / "c.json").exists()


def test_census_writes_the_installable_lock_and_the_missing_pins(tmp_path: Path) -> None:
    """The real command asks PyPI for the files of every pin that applies here."""
    rows = json.loads(LEDGER.read_text(encoding="utf-8"))
    for row in rows["exceptions"]:
        row["expires_at_release"] = "99.0.0rc1"
    ledger = _write(tmp_path / "ledger.json", rows)
    lock = tmp_path / "lock.txt"
    lock.write_text(LOCK, encoding="utf-8")
    extra = tmp_path / "extra.txt"
    extra.write_text("cffi==2.1.1 \\\n    --hash=sha256:aaa\n", encoding="utf-8")
    answers = {
        f"https://pypi.org/pypi/{entry.name}/{entry.version}/json": Answer(
            json.dumps({"urls": [{"filename": name} for name in FILES[entry.name]]}).encode()
        )
        for entry in lane.parse_lock(LOCK)
    }
    args = ["census", "--lock", str(lock), "--ledger", str(ledger), "--pure-sdist", "backrefs"]
    args += ["--report-lock", str(extra)]
    args += ["--output", str(tmp_path / "c.json"), "--filtered", str(tmp_path / "f.txt")]
    with PublicSites(tmp_path / "sites", answers) as sites:
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "python_next.py"), *args],
            capture_output=True,
            text=True,
            timeout=HANG_GUARD_SECONDS,
            check=False,
            env=sites.environment(),
        )
    assert result.returncode == 0, result.stderr
    assert set(answers) - {url for url, _ in sites.requests} == {
        "https://pypi.org/pypi/pywin32/312/json"
    }
    record = json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))
    assert "pywin32==312" in record["excluded"]
    # Which wheels this interpreter accepts depends on the lane running the test, so
    # only lane-independent facts are pinned: the pure wheel and the named pure
    # source installs, with their hash lines, and a pin in both locks is reported once.
    filtered = (tmp_path / "f.txt").read_text(encoding="utf-8")
    assert "packaging==26.3 \\\n    --hash=sha256:ccc\n" in filtered
    assert "backrefs==8.2 \\\n    --hash=sha256:ddd\n" in filtered
    assert "backrefs==8.2" not in record["missing"]
    assert len(record["missing"]) == len(set(record["missing"]))
