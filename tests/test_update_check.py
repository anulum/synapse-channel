# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the PyPI update-check notice
"""Tests for :mod:`synapse_channel.update_check`."""

from __future__ import annotations

import json
import os
import ssl
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from http_server_helpers import LocalHttpResponder
from hub_e2e_helpers import free_port
from mcp_http_helpers import tls_files
from synapse_channel import update_check as uc


@contextmanager
def _env_var(name: str, value: str | None) -> Iterator[None]:
    previous = os.environ.get(name)
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = previous


# --- version parsing + ordering ----------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0.31.0", (0, 31, 0)),
        ("1.2.0rc1", (1, 2, 0)),
        ("1.0", (1, 0)),
        ("2.0.0.post1", (2, 0, 0, 0)),
        ("", (0,)),
    ],
)
def test_parse_version(value: str, expected: tuple[int, ...]) -> None:
    assert uc._parse_version(value) == expected


@pytest.mark.parametrize(
    ("latest", "current", "newer"),
    [
        ("0.31.0", "0.30.0", True),
        ("0.30.0", "0.30.0", False),
        ("0.29.0", "0.30.0", False),
        ("1.0.0", "0.99.0", True),
    ],
)
def test_is_newer(latest: str, current: str, newer: bool) -> None:
    assert uc._is_newer(latest, current) is newer


# --- fetching from PyPI ------------------------------------------------------


