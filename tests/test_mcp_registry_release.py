# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — MCP public-distribution release verifier tests

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from tools.mcp_registry_release import (
    OWNERSHIP_MARKER,
    REGISTRY_NAME,
    EvidenceNotFound,
    ReleaseContractError,
    VerificationUnavailable,
    fetch_json,
    load_contract,
    verify_distribution,
)
from tools.verify_mcp_registry_release import main

from hang_guard import HANG_GUARD_SECONDS

_VERSION = "0.99.7"
# The registry's exact-version endpoint, with the server name's slash encoded.
_RECORD = "/v0.1/servers/io.github.anulum%2Fsynapse-channel/versions/"


class _FixtureServer(ThreadingHTTPServer):
    """Threaded HTTP fixture carrying exact path-to-response mappings."""

    routes: Mapping[str, tuple[int, bytes]]

    def __init__(self, routes: Mapping[str, tuple[int, bytes]]) -> None:
        super().__init__(("127.0.0.1", 0), _JsonHandler)
        self.routes = routes


class _JsonHandler(BaseHTTPRequestHandler):
    """Serve recorded PyPI and MCP Registry response shapes over real HTTP."""

    def do_GET(self) -> None:
        server = self.server
        assert isinstance(server, _FixtureServer)
        status, payload = server.routes.get(self.path, (404, b'{"error":"not found"}'))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, _format: str, *_args: object) -> None:
        """Keep fixture traffic out of focused-test output."""


@contextmanager
def _serve(routes: Mapping[str, tuple[int, bytes]]) -> Iterator[str]:
    server = _FixtureServer(routes)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        address = server.server_address
        assert isinstance(address, tuple)
        host, port = address[0], address[1]
        assert isinstance(host, str)
        assert isinstance(port, int)
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=HANG_GUARD_SECONDS)


def _json_payload(value: object) -> bytes:
    return json.dumps(value).encode("utf-8")


