# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests for the research object descriptions
"""Describe real benchmark folders and release folders, and refuse what does not fit."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tomllib
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from tools.build_release_csaf import csaf_filename
from tools.build_ro_crate import (
    CONTEXT,
    DOCUMENT,
    SPECIFICATION,
    CrateError,
    benchmarks_crate,
    main,
    release_crate,
)

from hang_guard import HANG_GUARD_SECONDS

ROOT = Path(__file__).resolve().parents[1]
MOMENT = datetime(2026, 12, 21, 22, 17, 22, tzinfo=timezone(timedelta(hours=1)))
REPOSITORY = "example/bus"
DOWNLOAD = "https://github.com/example/bus/releases/download/v1.2.3/"
RELEASE = (
    "pkg-1.2.3-py3-none-any.whl",
    "pkg-1.2.3.tar.gz",
    "synapse-channel-v1.2.3-cle.json",
    "synapse-channel-v1.2.3-sbom.cdx.json",
    "synapse-channel-v1.2.3-vex.cdx.json",
)


def _benchmarks(tmp_path: Path) -> Path:
    """Write two scripts, a result of one of them and a result of several runs."""
    folder = tmp_path / "benchmarks"
    (folder / "results" / "repeated").mkdir(parents=True)
    (folder / "wire.py").write_text('"""Measure the\nwire.\n\nMore."""\n', encoding="utf-8")
    (folder / "repeated_runs.py").write_text('"""Repeat a script."""\n', encoding="utf-8")
    (folder / "results" / "wire.json").write_text('{"µs": 1}\n', encoding="utf-8")
    (folder / "results" / "wire.json.license").write_text("licence\n", encoding="utf-8")
    (folder / "results" / "repeated" / "wire.json").write_text("{}\n", encoding="utf-8")
    return folder


def _release(tmp_path: Path, *more: str) -> Path:
    """Write the files that the release build has made by then, and the named ones."""
    folder = tmp_path / "release"
    folder.mkdir()
    for name in (*RELEASE, "SHA256SUMS", *more):
        (folder / name).write_text(f"content of {name}\n", encoding="utf-8")
    return folder


def _entities(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return the entities by their identifier, each of which may appear once."""
    graph = document["@graph"]
    entities = {entity["@id"]: entity for entity in graph}
    assert len(entities) == len(graph)
    return entities


def _links(value: object) -> list[str]:
    """Return every identifier that a value links to."""
    if isinstance(value, dict):
        return [value["@id"]] if set(value) == {"@id"} else []
    return [one for part in value for one in _links(part)] if isinstance(value, list) else []


def _assert_sound(document: dict[str, Any], root: str) -> dict[str, dict[str, Any]]:
    """Check what the standard requires of every document and return its entities."""
    entities = _entities(document)
    assert document["@context"] == CONTEXT
    assert entities[DOCUMENT]["conformsTo"] == {"@id": SPECIFICATION}
    assert entities[DOCUMENT]["about"] == {"@id": root}
    assert entities[root]["@type"] == "Dataset"
    assert {"name", "description", "datePublished", "license"} <= set(entities[root])
    for identifier, entity in entities.items():
        linked = [one for value in entity.values() for one in _links(value)]
        assert set(linked) <= {*entities, SPECIFICATION}, identifier
    files = {name for name, entity in entities.items() if "File" in entity["@type"]}
    assert files == set(_links(entities[root]["hasPart"]))
    return entities


def test_the_kept_description_of_the_benchmarks_fits_them() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "tools.build_ro_crate", "benchmarks"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )
    assert done.returncode == 0, done.stderr
    document = json.loads((ROOT / "benchmarks" / DOCUMENT).read_text(encoding="utf-8"))
    entities = _assert_sound(document, "./")
    kept = [*(ROOT / "benchmarks").glob("*.py"), *(ROOT / "benchmarks/results").rglob("*.json")]
    assert {path.relative_to(ROOT / "benchmarks").as_posix() for path in kept} <= set(entities)


def test_the_scripts_are_described_with_the_oldest_supported_python() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    document = benchmarks_crate(ROOT / "benchmarks", "2026-12-23")
    version = _entities(document)["https://www.python.org/"]["version"]
    assert project["requires-python"] == f">={version}"


def test_each_result_names_its_script_its_size_and_its_digest(tmp_path: Path) -> None:
    folder = _benchmarks(tmp_path)
    entities = _assert_sound(benchmarks_crate(folder, "2026-12-23"), "./")
    data = (folder / "results" / "wire.json").read_bytes()
    result = entities["results/wire.json"]
    assert (result["contentSize"], result["sha256"]) == (
        str(len(data)),
        hashlib.sha256(data).hexdigest(),
    )
    assert result["description"] == "Result of wire.py."
    assert entities["wire.py"]["description"] == "Measure the wire."
    assert entities["#run-wire"]["instrument"] == {"@id": "wire.py"}
    assert entities["#run-repeated/wire"]["instrument"] == [
        {"@id": "repeated_runs.py"},
        {"@id": "wire.py"},
    ]
    assert entities["#run-repeated/wire"]["result"] == {"@id": "results/repeated/wire.json"}
    assert "results/wire.json.license" not in entities


def test_a_result_under_another_name_or_without_a_script_is_listed_as_such(
    tmp_path: Path,
) -> None:
    folder = _benchmarks(tmp_path)
    (folder / "frame_signature_benchmark.py").write_text('"""Sign."""\n', encoding="utf-8")
    for name in ("frame_signature_key_set_benchmark.json", "a2a_event_snapshots.json"):
        (folder / "results" / name).write_text("{}\n", encoding="utf-8")
    entities = _assert_sound(benchmarks_crate(folder, "2026-12-23"), "./")
    run = entities["#run-frame_signature_key_set_benchmark"]
    assert run["instrument"] == {"@id": "frame_signature_benchmark.py"}
    snapshots = entities["results/a2a_event_snapshots.json"]
    assert snapshots["description"] == "Result without a kept script."
    assert "#run-a2a_event_snapshots" not in entities