@pytest.fixture
def pypi_tls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ssl.SSLContext:
    """Provide a locally trusted HTTPS server without changing system trust."""
    cert, key, _ = tls_files(tmp_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    return context


def test_fetch_latest_success(pypi_tls: ssl.SSLContext) -> None:
    body = json.dumps({"info": {"version": "0.31.0"}}).encode()
    with LocalHttpResponder(body=body, tls=pypi_tls) as server:
        assert uc._fetch_latest(url=server.url) == "0.31.0"
    assert server.requests[0].method == "GET"


def test_fetch_latest_network_error() -> None:
    assert uc._fetch_latest(url=f"https://127.0.0.1:{free_port()}") is None


def test_fetch_latest_bad_json(pypi_tls: ssl.SSLContext) -> None:
    with LocalHttpResponder(body=b"not json", tls=pypi_tls) as server:
        assert uc._fetch_latest(url=server.url) is None


def test_fetch_latest_missing_key(pypi_tls: ssl.SSLContext) -> None:
    with LocalHttpResponder(body=b'{"info": {}}', tls=pypi_tls) as server:
        assert uc._fetch_latest(url=server.url) is None


def test_fetch_latest_empty_version(pypi_tls: ssl.SSLContext) -> None:
    with LocalHttpResponder(body=b'{"info": {"version": ""}}', tls=pypi_tls) as server:
        assert uc._fetch_latest(url=server.url) is None


def test_fetch_latest_rejects_large_metadata(pypi_tls: ssl.SSLContext) -> None:
    """Decline a release reply whose reported size exceeds the metadata limit."""
    headers = {"Content-Length": str(8 * 1_048_576 + 1)}
    with LocalHttpResponder(body=b"", response_headers=headers, tls=pypi_tls) as server:
        assert uc._fetch_latest(url=server.url) is None
        assert len(server.requests) == 1


@pytest.mark.parametrize("tls_target", [True, False])
def test_fetch_latest_only_follows_https_redirects(
    pypi_tls: ssl.SSLContext, tls_target: bool
) -> None:
    """Follow a TLS redirect without reading its discarded response body."""
    with LocalHttpResponder(
        body=b'{"info": {"version": "0.31.0"}}', tls=pypi_tls if tls_target else None
    ) as destination:
        headers = {"Location": destination.url, "Content-Length": "16"}
        with LocalHttpResponder(
            body=b"", status=302, response_headers=headers, tls=pypi_tls
        ) as redirect:
            assert uc._fetch_latest(url=redirect.url) == ("0.31.0" if tls_target else None)
            assert len(redirect.requests) == 1
        assert len(destination.requests) == int(tls_target)


# --- cache read/write --------------------------------------------------------


def test_cache_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "cache.json"
    uc._write_cache(path, 123.0, "0.31.0")
    assert uc._read_cache(path) == (123.0, "0.31.0")


def test_read_cache_missing(tmp_path: Path) -> None:
    assert uc._read_cache(tmp_path / "nope.json") is None


def test_read_cache_corrupt(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    path.write_text("{garbage", encoding="utf-8")
    assert uc._read_cache(path) is None


def test_write_cache_unwritable(tmp_path: Path) -> None:
    path = tmp_path / "cache-as-directory"
    path.mkdir()
    uc._write_cache(path, 1.0, "0.31.0")  # IsADirectoryError is swallowed, no raise


def test_cache_path_xdg(tmp_path: Path) -> None:
    assert uc._cache_path({"XDG_CACHE_HOME": str(tmp_path)}) == (
        tmp_path / "synapse-channel" / "update-check.json"
    )


def test_cache_path_default() -> None:
    path = uc._cache_path({})
    assert path.name == "update-check.json"
    assert "synapse-channel" in str(path)


# --- cache freshness logic ---------------------------------------------------


def test_latest_known_fresh_cache_skips_fetch(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    uc._write_cache(path, 1000.0, "0.31.0")

    def fail() -> str | None:
        raise AssertionError("a fresh cache must not refetch")

    assert uc._latest_known(1000.0 + 100, path, fail) == "0.31.0"


def test_latest_known_stale_refetches(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    uc._write_cache(path, 0.0, "0.30.0")
    when = uc.CACHE_TTL_SECONDS + 1
    assert uc._latest_known(when, path, lambda: "0.31.0") == "0.31.0"
    assert uc._read_cache(path) == (when, "0.31.0")  # cache refreshed


def test_latest_known_stale_fetch_fails_falls_back(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    uc._write_cache(path, 0.0, "0.30.0")
    assert uc._latest_known(uc.CACHE_TTL_SECONDS + 1, path, lambda: None) == "0.30.0"


def test_latest_known_no_cache_fetch_fails(tmp_path: Path) -> None:
    assert uc._latest_known(1.0, tmp_path / "nope.json", lambda: None) is None


# --- the public notice -------------------------------------------------------


def test_update_notice_suppressed() -> None:
    assert (
        uc.update_notice(
            "0.30.0",
            env={"SYNAPSE_UPDATE_CHECK": "1", "SYNAPSE_NO_UPDATE_CHECK": "1"},
            fetch=lambda: "0.99.0",
        )
        is None
    )


def test_update_notice_disabled_by_default_skips_fetch(tmp_path: Path) -> None:
    def fail() -> str | None:
        raise AssertionError("default version output must not contact the network")

    assert uc.update_notice("0.30.0", env={}, cache_path=tmp_path / "c.json", fetch=fail) is None


def test_update_notice_newer(tmp_path: Path) -> None:
    notice = uc.update_notice(
        "0.30.0",
        env={"SYNAPSE_UPDATE_CHECK": "1"},
        now=1.0,
        cache_path=tmp_path / "c.json",
        fetch=lambda: "0.31.0",
    )
    assert notice is not None
    assert "0.31.0" in notice
    assert "pipx upgrade synapse-channel" in notice
    assert uc.SUPPRESS_ENV in notice
    assert uc.ENABLE_ENV in notice


def test_update_notice_up_to_date(tmp_path: Path) -> None:
    assert (
        uc.update_notice(
            "0.31.0",
            env={"SYNAPSE_UPDATE_CHECK": "1"},
            now=1.0,
            cache_path=tmp_path / "c.json",
            fetch=lambda: "0.31.0",
        )
        is None
    )


def test_update_notice_offline(tmp_path: Path) -> None:
    assert (
        uc.update_notice(
            "0.30.0",
            env={"SYNAPSE_UPDATE_CHECK": "1"},
            now=1.0,
            cache_path=tmp_path / "c.json",
            fetch=lambda: None,
        )
        is None
    )


def test_update_notice_uses_defaults(tmp_path: Path) -> None:
    # Exercise default env / now / cache_path / fetch resolution without a network call:
    # a fresh default cache is served before the fetch callable is consulted.
    cache_path = uc._cache_path({"XDG_CACHE_HOME": str(tmp_path)})
    uc._write_cache(cache_path, time.time(), "0.30.0")
    with (
        _env_var("XDG_CACHE_HOME", str(tmp_path)),
        _env_var(uc.ENABLE_ENV, "1"),
        _env_var(uc.SUPPRESS_ENV, None),
    ):
        assert uc.update_notice("0.30.0") is None


def test_excessively_nested_metadata_cannot_supply_a_version(
    pypi_tls: ssl.SSLContext, tmp_path: Path
) -> None:
    """Check the same limit on a real HTTPS response and the local release cache."""
    depth = "[" * 512 + "null" + "]" * 512
    body = '{"info":{"version":"9.9.9"},"extra":' + depth + "}"
    with LocalHttpResponder(body=body.encode(), tls=pypi_tls) as server:
        cache = tmp_path / "notice.json"
        cache.write_text('{"checked_at":1,"latest":"8.8.8","extra":' + depth + "}", "utf-8")
        notice = uc.update_notice(
            current="1.0.0",
            now=2,
            env={uc.ENABLE_ENV: "1"},
            cache_path=cache,
            fetch=lambda: uc._fetch_latest(url=server.url),
        )
        assert notice is None
    assert len(server.requests) == 1