def _write_contract(root: Path, *, version: str = _VERSION) -> None:
    (root / "server.json").write_text(
        json.dumps(
            {
                "$schema": "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
                "name": REGISTRY_NAME,
                "version": version,
                "packages": [
                    {
                        "registryType": "pypi",
                        "identifier": "synapse-channel",
                        "version": version,
                        "transport": {"type": "stdio"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "synapse-channel"\nversion = "{version}"\n',
        encoding="utf-8",
    )
    (root / "README.md").write_text(f"<!-- {OWNERSHIP_MARKER} -->\n", encoding="utf-8")


def _pypi(
    *,
    version: str = _VERSION,
    marker: bool = True,
    files: tuple[str, ...] = ("bdist_wheel", "sdist"),
) -> object:
    description = f"<!-- {OWNERSHIP_MARKER} -->" if marker else "marker missing"
    return {
        "info": {"version": version, "description": description},
        "urls": [{"packagetype": kind} for kind in files],
    }


def _registry(
    *,
    name: str = REGISTRY_NAME,
    version: str = _VERSION,
    status: str = "active",
    latest: bool = True,
    package: str = "synapse-channel",
    published: str | None = "2026-07-14T10:00:00Z",
) -> object:
    """Return one record in the shape of the registry's exact-version endpoint."""
    official: dict[str, object] = {"status": status, "isLatest": latest}
    if published is not None:
        official["publishedAt"] = published
    return {
        "server": {
            "name": name,
            "version": version,
            "packages": [
                {
                    "registryType": "pypi",
                    "identifier": package,
                    "version": version,
                    "transport": {"type": "stdio"},
                }
            ],
        },
        "_meta": {"io.modelcontextprotocol.registry/official": official},
    }


def _routes(
    *,
    pypi: object | None = None,
    registry: object | None = None,
    registry_path_version: str = _VERSION,
) -> dict[str, tuple[int, bytes]]:
    routes = {
        f"/pypi/synapse-channel/{_VERSION}/json": (
            200,
            _json_payload(_pypi() if pypi is None else pypi),
        )
    }
    if registry is not None:
        routes[f"{_RECORD}{registry_path_version}"] = (200, _json_payload(registry))
    return routes


def test_load_contract_accepts_the_exact_local_distribution_identity(tmp_path: Path) -> None:
    _write_contract(tmp_path)

    contract = load_contract(tmp_path, expect_version=_VERSION)

    assert contract.name == REGISTRY_NAME
    assert contract.package == "synapse-channel"
    assert contract.version == _VERSION


@pytest.mark.parametrize("drift", ("schema", "name", "version", "marker", "package"))
def test_load_contract_rejects_every_local_identity_drift(tmp_path: Path, drift: str) -> None:
    _write_contract(tmp_path)
    if drift == "marker":
        (tmp_path / "README.md").write_text("missing\n", encoding="utf-8")
    elif drift == "version":
        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "synapse-channel"\nversion = "9.9.9"\n',
            encoding="utf-8",
        )
    else:
        server = json.loads((tmp_path / "server.json").read_text(encoding="utf-8"))
        if drift == "schema":
            server["$schema"] = "https://invalid.example/schema.json"
        elif drift == "name":
            server["name"] = "invalid/name"
        else:
            server["packages"][0]["identifier"] = "other"
        (tmp_path / "server.json").write_text(json.dumps(server), encoding="utf-8")

    with pytest.raises(ReleaseContractError):
        load_contract(tmp_path, expect_version=_VERSION)


def test_load_contract_reports_unreadable_shapes_and_missing_package(tmp_path: Path) -> None:
    _write_contract(tmp_path)
    (tmp_path / "server.json").write_text("{", encoding="utf-8")
    with pytest.raises(ReleaseContractError, match="cannot read"):
        load_contract(tmp_path)

    (tmp_path / "server.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ReleaseContractError, match="JSON object"):
        load_contract(tmp_path)

    _write_contract(tmp_path)
    (tmp_path / "pyproject.toml").write_text("[project", encoding="utf-8")
    with pytest.raises(ReleaseContractError, match="package metadata"):
        load_contract(tmp_path)

    _write_contract(tmp_path)
    (tmp_path / "pyproject.toml").write_text('project = "invalid"\n', encoding="utf-8")
    with pytest.raises(ReleaseContractError, match="project metadata must be a table"):
        load_contract(tmp_path)

    _write_contract(tmp_path)
    server = json.loads((tmp_path / "server.json").read_text(encoding="utf-8"))
    server["packages"] = []
    (tmp_path / "server.json").write_text(json.dumps(server), encoding="utf-8")
    with pytest.raises(ReleaseContractError, match="exactly one package"):
        load_contract(tmp_path)


def test_package_phase_verifies_exact_public_pypi_artefacts_over_http(tmp_path: Path) -> None:
    _write_contract(tmp_path)
    contract = load_contract(tmp_path)
    with _serve(_routes()) as base:
        result = verify_distribution(
            contract,
            phase="package",
            pypi_api_base=f"{base}/pypi",
            registry_api=f"{base}/v0.1/servers",
        )

    assert result.ok is True
    assert result.pypi_file_types == ("bdist_wheel", "sdist")
    assert result.registry_status is None


def test_registry_phase_verifies_active_latest_exact_version_over_http(tmp_path: Path) -> None:
    _write_contract(tmp_path)
    contract = load_contract(tmp_path)
    with _serve(_routes(registry=_registry())) as base:
        result = verify_distribution(
            contract,
            phase="registry",
            pypi_api_base=f"{base}/pypi",
            registry_api=f"{base}/v0.1/servers",
        )

    assert result.ok is True
    assert result.registry_status == "active"
    assert result.registry_is_latest is True
    assert result.registry_published_at == "2026-07-14T10:00:00Z"
    assert result.registry_url == f"{base}{_RECORD}{_VERSION}"
    assert result.as_json()["ok"] is True


def test_verifier_reports_package_and_registry_contract_mismatches(tmp_path: Path) -> None:
    _write_contract(tmp_path)
    contract = load_contract(tmp_path)
    bad_pypi = _pypi(version="0.99.6", marker=False, files=("bdist_wheel",))
    bad_registry = _registry(status="deprecated", latest=False, package="other", published=None)
    with _serve(_routes(pypi=bad_pypi, registry=bad_registry)) as base:
        result = verify_distribution(
            contract,
            phase="registry",
            pypi_api_base=f"{base}/pypi",
            registry_api=f"{base}/v0.1/servers",
        )

    joined = "\n".join(result.errors)
    assert result.ok is False
    assert "PyPI package version" in joined
    assert "ownership marker" in joined
    assert "sdist" in joined
    assert "registry package identity" in joined
    assert "not active" in joined
    assert "not marked latest" in joined
    assert "publication timestamp" in joined


@pytest.mark.parametrize(
    "meta",
    (
        {},
        {"io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": "true"}},
    ),
)
def test_registry_record_without_typed_official_metadata_is_not_published(
    tmp_path: Path, meta: object
) -> None:
    # Missing or mistyped official metadata is reported, never read as active and latest.
    _write_contract(tmp_path)
    contract = load_contract(tmp_path)
    record = _registry()
    assert isinstance(record, dict)
    record["_meta"] = meta
    with _serve(_routes(registry=record)) as base:
        result = verify_distribution(
            contract,
            phase="registry",
            pypi_api_base=f"{base}/pypi",
            registry_api=f"{base}/v0.1/servers",
        )

    assert result.registry_is_latest is None
    assert result.registry_published_at is None
    assert "official registry record is not marked latest" in result.errors
    assert "official registry record lacks its publication timestamp" in result.errors


def test_pypi_response_without_info_or_files_fails_closed(tmp_path: Path) -> None:
    _write_contract(tmp_path)
    contract = load_contract(tmp_path)
    with _serve(_routes(pypi={})) as base:
        result = verify_distribution(
            contract,
            phase="package",
            pypi_api_base=f"{base}/pypi",
            registry_api=f"{base}/v0.1/servers",
        )

    joined = "\n".join(result.errors)
    assert "no package info" in joined
    assert "ownership marker" in joined
    assert "bdist_wheel, sdist" in joined


def test_registry_phase_refuses_to_infer_publication_from_an_older_record(tmp_path: Path) -> None:
    # Only 0.99.2 exists, so the exact endpoint for 0.99.7 answers 404.
    _write_contract(tmp_path)
    contract = load_contract(tmp_path)
    routes = _routes(registry=_registry(version="0.99.2"), registry_path_version="0.99.2")
    with _serve(routes) as base:
        result = verify_distribution(
            contract,
            phase="registry",
            pypi_api_base=f"{base}/pypi",
            registry_api=f"{base}/v0.1/servers",
        )

    assert result.errors == ("official registry has no exact-version server record",)
    assert result.registry_url == f"{base}{_RECORD}{_VERSION}"
    assert result.registry_status is None


@pytest.mark.parametrize(
    ("name", "version"),
    ((REGISTRY_NAME, "0.99.6"), ("io.github.other/server", _VERSION)),
)
def test_registry_record_for_another_server_or_version_is_drift(
    tmp_path: Path, name: str, version: str
) -> None:
    _write_contract(tmp_path)
    contract = load_contract(tmp_path)
    with _serve(_routes(registry=_registry(name=name, version=version))) as base:
        result = verify_distribution(
            contract,
            phase="registry",
            pypi_api_base=f"{base}/pypi",
            registry_api=f"{base}/v0.1/servers",
        )

    assert "official registry answered with another server name or version" in result.errors


def test_registry_record_without_a_server_object_is_unavailable_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A malformed record proves nothing about publication, so it is not reported as absent.
    _write_contract(tmp_path)
    with _serve(_routes(registry={"_meta": {}})) as base:
        code = main(
            ["--phase", "registry"],
            root=tmp_path,
            pypi_api_base=f"{base}/pypi",
            registry_api=f"{base}/v0.1/servers",
        )

    assert code == 2
    assert "has no server object" in capsys.readouterr().err


def test_registry_failure_other_than_absence_is_unavailable_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_contract(tmp_path)
    routes = _routes()
    routes[f"{_RECORD}{_VERSION}"] = (503, b'{"error":"down"}')
    with _serve(routes) as base:
        code = main(
            ["--phase", "registry"],
            root=tmp_path,
            pypi_api_base=f"{base}/pypi",
            registry_api=f"{base}/v0.1/servers",
        )

    assert code == 2
    assert "HTTP 503" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("status", "payload"),
    ((503, b'{"error":"down"}'), (200, b"not-json"), (200, b"[]")),
)
def test_fetch_json_reports_public_evidence_as_unavailable(status: int, payload: bytes) -> None:
    with _serve({"/evidence": (status, payload)}) as base:
        with pytest.raises(VerificationUnavailable) as raised:
            fetch_json(f"{base}/evidence", 2.0)

    assert not isinstance(raised.value, EvidenceNotFound)


def test_fetch_json_sends_the_query_string_with_the_path() -> None:
    with _serve({"/evidence?page=2&name=a%2Fb": (200, b'{"page": 2}')}) as base:
        assert fetch_json(f"{base}/evidence?page=2&name=a%2Fb", 2.0) == {"page": 2}


def test_fetch_json_names_a_missing_record_as_not_found() -> None:
    with _serve({}) as base:
        with pytest.raises(EvidenceNotFound, match="HTTP 404"):
            fetch_json(f"{base}/missing", 2.0)


def test_a_missing_pypi_release_stays_unavailable_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Only the registry phase reads 404 as "not yet published"; PyPI is a precondition.
    _write_contract(tmp_path)
    with _serve({}) as base:
        code = main(["--phase", "package"], root=tmp_path, pypi_api_base=f"{base}/pypi")

    assert code == 2
    assert "HTTP 404" in capsys.readouterr().err


def test_fetch_json_refuses_non_http_urls_and_connection_failures() -> None:
    with pytest.raises(VerificationUnavailable, match="refusing non-HTTP"):
        fetch_json("file:///etc/passwd", 2.0)
    with pytest.raises(VerificationUnavailable, match="invalid HTTP evidence URL"):
        fetch_json("http://127.0.0.1:not-a-port/evidence", 2.0)
    with pytest.raises(VerificationUnavailable, match="invalid HTTP evidence URL"):
        fetch_json("http://[x/evidence", 2.0)
    with pytest.raises(VerificationUnavailable, match="cannot fetch"):
        fetch_json("http://127.0.0.1:1/evidence", 0.1)


def test_cli_exit_codes_separate_match_drift_and_unavailable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_contract(tmp_path)
    with _serve(_routes(registry=_registry())) as base:
        assert (
            main(
                ["--phase", "registry", "--expect-version", _VERSION, "--json"],
                root=tmp_path,
                pypi_api_base=f"{base}/pypi",
                registry_api=f"{base}/v0.1/servers",
            )
            == 0
        )
        evidence = json.loads(capsys.readouterr().out)
        assert evidence["ok"] is True

    with _serve(_routes()) as base:
        assert (
            main(
                ["--phase", "registry"],
                root=tmp_path,
                pypi_api_base=f"{base}/pypi",
                registry_api=f"{base}/v0.1/servers",
            )
            == 1
        )
        assert "no exact-version" in capsys.readouterr().err

    assert main(["--expect-version", "9.9.9"], root=tmp_path) == 2
    assert "expected '9.9.9'" in capsys.readouterr().err

    with _serve({f"/pypi/synapse-channel/{_VERSION}/json": (503, b"{}")}) as base:
        assert main(["--phase", "package"], root=tmp_path, pypi_api_base=f"{base}/pypi") == 2
        assert "unavailable" in capsys.readouterr().err


def test_cli_rejects_bad_timeout_and_prints_plain_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_contract(tmp_path)
    with pytest.raises(SystemExit):
        main(["--timeout", "0"], root=tmp_path)
    capsys.readouterr()

    with _serve(_routes()) as base:
        assert (
            main(
                ["--phase", "package"],
                root=tmp_path,
                pypi_api_base=f"{base}/pypi",
            )
            == 0
        )
    assert "MCP package verification passed" in capsys.readouterr().out
