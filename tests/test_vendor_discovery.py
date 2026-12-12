# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — public vendor and provider discovery contracts
"""Exercise the public discovery CLI and state transitions across feed boundaries."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from urllib.request import Request

import pytest
import tools.vendor_discovery as discovery
from tools import vendor_host_inspection as host_inspection


def _model(name: str) -> dict[str, object]:
    """Build one public model-provider record without an actual API call."""
    return {
        "id": name,
        "name": name.title(),
        "doc": f"https://{name}.example/docs",
        "api": f"https://{name}.example/v1",
        "npm": "@ai-sdk/openai-compatible",
        "env": ["API_KEY"],
        "models": {"one": {}},
    }


def _mcp(name: str, *, status: str = "active") -> dict[str, object]:
    """Build an official registry response entry with a declared transport."""
    return {
        "server": {
            "name": name,
            "title": name,
            "version": "1.0.0",
            "remotes": [{"type": "streamable-http", "url": "https://example.com/mcp"}],
        },
        "_meta": {
            "io.modelcontextprotocol.registry/official": {
                "status": status,
                "updatedAt": "2026-09-19T12:00:00Z",
            }
        },
    }


def _fixture(
    *,
    model_names: tuple[str, ...] = ("acme",),
    mcp_names: tuple[str, ...] = ("acme/tool",),
    host_names: tuple[str, ...] = ("acme/agent",),
    host_total: int | None = None,
) -> dict[str, Any]:
    """Supply all three source document shapes to the same CLI intake path."""
    return {
        "models_dev": {name: _model(name) for name in model_names},
        "mcp_registry": [
            {"servers": [_mcp(name) for name in mcp_names], "metadata": {"count": len(mcp_names)}}
        ],
        "github_hosts": {
            "total_count": len(host_names) if host_total is None else host_total,
            "incomplete_results": False,
            "items": [
                {
                    "full_name": name,
                    "name": name.split("/")[1],
                    "owner": {"login": name.split("/")[0]},
                    "html_url": f"https://github.com/{name}",
                    "updated_at": "2026-09-19T12:00:00Z",
                    "default_branch": "main",
                    "license": {"spdx_id": "MIT"},
                }
                for name in host_names
            ],
        },
        "github_api": {
            f"https://api.github.com/repos/{name}/git/trees/main?recursive=1": {
                "tree": [{"path": "src/agent.py", "type": "blob"}],
                "truncated": False,
            }
            for name in host_names
        }
        | {
            f"https://api.github.com/users/{name.split('/')[0]}": {
                "created_at": "2020-01-01T00:00:00Z",
                "public_repos": 4,
            }
            for name in host_names
        }
        | {
            f"https://api.github.com/repos/{name}/releases/latest": {"draft": False, "assets": []}
            for name in host_names
        },
    }


def _scan(
    fixture: dict[str, Any], now: datetime
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, bool]]:
    """Run production collection using only injected feed bytes."""
    rows, errors, complete = discovery.collect(fixture=fixture, now=now)
    assert errors == {}
    return rows, complete


def test_real_cli_fixture_persists_first_and_last_seen(tmp_path: Path) -> None:
    """One operator command writes an inspectable report and separate next catalog."""
    config_path = tmp_path / "review.json"
    config = json.loads(discovery.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["review_owner"] = "fixture/reviewer"
    config["reviewed_at"] = datetime.now(UTC).date().isoformat()
    config_path.write_text(json.dumps(config), encoding="utf-8")
    fixture_path = tmp_path / "fixture.json"
    fixture_path.write_text(json.dumps(_fixture()), encoding="utf-8")
    catalog_path = tmp_path / "initial.json"
    catalog_path.write_text(
        '{"schema":1,"checked_at":null,"sources":{},"candidates":{}}', encoding="utf-8"
    )
    report = tmp_path / "report.json"
    next_catalog = tmp_path / "next.json"
    result = subprocess.run(
        [
            sys.executable,
            "tools/vendor_discovery.py",
            "--config",
            str(config_path),
            "--catalog",
            str(catalog_path),
            "--fixture",
            str(fixture_path),
            "--report",
            str(report),
            "--next-catalog",
            str(next_catalog),
            "--strict",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    recorded = json.loads(report.read_text(encoding="utf-8"))
    assert recorded["counts"] == {"observed": 3, "review_queue": 3, "persisted": 3}
    assert recorded["review_queue"][0]["evidence"][0]["claims"]["interface"] is None
    assert {item["suggested_lane"] for item in recorded["review_queue"]} == {
        "provider-adapter",
        "mcp-inspection+host-integration",
        "host-integration",
    }
    state = json.loads(next_catalog.read_text(encoding="utf-8"))
    assert state["candidates"]["provider:acme"]["first_seen"] == state["checked_at"]
    assert (
        "provider:acme"
        in state["candidates"]["provider:acme"]["sources"][discovery.MODEL_URL]["items"]
    )


def test_json_nested_past_the_decoder_is_recorded_and_never_ends_the_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A feed or tree nested past the decoder's recursion is refused and recorded, not raised."""
    nested = b'{"a":' + b"[" * 100_000 + b"]" * 100_000 + b"}"
    monkeypatch.setattr(
        discovery, "urlopen", lambda request, timeout: _Response(discovery.MODEL_URL, nested)
    )
    with pytest.raises(discovery.DiscoveryError, match="nested too deep"):
        discovery.fetch_json(discovery.MODEL_URL)

    class _NestedGitHub:
        def open(self, request: Request, timeout: float | None = None) -> _Response:
            return _Response(request.full_url, nested)

    monkeypatch.setattr(host_inspection, "build_opener", lambda _handler: _NestedGitHub())
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    fixture = _fixture()

    def fetch(url: str) -> dict[str, Any]:
        if url == discovery.MODEL_URL:
            return discovery.fetch_json(url)
        if url.startswith(discovery.HOST_URL):
            return cast(dict[str, Any], fixture["github_hosts"])
        return cast(dict[str, Any], fixture["mcp_registry"][0])

    rows, errors, complete = discovery.collect(
        fetch=fetch,
        github_fetch=host_inspection.fetch_github_json,
        now=datetime(2026, 9, 19, tzinfo=UTC),
    )
    assert errors["models_dev"] == "DiscoveryError"
    assert complete["models_dev"] is False
    assert errors["github_host_inspection"] == "InspectionError"
    assert rows["github_hosts"][0]["evidence"]["inspection"] == "unavailable"


