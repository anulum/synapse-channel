# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests for the release lifecycle document
"""Exercise the lifecycle document builder through its function and its command line."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from tools.build_release_cle import (
    CLE_SCHEMA,
    SUPPORT_ID,
    CleError,
    build_cle,
    main,
    previous_release,
)

ROOT = Path(__file__).resolve().parents[1]
MOMENT = datetime(2026, 12, 17, 11, 15, 51, tzinfo=timezone(timedelta(hours=1)))
WHEN = "2026-12-17T10:15:51Z"


def test_a_later_release_ends_support_for_every_earlier_version() -> None:
    """The release event and the end of support of everything below, newest first."""
    document = build_cle("0.99.80", "0.99.79", "synapse-channel", "Anulum/Synapse-Channel", MOMENT)
    assert document["$schema"] == CLE_SCHEMA
    assert document["identifier"] == "pkg:pypi/synapse-channel"
    assert document["updatedAt"] == WHEN
    assert document["definitions"] == {
        "support": [
            {
                "id": SUPPORT_ID,
                "description": (
                    "The latest release receives security fixes; older releases are "
                    "not maintained, so every earlier release is out of support from "
                    "the day its successor is released."
                ),
                "url": "https://github.com/Anulum/Synapse-Channel/blob/main/SECURITY.md",
            }
        ]
    }
    assert document["events"] == [
        {
            "id": 2,
            "type": "endOfSupport",
            "effective": WHEN,
            "published": WHEN,
            "versions": [{"range": "vers:semver/<0.99.80"}],
            "supportId": SUPPORT_ID,
        },
        {"id": 1, "type": "released", "effective": WHEN, "published": WHEN, "version": "0.99.80"},
    ]


def test_the_first_release_only_records_its_release() -> None:
    document = build_cle(
        "1.0.0", None, "synapse-channel", "anulum/synapse-channel", datetime(2026, 1, 2, tzinfo=UTC)
    )
    assert document["events"] == [
        {
            "id": 1,
            "type": "released",
            "effective": "2026-01-02T00:00:00Z",
            "published": "2026-01-02T00:00:00Z",
            "version": "1.0.0",
        }
    ]


@pytest.mark.parametrize(
    ("version", "tags", "previous"),
    [
        ("0.15.1", ["v0.14.0", "v0.15.0", "v0.15.1", "nightly", "v1.0"], "0.15.0"),
        ("0.15.1", ["v0.15.1"], None),
        ("0.10.0", ["v0.9.1", "v0.8.2", "v0.10.1"], "0.9.1"),
        ("1.0.0", [], None),
    ],
    ids=["skips-itself-and-others", "only-itself", "numeric-order", "no-tags"],
)
def test_the_previous_release_is_the_newest_tag_below(
    version: str, tags: list[str], previous: str | None
) -> None:
    assert previous_release(version, tags) == previous


@pytest.mark.parametrize(
    ("version", "previous", "package", "repository", "moment", "message"),
    [
        ("0.15", None, "synapse-channel", "anulum/sc", MOMENT, "is not X.Y.Z"),
        ("0.15.1", "0.15", "synapse-channel", "anulum/sc", MOMENT, "is not X.Y.Z"),
        ("0.15.1", "0.15.1", "synapse-channel", "anulum/sc", MOMENT, "is not below 0.15.1"),
        ("0.15.1", None, "Synapse_Channel", "anulum/sc", MOMENT, "is not a normalised PyPI name"),
        ("0.15.1", None, "synapse-channel", "anulum", MOMENT, "is not owner/name"),
        (
            "0.15.1",
            None,
            "synapse-channel",
            "anulum/sc",
            datetime(2026, 12, 17),
            "has no time zone",
        ),
    ],
    ids=[
        "bad-version",
        "bad-previous",
        "previous-not-below",
        "package-not-normalised",
        "bad-repository",
        "naive-time",
    ],
)
def test_a_release_that_cannot_be_described_is_refused(
    version: str,
    previous: str | None,
    package: str,
    repository: str,
    moment: datetime,
    message: str,
) -> None:
    """A malformed version, package, repository or time refuses the document."""
    with pytest.raises(CleError, match=message):
        build_cle(version, previous, package, repository, moment)


def _arguments(
    tmp_path: Path, version: str = "0.15.1", timestamp: str = MOMENT.isoformat()
) -> list[str]:
    """Return a full command line that writes into ``tmp_path``."""
    return [
        "--version",
        version,
        "--tag",
        "v0.15.0",
        "--tag",
        "v0.15.1",
        "--package",
        "synapse-channel",
        "--repository",
        "anulum/synapse-channel",
        "--timestamp",
        timestamp,
        "--output",
        str(tmp_path / "cle.json"),
    ]


def test_the_command_line_writes_the_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(_arguments(tmp_path)) == 0
    document = json.loads((tmp_path / "cle.json").read_text(encoding="utf-8"))
    assert [event["type"] for event in document["events"]] == ["endOfSupport", "released"]
    assert "0.15.1: 2 lifecycle event(s)" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("version", "timestamp", "message"),
    [
        ("0.15", MOMENT.isoformat(), "is not X.Y.Z"),
        ("0.15.1", "yesterday", "Invalid isoformat"),
    ],
    ids=["bad-version", "bad-timestamp"],
)
def test_the_command_line_refuses_bad_input(
    tmp_path: Path, version: str, timestamp: str, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(_arguments(tmp_path, version, timestamp)) == 1
    assert message in capsys.readouterr().err
    assert not (tmp_path / "cle.json").exists()


def test_the_command_runs_as_a_script(tmp_path: Path) -> None:
    """The release workflow runs the builder by path."""
    done = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "build_release_cle.py"), *_arguments(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
