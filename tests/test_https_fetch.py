# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — reading of public sources by the repository's tools
"""Read real TLS sites: the body, a redirect on the host, and everything that is refused."""

from __future__ import annotations

import ssl
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

import pytest
from tools.https_fetch import FetchRefusedError, read_https

from hang_guard import HANG_GUARD_SECONDS
from http_server_helpers import LocalHttpResponder, keep_failure, unclosed_resources
from self_signed_support import write_self_signed


class Trust:
    """One certificate for this host: how a site presents it and how a reader trusts it."""

    def __init__(self, directory: Path) -> None:
        certificate, key = write_self_signed(directory)
        self.site = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.site.minimum_version = ssl.TLSVersion.TLSv1_2
        self.site.load_cert_chain(certificate, key)
        self.reader = ssl.create_default_context(cafile=str(certificate))

    def read(self, source: str | Request, limit: int = 100) -> bytes:
        """Read ``source`` with trust in the certificate of this host."""
        return read_https(source, limit=limit, timeout=HANG_GUARD_SECONDS, context=self.reader)


@pytest.fixture
def trust(tmp_path: Path) -> Trust:
    """The certificate of this test's sites."""
    return Trust(tmp_path)


def test_a_source_is_read_with_the_headers_of_its_request(trust: Trust) -> None:
    with LocalHttpResponder(body=b"x" * 100, tls=trust.site) as site:
        assert trust.read(Request(f"{site.url}/feed", headers={"Accept": "text/plain"})) == (
            b"x" * 100
        )
        assert trust.read(f"{site.url}/plain") == b"x" * 100
    assert [request.path for request in site.requests] == ["/feed", "/plain"]
    assert site.requests[0].headers["Accept"] == "text/plain"


def test_a_redirect_on_the_same_host_is_followed(trust: Trust) -> None:
    with LocalHttpResponder(body=b"moved here", tls=trust.site) as new:
        headers = {"Location": f"{new.url}/new"}
        with LocalHttpResponder(
            body=b"", status=302, response_headers=headers, tls=trust.site
        ) as old:
            assert trust.read(f"{old.url}/old") == b"moved here"
    assert [request.path for request in new.requests] == ["/new"]


@pytest.mark.parametrize("place", ["another host", "plain HTTP"])
def test_a_redirect_elsewhere_is_refused_before_anything_is_sent(trust: Trust, place: str) -> None:
    """The refused place hears nothing, and the answer that named it is closed."""
    tls = trust.site if place == "another host" else None
    with LocalHttpResponder(body=b"elsewhere", tls=tls) as other, unclosed_resources() as warnings:
        target = other.url.replace("127.0.0.1", "localhost") if tls else other.url
        headers = {"Location": target}
        with LocalHttpResponder(
            body=b"", status=302, response_headers=headers, tls=trust.site
        ) as site:
            failure = keep_failure(lambda: trust.read(site.url), FetchRefusedError)
    assert failure.text == "the source redirected to another host or away from HTTPS"
    assert other.requests == []
    assert warnings == []


def test_a_body_above_the_limit_is_refused(trust: Trust) -> None:
    with (
        LocalHttpResponder(body=b"x" * 101, tls=trust.site) as site,
        pytest.raises(FetchRefusedError, match="more than 100 bytes"),
    ):
        trust.read(site.url)


@pytest.mark.parametrize("address", ["http://127.0.0.1:9/", Path(__file__).as_uri(), "data:,text"])
def test_only_an_https_address_is_read(trust: Trust, address: str) -> None:
    with pytest.raises(FetchRefusedError, match="only an HTTPS address"):
        trust.read(address)


def test_a_refusal_of_the_server_is_raised_with_its_response_closed(trust: Trust) -> None:
    with (
        LocalHttpResponder(body=b"refused", status=403, tls=trust.site) as site,
        unclosed_resources() as warnings,
    ):
        failure = keep_failure(lambda: trust.read(site.url), HTTPError)
    assert "403" in failure.text
    assert (failure.http_errors, failure.open_http_errors) == (1, 0)
    assert warnings == []


def test_a_certificate_nobody_vouches_for_is_refused(trust: Trust) -> None:
    """Without a given trust the system's applies, which does not know this certificate."""
    with (
        LocalHttpResponder(body=b"secret", tls=trust.site) as site,
        pytest.raises(OSError, match="CERTIFICATE_VERIFY_FAILED"),
    ):
        read_https(site.url, limit=100, timeout=HANG_GUARD_SECONDS)
    assert site.requests == []