def _strict_run(tmp_path: Path, fixture: dict[str, Any], name: str) -> tuple[int, dict[str, Any]]:
    """Run the real CLI under --strict on one fixture and return its exit status and report."""
    config_path = tmp_path / f"{name}-review.json"
    config = json.loads(discovery.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["reviewed_at"] = datetime.now(UTC).date().isoformat()
    config_path.write_text(json.dumps(config), encoding="utf-8")
    fixture_path = tmp_path / f"{name}-fixture.json"
    fixture_path.write_text(json.dumps(fixture), encoding="utf-8")
    catalog_path = tmp_path / f"{name}-catalog.json"
    catalog_path.write_text(
        '{"schema":1,"checked_at":null,"sources":{},"candidates":{}}', encoding="utf-8"
    )
    report = tmp_path / f"{name}-report.json"
    result = subprocess.run(
        [
            sys.executable,
            "tools/vendor_discovery.py",
            "--config",
            str(config_path),
            "--catalog",
            str(catalog_path),
            "--fixture",
            str(fixture_path),
            "--report",
            str(report),
            "--next-catalog",
            str(tmp_path / f"{name}-next.json"),
            "--strict",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, json.loads(report.read_text(encoding="utf-8"))


def test_a_host_tree_too_large_to_read_is_listed_unverified_and_strict_still_passes(
    tmp_path: Path,
) -> None:
    """A truncated or oversized tree is a recorded outcome; a failed read still refuses."""
    tree = "https://api.github.com/repos/acme/agent/git/trees/main?recursive=1"
    truncated = _fixture()
    truncated["github_api"][tree] = {"truncated": True, "tree": []}
    status, report = _strict_run(tmp_path, truncated, "truncated")
    assert status == 0
    inspection = report["inspection"]
    assert inspection["errors"] == {}
    assert inspection["complete"]["github_host_inspection"] is True
    assert (inspection["host_too_large"], inspection["host_checked"]) == (1, 0)
    assert inspection["host_unchecked"] == 1
    (host,) = [row for row in report["review_queue"] if row["kind"] == "host"]
    claims = host["evidence"][0]["claims"]
    assert claims["inspection"] == "too_large"
    assert (claims["too_large_cause"], claims["tree_entries"]) == ("truncated", None)
    assert claims["lure_candidate"] is False
    assert host["suggested_lane"] is None

    failed = _fixture()
    failed["github_api"][tree] = "not-an-object"
    status, report = _strict_run(tmp_path, failed, "failed")
    assert status == 1
    assert report["inspection"]["errors"] == {"github_host_inspection": "InspectionError"}
    assert report["inspection"]["host_too_large"] == 0

    now = datetime(2026, 9, 19, tzinfo=UTC)
    for malformed in ({"truncated": 1, "tree": []}, {"truncated": False, "tree": {}}):
        broken = _fixture()
        broken["github_api"][tree] = malformed
        rows, errors, _complete = discovery.collect(fixture=broken, now=now)
        assert rows["github_hosts"][0]["evidence"]["inspection"] == "unavailable"
        assert errors == {"github_host_inspection": "InspectionError"}


@pytest.mark.parametrize(
    ("too_large", "status"),
    [(discovery.MAX_TOO_LARGE_HOSTS, 0), (discovery.MAX_TOO_LARGE_HOSTS + 1, 1)],
    ids=["at-the-ceiling", "one-over"],
)
def test_the_strict_check_refuses_when_too_many_trees_are_too_large(
    tmp_path: Path, too_large: int, status: int
) -> None:
    """More too-large trees than the ceiling could mean nothing was classified at all."""
    names = tuple(f"acme/agent{index}" for index in range(too_large))
    fixture = _fixture(host_names=names)
    for name in names:
        fixture["github_api"][f"https://api.github.com/repos/{name}/git/trees/main?recursive=1"] = {
            "truncated": True,
            "tree": [],
        }
    result, report = _strict_run(tmp_path, fixture, f"ceiling-{too_large}")
    assert result == status
    assert report["inspection"]["host_too_large"] == too_large
    expected = {} if status == 0 else {"github_host_too_large": "TooManyTreesTooLarge"}
    assert report["inspection"]["errors"] == expected


def test_an_oversized_tree_answer_is_too_large_on_the_live_path() -> None:
    """The live reader's byte-limit refusal for a tree becomes the same recorded outcome."""
    now = datetime(2026, 9, 19, tzinfo=UTC)
    fixture = _fixture()
    tree = "https://api.github.com/repos/acme/agent/git/trees/main?recursive=1"

    def fetch(url: str) -> dict[str, Any]:
        if url == discovery.MODEL_URL:
            return cast(dict[str, Any], fixture["models_dev"])
        if url.startswith(discovery.HOST_URL):
            return cast(dict[str, Any], fixture["github_hosts"])
        return cast(dict[str, Any], fixture["mcp_registry"][0])

    def github_fetch(url: str) -> dict[str, Any]:
        if url == tree:
            raise host_inspection.ResponseTooLarge("GitHub metadata exceeded byte limit")
        return cast(dict[str, Any], fixture["github_api"][url])

    rows, errors, complete = discovery.collect(fetch=fetch, github_fetch=github_fetch, now=now)
    assert errors == {}
    assert complete["github_host_inspection"] is True
    assert rows["github_hosts"][0]["evidence"]["inspection"] == "too_large"


def test_alias_duplicate_rename_publisher_conflict_and_reappearance() -> None:
    """An alias never hides a changed publisher and a withdrawn item can return."""
    config, catalog = discovery.load_inputs(discovery.DEFAULT_CONFIG, discovery.DEFAULT_CATALOG)
    now = datetime(2026, 9, 19, tzinfo=UTC)
    rows, complete = _scan(_fixture(mcp_names=("acme/old",)), now)
    first, catalog = discovery.reconcile(config, catalog, rows, {}, complete, now=now)
    assert first["counts"]["observed"] == 3
    config["aliases"] = {"mcp:acme/new": "mcp:acme/old"}
    later = datetime(2026, 9, 20, tzinfo=UTC)
    rows, complete = _scan(_fixture(mcp_names=("acme/new",)), later)
    report, renamed = discovery.reconcile(config, catalog, rows, {}, complete, now=later)
    assert report["counts"]["observed"] == 3
    assert (
        renamed["candidates"]["mcp:acme/old"]["first_seen"]
        == catalog["candidates"]["mcp:acme/old"]["first_seen"]
    )
    assert (
        "mcp:acme/new"
        in renamed["candidates"]["mcp:acme/old"]["sources"][discovery.MCP_URL]["items"]
    )
    rows, complete = _scan(_fixture(mcp_names=("acme/old", "acme/new")), later)
    _, duplicate = discovery.reconcile(config, catalog, rows, {}, complete, now=later)
    assert set(duplicate["candidates"]["mcp:acme/old"]["sources"][discovery.MCP_URL]["items"]) == {
        "mcp:acme/old",
        "mcp:acme/new",
    }
    config["aliases"]["mcp:other/new"] = "mcp:acme/old"
    rows, complete = _scan(_fixture(mcp_names=("other/new",)), later)
    conflict, _ = discovery.reconcile(config, catalog, rows, {}, complete, now=later)
    row = next(item for item in conflict["review_queue"] if item["key"] == "mcp:acme/old")
    assert row["status"] == "publisher_conflict"
    assert row["suggested_lane"] is None

    rows, complete = _scan(_fixture(model_names=()), later)
    withdrawn, state = discovery.reconcile(config, catalog, rows, {}, complete, now=later)
    assert state["candidates"]["provider:acme"]["status"] == "withdrawn"
    assert any(item["key"] == "provider:acme" for item in withdrawn["review_queue"])
    rows, complete = _scan(_fixture(), later)
    returned, state = discovery.reconcile(config, state, rows, {}, complete, now=later)
    assert state["candidates"]["provider:acme"]["status"] == "reappeared"
    row = next(item for item in returned["review_queue"] if item["key"] == "provider:acme")
    assert row["status"] == "reappeared"
    assert row["suggested_lane"] == "provider-adapter"


def test_partial_source_never_proves_removal_and_deleted_status_does() -> None:
    """A bounded search page is incomplete; the registry's explicit status is evidence."""
    config, catalog = discovery.load_inputs(discovery.DEFAULT_CONFIG, discovery.DEFAULT_CATALOG)
    now = datetime(2026, 9, 19, tzinfo=UTC)
    rows, complete = _scan(_fixture(host_total=1000), now)
    _, catalog = discovery.reconcile(config, catalog, rows, {}, complete, now=now)
    rows, complete = _scan(_fixture(host_names=(), host_total=1000), now)
    report, state = discovery.reconcile(config, catalog, rows, {}, complete, now=now)
    assert report["sources"]["github_hosts"]["status"] == "partial"
    assert state["candidates"]["host:acme/agent"]["status"] != "withdrawn"

    fixture = _fixture()
    fixture["mcp_registry"] = [
        {"servers": [_mcp("acme/tool", status="deleted")], "metadata": {"count": 1}}
    ]
    rows, complete = _scan(fixture, now)
    report, state = discovery.reconcile(config, catalog, rows, {}, complete, now=now)
    assert state["candidates"]["mcp:acme/tool"]["status"] == "withdrawn"
    row = next(item for item in report["review_queue"] if item["key"] == "mcp:acme/tool")
    assert row["status"] == "withdrawn"
    assert row["suggested_lane"] is None
    assert row["action"] == "confirm removal with publisher"
    again, _ = discovery.reconcile(config, state, rows, {}, complete, now=now)
    assert not any(item["key"] == "mcp:acme/tool" for item in again["review_queue"])


def test_bad_source_staleness_and_catalog_validation(tmp_path: Path) -> None:
    """Malformed feed and an expired source become visible failures, not empty lists."""
    config, catalog = discovery.load_inputs(discovery.DEFAULT_CONFIG, discovery.DEFAULT_CATALOG)
    now = datetime(2026, 9, 19, tzinfo=UTC)
    fixture = _fixture()
    fixture["models_dev"] = {"bad": {"id": "wrong", "models": {}}}
    rows, errors, complete = discovery.collect(fixture=fixture, now=now)
    assert errors["models_dev"] == "DiscoveryError"
    catalog["sources"]["models_dev"] = {"last_successful_at": "2026-09-01T00:00:00+00:00"}
    report, _ = discovery.reconcile(config, catalog, rows, errors, complete, now=now)
    assert report["sources"]["models_dev"]["status"] == "stale"
    assert report["review_overdue"] is False
    config_path = tmp_path / "config.json"
    catalog_path = tmp_path / "catalog.json"
    config["aliases"] = {"bad": "provider:acme"}
    config_path.write_text(json.dumps(config), encoding="utf-8")
    catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
    with pytest.raises(discovery.DiscoveryError):
        discovery.load_inputs(config_path, catalog_path)
    broken_catalog = json.loads(discovery.DEFAULT_CATALOG.read_text(encoding="utf-8"))
    broken_catalog["candidates"] = {
        "host:acme/agent": {
            "publisher": "acme",
            "first_seen": "2026-01-01T00:00:00+00:00",
            "sources": {discovery.HOST_URL: {"items": {}}},
        }
    }
    catalog_path.write_text(json.dumps(broken_catalog), encoding="utf-8")
    config_path.write_text(discovery.DEFAULT_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(discovery.DiscoveryError, match="sightings are invalid"):
        discovery.load_inputs(config_path, catalog_path)
    broken_catalog["candidates"]["host:acme/agent"]["sources"][discovery.HOST_URL] = {
        "items": {"NOT KEY": {"evidence_sha256": "ab" * 32}}
    }
    catalog_path.write_text(json.dumps(broken_catalog), encoding="utf-8")
    with pytest.raises(discovery.DiscoveryError, match="source key is invalid"):
        discovery.load_inputs(config_path, catalog_path)

    tree = "https://api.github.com/repos/acme/agent/git/trees/main?recursive=1"
    absent = _fixture()
    absent["github_api"][tree] = {"_http_status": 404}
    rows, errors, _complete = discovery.collect(fixture=absent, now=now)
    assert errors["github_host_inspection"] == "InspectionError"
    assert rows["github_hosts"][0]["evidence"]["inspection"] == "unavailable"
    malformed = _fixture()
    malformed["github_api"][tree] = "not-an-object"
    rows, errors, _complete = discovery.collect(fixture=malformed, now=now)
    assert errors["github_host_inspection"] == "InspectionError"
    bad_api = _fixture()
    bad_api["github_api"] = []
    with pytest.raises(discovery.DiscoveryError, match="GitHub API fixture is invalid"):
        discovery.collect(fixture=bad_api, now=now)
    invalid_best = _fixture()
    invalid_best["github_hosts_best_match"] = []
    _rows, errors, complete = discovery.collect(fixture=invalid_best, now=now)
    assert errors["github_hosts"] == "DiscoveryError"
    assert complete["github_hosts"] is False
    assert complete["github_host_inspection"] is False
    quiet = _fixture()
    quiet["github_api"][tree] = {
        "truncated": False,
        "tree": [{"path": "README.md", "type": "blob"}],
    }
    rows, errors, _complete = discovery.collect(fixture=quiet, now=now)
    assert errors == {}
    assert rows["github_hosts"][0]["evidence"]["inspection"] == "source_absent"

    def feeds(url: str) -> dict[str, Any]:
        if url == discovery.MODEL_URL:
            return cast(dict[str, Any], _fixture()["models_dev"])
        if url.startswith(discovery.HOST_URL):
            return cast(dict[str, Any], _fixture()["github_hosts"])
        if url.startswith(discovery.MCP_URL):
            return cast(dict[str, Any], _fixture()["mcp_registry"][0])
        raise AssertionError(url)

    def redirected(_url: str) -> dict[str, Any]:
        raise discovery.RepositoryRedirected("moved")

    rows, errors, _complete = discovery.collect(fetch=feeds, github_fetch=redirected, now=now)
    assert errors == {}
    assert rows["github_hosts"][0]["evidence"]["inspection"] == "redirected"
    assert rows["github_hosts"][0]["evidence"]["repository_reachability"] == "unreachable"

    def unavailable(_url: str) -> dict[str, Any]:
        raise discovery.InspectionError("down")

    def feeds_without_hosts(url: str) -> dict[str, Any]:
        if url == discovery.MODEL_URL:
            return cast(dict[str, Any], _fixture(host_names=())["models_dev"])
        if url.startswith(discovery.HOST_URL):
            return cast(dict[str, Any], _fixture(host_names=())["github_hosts"])
        if url.startswith(discovery.MCP_URL):
            listed = cast(dict[str, Any], _mcp("acme/tool"))
            server = cast(dict[str, Any], listed["server"])
            server["repository"] = {"url": "https://github.com/acme/tool"}
            return {"servers": [listed], "metadata": {"count": 1}}
        raise AssertionError(url)

    rows, errors, complete = discovery.collect(
        fetch=feeds_without_hosts, github_fetch=unavailable, now=now
    )
    assert errors["mcp_repository_check"] == "InspectionError"
    assert rows["mcp_registry"][0]["evidence"]["repository_reachability"] == "unavailable"
    assert complete["mcp_repository_check"] is False


class _Response:
    """Exercise the actual HTTP boundary without contacting the public internet."""

    def __init__(self, url: str, body: bytes):
        self.url = url
        self.body = body

    def __enter__(self) -> _Response:
        """Enter the response context."""
        return self

    def __exit__(self, *_args: object) -> None:
        """Leave the response context."""

    def geturl(self) -> str:
        """Return the final URL."""
        return self.url

    def read(self, size: int) -> bytes:
        """Return a bounded HTTP body."""
        return self.body[:size]


def test_fetch_rejects_unapproved_query_redirect_and_oversize(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Feed input cannot turn a candidate URL into an arbitrary network request."""
    with pytest.raises(discovery.DiscoveryError):
        discovery.fetch_json("http://127.0.0.1/secret")
    with pytest.raises(discovery.DiscoveryError):
        discovery.fetch_json(discovery.MCP_URL + "?url=http://127.0.0.1")
    with pytest.raises(discovery.DiscoveryError):
        discovery.fetch_json(discovery.HOST_URL + "?q=unrestricted")
    with pytest.raises(discovery.DiscoveryError):
        discovery.fetch_json(discovery.MODEL_URL + "?foo=bar")
    seen: list[tuple[Request, int]] = []

    def open_ok(request: Request, timeout: int) -> _Response:
        seen.append((request, timeout))
        return _Response(discovery.MODEL_URL, b"{}")

    monkeypatch.setattr(discovery, "urlopen", open_ok)
    assert discovery.fetch_json(discovery.MODEL_URL) == {}
    assert seen[0][1] == 15
    monkeypatch.setattr(
        discovery, "urlopen", lambda request, timeout: _Response("https://evil.example", b"{}")
    )
    with pytest.raises(discovery.DiscoveryError):
        discovery.fetch_json(discovery.MODEL_URL)

    monkeypatch.setattr(
        discovery,
        "urlopen",
        lambda request, timeout: _Response(
            discovery.MODEL_URL, b"x" * (discovery.MAX_BYTES[discovery.MODEL_URL] + 1)
        ),
    )
    with pytest.raises(discovery.DiscoveryError):
        discovery.fetch_json(discovery.MODEL_URL)


def test_cli_refuses_overwrite_and_fails_strict_on_unavailable_feed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The production entrypoint writes two outputs and protects its inputs."""
    config_path = tmp_path / "review.json"
    config = json.loads(discovery.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["review_owner"] = "fixture/reviewer"
    config["reviewed_at"] = datetime.now(UTC).date().isoformat()
    config_path.write_text(json.dumps(config), encoding="utf-8")
    fixture_path = tmp_path / "feed.json"
    fixture_path.write_text(json.dumps(_fixture()), encoding="utf-8")
    catalog_path = tmp_path / "initial.json"
    catalog_path.write_text(
        '{"schema":1,"checked_at":null,"sources":{},"candidates":{}}', encoding="utf-8"
    )
    report_path = tmp_path / "report.json"
    state_path = tmp_path / "state.json"
    args = [
        "discovery",
        "--config",
        str(config_path),
        "--catalog",
        str(catalog_path),
        "--fixture",
        str(fixture_path),
        "--report",
        str(report_path),
        "--next-catalog",
        str(state_path),
        "--strict",
    ]
    monkeypatch.setattr(sys, "argv", args)
    assert discovery.main() == 0
    assert json.loads(state_path.read_text(encoding="utf-8"))["candidates"]
    config["reviewed_at"] = (
        datetime.now(UTC).date() - timedelta(days=config["review_interval_days"] + 1)
    ).isoformat()
    config_path.write_text(json.dumps(config), encoding="utf-8")
    assert discovery.main() == 1
    assert json.loads(report_path.read_text(encoding="utf-8"))["review_overdue"] is True
    config["reviewed_at"] = datetime.now(UTC).date().isoformat()
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(
        sys, "argv", args[:-3] + ["--report", str(report_path), "--next-catalog", str(report_path)]
    )
    assert discovery.main() == 2

    bad = _fixture()
    bad["models_dev"] = []
    fixture_path.write_text(json.dumps(bad), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", args)
    assert discovery.main() == 1
    assert (
        json.loads(report_path.read_text(encoding="utf-8"))["sources"]["models_dev"]["status"]
        == "stale"
    )
    bad_path = tmp_path / "not-object.json"
    bad_path.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "discovery",
            "--fixture",
            str(bad_path),
            "--report",
            str(report_path),
            "--next-catalog",
            str(state_path),
        ],
    )
    assert discovery.main() == 2


def test_unbounded_registry_name_is_quarantined_and_counted() -> None:
    """Over-long or odd-character registry names are counted, not admitted; the page reads."""
    config, catalog = discovery.load_inputs(discovery.DEFAULT_CONFIG, discovery.DEFAULT_CATALOG)
    now = datetime(2026, 9, 19, tzinfo=UTC)
    stuffed = "spam/" + "best-free-ai-agent-tool-" * 8
    odd_characters = "spam/free tool!"
    fixture = _fixture(mcp_names=("acme/tool", stuffed, odd_characters))
    rows, errors, complete = discovery.collect(fixture=fixture, now=now)
    assert errors == {}
    assert [item["key"] for item in rows["mcp_registry"]] == ["mcp:acme/tool"]
    assert complete["mcp_registry"] is True
    report, state = discovery.reconcile(config, catalog, rows, errors, complete, now=now)
    assert report["inspection"]["mcp_quarantined_identifiers"] == 2
    assert report["sources"]["mcp_registry"]["status"] == "current"
    assert not any(key.startswith("mcp:spam/") for key in state["candidates"])
    # A name that is valid but not namespaced is still a malformed feed, refused whole.
    fixture = _fixture(mcp_names=("acme/tool", "no-namespace"))
    rows, errors, _ = discovery.collect(fixture=fixture, now=now)
    assert errors["mcp_registry"] == "DiscoveryError"
    assert "mcp_registry" not in rows


def test_registry_pagination_and_repeated_cursor_are_bounded() -> None:
    """An incremental registry cursor advances only within the page bound."""
    now = datetime(2026, 9, 19, tzinfo=UTC)
    fixture = _fixture()
    fixture["mcp_registry"] = [
        {"servers": [_mcp("acme/one")], "metadata": {"nextCursor": "page2"}},
        {"servers": [_mcp("acme/two")], "metadata": {"nextCursor": "page3"}},
        {"servers": [_mcp("acme/three")], "metadata": {"nextCursor": "page4"}},
    ]
    rows, errors, complete = discovery.collect(fixture=fixture, now=now)
    assert errors == {}
    assert len(rows["mcp_registry"]) == 3
    assert complete["mcp_registry"] is False
    assert discovery._allowed_mcp_query(
        "limit=100&version=latest&include_deleted=true&updated_since=2026-09-12T00%3A00%3A00Z&cursor=page2"
    )
    fixture["mcp_registry"] = [
        {"servers": [], "metadata": {"nextCursor": "same"}},
        {"servers": [], "metadata": {"nextCursor": "same"}},
    ]
    rows, errors, complete = discovery.collect(fixture=fixture, now=now)
    assert errors["mcp_registry"] == "DiscoveryError"
    assert "mcp_registry" not in rows
    assert complete["mcp_registry"] is False


@pytest.mark.parametrize(
    "source,raw",
    [
        ("models", {"bad name": _model("bad name")}),
        ("models", {"bad": []}),
        ("mcp", {"servers": "bad", "metadata": {}}),
        ("mcp", {"servers": [], "metadata": {"nextCursor": 1}}),
        ("mcp", {"servers": ["bad"], "metadata": {}}),
        ("mcp", {"servers": [{"server": {}}], "metadata": {}}),
        ("mcp", {"servers": [{"server": {"name": "bad"}}], "metadata": {}}),
        ("mcp", {"servers": [{"server": {"name": "a/b"}, "_meta": []}], "metadata": {}}),
        (
            "mcp",
            {
                "servers": [
                    {
                        "server": {"name": "a/b"},
                        "_meta": {"io.modelcontextprotocol.registry/official": []},
                    }
                ],
                "metadata": {},
            },
        ),
        (
            "mcp",
            {
                "servers": [{"server": {"name": "a/b", "remotes": "bad"}, "_meta": {}}],
                "metadata": {},
            },
        ),
        ("hosts", {"items": "bad", "total_count": 0}),
        ("hosts", {"items": ["bad"], "total_count": 1}),
        ("hosts", {"items": [{"owner": {}}], "total_count": 1}),
    ],
)
def test_malformed_public_entries_are_rejected(source: str, raw: dict[str, object]) -> None:
    """Bad public metadata fails its feed instead of becoming a trusted empty list."""
    with pytest.raises(discovery.DiscoveryError):
        if source == "models":
            discovery.parse_models(raw)
        elif source == "mcp":
            discovery.parse_mcp(raw)
        else:
            discovery.parse_hosts(raw)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("full_name", None, "GitHub repository identity is invalid"),
        ("owner", "acme", "GitHub repository entry is invalid"),
    ],
)
def test_collect_refuses_a_host_identity_that_parse_hosts_rejects(
    field: str, value: object, message: str
) -> None:
    """A bad host name or owner is a discovery refusal, not an attribute crash.

    parse_hosts raises the sentence. collect stores the exception type,
    because DiscoveryError is a ValueError. Dropping either clause lets
    the merge call casefold and leaves collect with AttributeError.
    """
    now = datetime(2026, 9, 19, tzinfo=UTC)
    fixture = _fixture()
    item = fixture["github_hosts"]["items"][0]
    item[field] = value
    with pytest.raises(discovery.DiscoveryError, match=message):
        discovery.parse_hosts(fixture["github_hosts"])
    rows, errors, complete = discovery.collect(fixture=fixture, now=now)
    assert "github_hosts" not in rows
    assert errors["github_hosts"] == "DiscoveryError"
    assert complete["github_hosts"] is False
    assert complete["github_host_inspection"] is False


def test_live_fetch_path_uses_fixed_queries_and_rejects_bad_roots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The non-fixture collector constructs only the declared public URLs."""
    now = datetime(2026, 9, 19, tzinfo=UTC)
    fixture = _fixture()
    requested: list[str] = []

    def fetch(url: str) -> dict[str, Any]:
        requested.append(url)
        if url == discovery.MODEL_URL:
            return cast(dict[str, Any], fixture["models_dev"])
        if url.startswith(discovery.HOST_URL):
            assert discovery._allowed_host_query(url.split("?", 1)[1])
            return cast(dict[str, Any], fixture["github_hosts"])
        assert url.startswith(discovery.MCP_URL)
        assert discovery._allowed_mcp_query(url.split("?", 1)[1])
        return cast(dict[str, Any], fixture["mcp_registry"][0])

    rows, errors, complete = discovery.collect(
        fetch=fetch,
        github_fetch=lambda url: cast(dict[str, Any], fixture["github_api"][url]),
        now=now,
    )
    assert errors == {}
    assert len(requested) == 4
    assert len(rows["models_dev"]) == 1 and complete["mcp_registry"] is True
    monkeypatch.setattr(
        discovery, "urlopen", lambda request, timeout: _Response(discovery.MODEL_URL, b"[]")
    )
    with pytest.raises(discovery.DiscoveryError):
        discovery.fetch_json(discovery.MODEL_URL)


@pytest.mark.parametrize(
    "config_change,catalog_change",
    [
        ({"schema": 2}, {}),
        ({"review_owner": ""}, {}),
        ({"reviewed_at": None}, {}),
        ({"review_interval_days": 0}, {}),
        ({"max_source_age_days": 99}, {}),
        ({}, {"schema": 2}),
        ({}, {"sources": []}),
        ({}, {"candidates": {"bad key": {}}}),
        ({}, {"candidates": {"provider:bad": []}}),
        ({}, {"candidates": {"provider:bad": {"publisher": "bad"}}}),
        (
            {},
            {
                "candidates": {
                    "provider:bad": {
                        "publisher": "bad",
                        "first_seen": "2026-09-19",
                        "sources": {"https://evil": {}},
                    }
                }
            },
        ),
        (
            {},
            {
                "candidates": {
                    "provider:bad": {
                        "publisher": "bad",
                        "first_seen": "2026-09-19",
                        "sources": {
                            discovery.MODEL_URL: {
                                "items": {"provider:bad": {"evidence_sha256": "bad"}},
                            }
                        },
                    }
                }
            },
        ),
    ],
)
def test_malformed_review_state_cannot_be_admitted(
    tmp_path: Path,
    config_change: dict[str, object],
    catalog_change: dict[str, object],
) -> None:
    """Corrupt committed review input fails before any public network access."""
    config, catalog = discovery.load_inputs(discovery.DEFAULT_CONFIG, discovery.DEFAULT_CATALOG)
    config.update(config_change)
    catalog.update(catalog_change)
    config_path = tmp_path / "config.json"
    catalog_path = tmp_path / "catalog.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
    with pytest.raises((ValueError, TypeError)):
        discovery.load_inputs(config_path, catalog_path)


def test_page_and_candidate_bounds_are_fail_closed() -> None:
    """Overlarge logical feeds and malformed page shape cannot extend a scan."""
    now = datetime(2026, 9, 19, tzinfo=UTC)
    fixture = _fixture()
    fixture["mcp_registry"] = "not pages"
    _, errors, _ = discovery.collect(fixture=fixture, now=now)
    assert errors["mcp_registry"] == "DiscoveryError"
    fixture["mcp_registry"] = ["not a page"]
    _, errors, _ = discovery.collect(fixture=fixture, now=now)
    assert errors["mcp_registry"] == "DiscoveryError"
    with pytest.raises(discovery.DiscoveryError):
        discovery.parse_models({f"vendor-{i}": _model(f"vendor-{i}") for i in range(1001)})
    bounded = _fixture(model_names=tuple(f"p{index}" for index in range(1000)), mcp_names=())
    rows, errors, complete = discovery.collect(fixture=bounded, now=now)
    assert errors == {}
    config, catalog = discovery.load_inputs(discovery.DEFAULT_CONFIG, discovery.DEFAULT_CATALOG)
    with pytest.raises(discovery.DiscoveryError, match="candidate count exceeded"):
        discovery.reconcile(config, catalog, rows, errors, complete, now=now)


def test_query_contract_rejects_broadened_registry_reads() -> None:
    """A cursor cannot add arbitrary parameters or widen a source query."""
    base = "limit=100&version=latest&include_deleted=true&updated_since=2026-09-12T00%3A00%3A00Z"
    assert not discovery._allowed_mcp_query(base + "&other=1")
    assert not discovery._allowed_mcp_query(base.replace("limit=100", "limit=1000"))
    assert not discovery._allowed_mcp_query(
        base.replace("include_deleted=true", "include_deleted=false")
    )
    assert not discovery._allowed_mcp_query(base.replace("2026-09-12", "yesterday"))
    assert not discovery._allowed_mcp_query(base + "&cursor=" + "a" * 301)


def test_public_catalog_excludes_unreviewed_host_names() -> None:
    """Raw search hits cannot become a versioned public host list, in any status."""
    _, catalog = discovery.load_inputs(discovery.DEFAULT_CONFIG, discovery.DEFAULT_CATALOG)
    assert not [
        key
        for key, row in catalog["candidates"].items()
        if row["kind"] == "host" or key.startswith("host:")
    ]


def test_public_prose_names_no_host_candidate() -> None:
    """The discovery guide and the changelog describe host candidates only by count.

    A host candidate's key is ``host:<owner>/<repository>``; none may appear in
    the public prose that reports a review.
    """
    root = Path(discovery.__file__).resolve().parents[1]
    host_key = re.compile(r"\bhost:[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9_.-]+")
    for name in ("docs/vendor-discovery.md", "CHANGELOG.md"):
        assert not host_key.findall((root / name).read_text(encoding="utf-8")), name