def test_a_changed_result_is_refused_until_the_description_is_written_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _benchmarks(tmp_path)
    check = ["benchmarks", "--directory", str(folder)]
    assert main(check) == 1
    assert DOCUMENT in capsys.readouterr().err
    assert main([*check, "--date", "2026-12-23"]) == 0
    assert main(check) == 0
    assert "fits the scripts and results" in capsys.readouterr().out
    (folder / "results" / "wire.json").write_text('{"µs": 2}\n', encoding="utf-8")
    assert main(check) == 1
    assert "build_ro_crate benchmarks --date YYYY-MM-DD" in capsys.readouterr().err
    assert main([*check, "--date", "2026-12-24"]) == 0
    assert main(check) == 0
    kept = json.loads((folder / DOCUMENT).read_text(encoding="utf-8"))
    assert _entities(kept)["./"]["datePublished"] == "2026-12-24"


@pytest.mark.parametrize(
    ("kept", "reason"),
    [("{", "cannot read"), ('{"@graph": 1}', "cannot read"), ('{"@graph": []}', "no root entity")],
)
def test_an_unusable_kept_description_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kept: str, reason: str
) -> None:
    folder = _benchmarks(tmp_path)
    (folder / DOCUMENT).write_text(kept, encoding="utf-8")
    assert main(["benchmarks", "--directory", str(folder)]) == 1
    assert reason in capsys.readouterr().err


@pytest.mark.parametrize(
    ("place", "text", "reason"),
    [
        ("wire.py", "x = 1\n", "no docstring"),
        ("wire.py", "def\n", "cannot parse"),
        ("results/other.json", "{}\n", "no script other.py; name it in OTHER_SCRIPTS"),
    ],
)
def test_a_script_or_result_that_explains_nothing_is_refused(
    tmp_path: Path, place: str, text: str, reason: str
) -> None:
    folder = _benchmarks(tmp_path)
    (folder / place).write_text(text, encoding="utf-8")
    with pytest.raises(CrateError, match=reason):
        benchmarks_crate(folder, "2026-12-23")


def test_a_folder_without_results_is_refused(tmp_path: Path) -> None:
    with pytest.raises(CrateError, match="holds no results"):
        benchmarks_crate(tmp_path, "2026-12-23")


def test_a_release_is_described_under_its_download_addresses(tmp_path: Path) -> None:
    advisory = csaf_filename("SYNAPSE-CHANNEL-GHSA-2345-6789-cfgh")
    folder = _release(tmp_path, advisory)
    page = "https://github.com/example/bus/releases/tag/v1.2.3"
    entities = _assert_sound(release_crate(folder, "1.2.3", REPOSITORY, MOMENT), page)
    assert _links(entities[page]["hasPart"]) == [
        DOWNLOAD + name for name in sorted((*RELEASE, advisory))
    ]
    wheel = entities[DOWNLOAD + RELEASE[0]]
    assert wheel["encodingFormat"] == "application/zip"
    assert wheel["sha256"] == hashlib.sha256((folder / RELEASE[0]).read_bytes()).hexdigest()
    assert "CSAF 2.0" in entities[DOWNLOAD + advisory]["description"]
    assert {entities[page]["datePublished"], wheel["sdDatePublished"]} == {"2026-12-21T21:17:22Z"}


@pytest.mark.parametrize("name", RELEASE)
def test_a_release_without_one_of_its_files_is_refused(tmp_path: Path, name: str) -> None:
    folder = _release(tmp_path)
    (folder / name).unlink()
    with pytest.raises(CrateError, match="has 0 files"):
        release_crate(folder, "1.2.3", REPOSITORY, MOMENT)


@pytest.mark.parametrize(
    ("name", "reason"),
    [("other-1.2.3.tar.gz", "has 2 files"), ("notes.txt", "without a description: notes.txt")],
)
def test_a_second_or_an_unknown_file_is_refused(tmp_path: Path, name: str, reason: str) -> None:
    with pytest.raises(CrateError, match=reason):
        release_crate(_release(tmp_path, name), "1.2.3", REPOSITORY, MOMENT)


@pytest.mark.parametrize(
    ("version", "repository", "moment", "reason"),
    [
        ("1.2", REPOSITORY, MOMENT, "is not X.Y.Z"),
        ("1.2.3", "bus", MOMENT, "is not owner/name"),
        ("1.2.3", REPOSITORY, datetime(2026, 12, 21), "no time zone"),
    ],
)
def test_a_malformed_release_is_refused(
    tmp_path: Path, version: str, repository: str, moment: datetime, reason: str
) -> None:
    with pytest.raises(CrateError, match=reason):
        release_crate(_release(tmp_path), version, repository, moment)


def test_the_command_writes_the_release_description_beside_the_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _release(tmp_path)
    command = ["release", "--directory", str(folder), "--version", "1.2.3"]
    command += ["--repository", REPOSITORY, "--timestamp"]
    assert main([*command, "yesterday"]) == 1
    assert "refused" in capsys.readouterr().err
    assert main([*command, MOMENT.isoformat()]) == 0
    written = folder / f"synapse-channel-v1.2.3-{DOCUMENT}"
    text = written.read_text(encoding="utf-8")
    assert json.loads(text) == release_crate(folder, "1.2.3", REPOSITORY, MOMENT.astimezone(UTC))
    assert main([*command, MOMENT.isoformat()]) == 0
    assert written.read_text(encoding="utf-8") == text
