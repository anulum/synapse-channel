# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — reviewed repository lure regression
"""Exercise public discovery CLI rejection on synthetic hosts shaped like the reviewed lures."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from tools import vendor_discovery as discovery
from tools import vendor_host_inspection as inspection

# Synthetic fixture names in the shapes the reviewed lures had: hyphenated owners,
# digits, and several hyphenated repository words. None is taken from a review.
LURE_HOSTS = (
    "lure-owner-01/alpha-download-page",
    "lureowner02/bravo-download-kit",
    "lure03/charlie-download",
    "lure-owner-04-x/delta-download-page",
    "lure2026-owner/echo-download-kit",
    "lure06/foxtrot-download",
    "lure-owner-07/golf-download-page",
    "lure-2024-owner-kit/hotel-download",
    "lureowner09-x/india-download-kit",
    "lure10/juliet-download-page",
    "lureowner11/kilo-download",
)
BLOB = ".github/AbCdEfGhIjKlMn"
WORKFLOW = ".github/workflows/update.yml"


def _encoded(text: str) -> dict[str, str]:
    return {"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}


def _host(name: str) -> dict[str, Any]:
    owner, project = name.split("/")
    return {
        "full_name": name,
        "name": project,
        "owner": {"login": owner},
        "html_url": f"https://github.com/{name}",
        "updated_at": "2026-09-23T00:00:00Z",
        "pushed_at": "2026-09-23T00:00:00Z",
        "default_branch": "main",
        "has_pages": True,
        "language": "HTML",
        "license": None,
    }


def _api(name: str) -> dict[str, Any]:
    owner, project = name.split("/")
    base = f"https://api.github.com/repos/{name}"
    return {
        f"{base}/git/trees/main?recursive=1": {
            "tree": [
                {"path": path, "type": "blob"}
                for path in ("README.md", "index.html", BLOB, WORKFLOW)
            ],
            "truncated": False,
        },
        f"{base}/contents/README.md": _encoded(
            f"# {project}\nDownload Link: https://{owner}.github.io/{project}/\n"
        ),
        f"{base}/contents/{WORKFLOW}": _encoded(
            f"on:\n  schedule:\n    - cron: '*/5 * * * *'\n"
            f"permissions:\n  contents: write\n"
            "jobs:\n  update:\n    steps:\n"
            f"      - run: git -c user.name=bot commit -m update {BLOB}\n"
        ),
    }


def test_reviewed_hosts_rejected_by_public_cli(tmp_path: Path) -> None:
    """Each lure-shaped host is excluded from host integration by its inspectable structure."""
    config_path = tmp_path / "review.json"
    config = json.loads(discovery.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["review_owner"] = "fixture/reviewer"
    config["reviewed_at"] = datetime.now(UTC).date().isoformat()
    config_path.write_text(json.dumps(config), encoding="utf-8")
    api: dict[str, Any] = {}
    for name in LURE_HOSTS:
        api.update(_api(name))
    fixture = {
        "models_dev": {},
        "github_hosts": {
            "items": [_host(name) for name in LURE_HOSTS],
            "total_count": len(LURE_HOSTS),
            "incomplete_results": False,
        },
        "mcp_registry": [{"servers": [], "metadata": {"count": 0}}],
        "github_api": api,
    }
    source = tmp_path / "source.json"
    source.write_text(json.dumps(fixture), encoding="utf-8")
    catalog = tmp_path / "catalog.json"
    catalog.write_text('{"schema":1,"checked_at":null,"sources":{},"candidates":{}}')
    report = tmp_path / "report.json"
    proposal = tmp_path / "proposal.json"
    result = subprocess.run(
        [
            sys.executable,
            "tools/vendor_discovery.py",
            "--config",
            str(config_path),
            "--fixture",
            str(source),
            "--catalog",
            str(catalog),
            "--report",
            str(report),
            "--next-catalog",
            str(proposal),
            "--strict",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    rows = json.loads(report.read_text())["review_queue"]
    assert {row["key"] for row in rows} == {f"host:{name}" for name in LURE_HOSTS}
    assert all(row["status"] == "rejected" and row["suggested_lane"] is None for row in rows)
    assert all(row["evidence"][0]["claims"]["inspection"] == "rejected_lure" for row in rows)
    repeat = tmp_path / "repeat.json"
    repeat_proposal = tmp_path / "repeat-proposal.json"
    repeated = subprocess.run(
        [
            sys.executable,
            "tools/vendor_discovery.py",
            "--config",
            str(config_path),
            "--fixture",
            str(source),
            "--catalog",
            str(proposal),
            "--report",
            str(repeat),
            "--next-catalog",
            str(repeat_proposal),
            "--strict",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert repeated.returncode == 0, repeated.stderr
    assert json.loads(repeat.read_text())["counts"]["review_queue"] == 0
    assert all(
        row["status"] == "rejected"
        for row in json.loads(repeat_proposal.read_text())["candidates"].values()
    )


def _discover(tmp_path: Path, name: str, fixture: dict[str, Any], catalog: Path) -> Path:
    """Run the real CLI under --strict on one fixture and catalog; return the proposed catalog."""
    config_path = tmp_path / "review.json"
    config = json.loads(discovery.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["review_owner"] = "fixture/reviewer"
    config["reviewed_at"] = datetime.now(UTC).date().isoformat()
    config_path.write_text(json.dumps(config), encoding="utf-8")
    source = tmp_path / f"{name}-source.json"
    source.write_text(json.dumps(fixture), encoding="utf-8")
    proposal = tmp_path / f"{name}-proposal.json"
    result = subprocess.run(
        [
            sys.executable,
            "tools/vendor_discovery.py",
            "--config",
            str(config_path),
            "--fixture",
            str(source),
            "--catalog",
            str(catalog),
            "--report",
            str(tmp_path / f"{name}-report.json"),
            "--next-catalog",
            str(proposal),
            "--strict",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return proposal


def test_a_rejected_lure_padded_past_the_inspection_bounds_stays_rejected(tmp_path: Path) -> None:
    """A tree grown too large to read never lifts an earlier rejection or earns a lane."""
    api: dict[str, Any] = {}
    for name in LURE_HOSTS:
        api.update(_api(name))
    fixture: dict[str, Any] = {
        "models_dev": {},
        "github_hosts": {
            "items": [_host(name) for name in LURE_HOSTS],
            "total_count": len(LURE_HOSTS),
            "incomplete_results": False,
        },
        "mcp_registry": [{"servers": [], "metadata": {"count": 0}}],
        "github_api": api,
    }
    empty = tmp_path / "catalog.json"
    empty.write_text('{"schema":1,"checked_at":null,"sources":{},"candidates":{}}')
    rejected = _discover(tmp_path, "first", fixture, empty)
    padded_hosts = LURE_HOSTS[: discovery.MAX_TOO_LARGE_HOSTS]
    assert len(padded_hosts) < len(LURE_HOSTS)
    for name in padded_hosts:
        api[f"https://api.github.com/repos/{name}/git/trees/main?recursive=1"] = {
            "truncated": True,
            "tree": [],
        }
    padded = _discover(tmp_path, "padded", fixture, rejected)
    report = json.loads((tmp_path / "padded-report.json").read_text())
    assert report["inspection"]["host_too_large"] == len(padded_hosts)
    assert report["inspection"]["host_rejected"] == len(LURE_HOSTS) - len(padded_hosts)
    assert all(
        row["status"] == "rejected" and row["suggested_lane"] is None
        for row in report["review_queue"]
    )
    candidates = json.loads(padded.read_text())["candidates"]
    assert {key for key in candidates} == {f"host:{name}" for name in LURE_HOSTS}
    assert all(row["status"] == "rejected" for row in candidates.values())


def test_positive_source_and_broken_repository_are_distinct() -> None:
    """A source tree outranks fresh lures; an MCP 404 remains ineligible."""
    host = _host("established/agent")
    host["has_pages"] = False
    host["license"] = {"spdx_id": "MIT"}
    result = inspection.inspect_host(
        host,
        fetch=lambda url: {"truncated": False, "tree": [{"path": "src/agent.py", "type": "blob"}]},
    )
    assert result == {"code_file_count": 1, "inspection": "code_present"}

    def missing(url: str) -> dict[str, Any]:
        raise inspection.RepositoryMissing("absent")

    assert (
        inspection.repository_reachability("https://github.com/a2awire/nonexistent", fetch=missing)
        == "unreachable"
    )
    assert (
        inspection.repository_reachability(
            "https://github.com/a2awire/old-name",
            fetch=lambda _url: {"full_name": "a2awire/new-name"},
        )
        == "unreachable"
    )
    assert (
        inspection.repository_reachability("https://other.example/a2awire/nonexistent")
        == "unsupported_url"
    )


def test_mcp_broken_repository_is_recorded_and_excluded() -> None:
    """The reviewed a2awire 404 survives the collection and review path."""
    name = "com.a2awire/benchmark-resume-review-2026-09-19-7185eb28"
    fixture = {
        "models_dev": {},
        "github_hosts": {"items": [], "total_count": 0, "incomplete_results": False},
        "mcp_registry": [
            {
                "servers": [
                    {
                        "server": {
                            "name": name,
                            "title": name,
                            "version": "1.0.0",
                            "repository": {"url": "https://github.com/ee324/a2awire"},
                            "remotes": [],
                        },
                        "_meta": {
                            "io.modelcontextprotocol.registry/official": {"status": "active"}
                        },
                    }
                ],
                "metadata": {"count": 1},
            }
        ],
        "github_api": {"https://api.github.com/repos/ee324/a2awire": {"_http_status": 404}},
    }
    now = datetime(2026, 9, 23, tzinfo=UTC)
    rows, errors, complete = discovery.collect(fixture=fixture, now=now)
    assert errors == {}
    assert complete["mcp_repository_check"] is True
    config, previous = discovery.load_inputs(discovery.DEFAULT_CONFIG, discovery.DEFAULT_CATALOG)
    report, state = discovery.reconcile(config, previous, rows, errors, complete, now=now)
    matching = [row for row in report["review_queue"] if row["key"] == f"mcp:{name}"]
    assert len(matching) == 1
    assert matching[0]["status"] == "hold_broken_provenance"
    assert matching[0]["suggested_lane"] is None
    assert matching[0]["evidence"][0]["claims"]["repository_reachability"] == "unreachable"
    repeated_rows, errors, complete = discovery.collect(fixture=fixture, now=now, previous=state)
    repeat, next_state = discovery.reconcile(
        config, state, repeated_rows, errors, complete, now=now
    )
    assert not any(row["key"] == f"mcp:{name}" for row in repeat["review_queue"])
    assert next_state["candidates"][f"mcp:{name}"]["status"] == "hold_broken_provenance"


def test_missing_or_malformed_lure_evidence_fails_closed() -> None:
    host = _host(LURE_HOSTS[0])
    api = _api(LURE_HOSTS[0])
    api.pop(f"https://api.github.com/repos/{LURE_HOSTS[0]}/contents/{WORKFLOW}")

    def fetch(url: str) -> dict[str, Any]:
        if url not in api:
            raise inspection.InspectionError("unavailable")
        return cast(dict[str, Any], api[url])

    with pytest.raises(inspection.InspectionError):
        inspection.inspect_host(host, fetch=fetch)
