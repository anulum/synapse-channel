# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — SSRF-resistant webhook transport tests

from __future__ import annotations

import socket
import ssl
import subprocess
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import Request

import pytest

from hang_guard import HANG_GUARD_SECONDS
from http_server_helpers import keep_failure, unclosed_resources
from synapse_channel import safe_webhook_transport as transport


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("8.8.8.8", True),
        ("1.1.1.1", True),
        ("2606:4700:4700::1111", True),
        ("::ffff:8.8.8.8", True),
        ("127.0.0.1", False),
        ("10.0.0.1", False),
        ("192.168.1.5", False),
        ("169.254.1.1", False),
        ("100.64.0.1", False),
        ("224.0.0.1", False),
        ("240.0.0.1", False),
        ("0.0.0.0", False),
        ("::1", False),
        ("fe80::1", False),
        ("::ffff:127.0.0.1", False),
        ("fe80::1%eth0", False),
        ("not-an-ip", False),
    ],
)
def test_is_public_address_admits_only_globally_routable(address: str, public: bool) -> None:
    assert transport.is_public_address(address) is public


def _patch_getaddrinfo(monkeypatch: pytest.MonkeyPatch, answers: object) -> None:
    monkeypatch.setattr("synapse_channel.safe_webhook_transport.socket.getaddrinfo", answers)


def test_resolve_pinned_endpoints_returns_every_public_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_getaddrinfo(
        monkeypatch,
        lambda *_a, **_k: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
        ],
    )
    assert transport.resolve_pinned_endpoints("host.invalid", 443, allow_local=False) == [
        "8.8.8.8",
        "1.1.1.1",
    ]


def test_resolve_pinned_endpoints_rejects_any_non_public_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_getaddrinfo(
        monkeypatch,
        lambda *_a, **_k: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ],
    )
    with pytest.raises(URLError, match="must not target local networks"):
        transport.resolve_pinned_endpoints("mixed.invalid", 443, allow_local=False)


def test_resolve_pinned_endpoints_allows_local_when_requested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_getaddrinfo(
        monkeypatch,
        lambda *_a, **_k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))],
    )
    assert transport.resolve_pinned_endpoints("localhost", 80, allow_local=True) == ["127.0.0.1"]


def test_resolve_pinned_endpoints_wraps_resolver_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*_a: object, **_k: object) -> list[Any]:
        raise OSError("no such host")

    _patch_getaddrinfo(monkeypatch, boom)
    with pytest.raises(URLError, match="could not resolve webhook target"):
        transport.resolve_pinned_endpoints("nx.invalid", 80, allow_local=False)


def test_resolve_pinned_endpoints_rejects_empty_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_getaddrinfo(
        monkeypatch,
        lambda *_a, **_k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ())],
    )
    with pytest.raises(URLError, match="could not resolve webhook target"):
        transport.resolve_pinned_endpoints("empty.invalid", 80, allow_local=False)


def test_open_pinned_socket_falls_back_to_the_next_address() -> None:
    with _Receiver() as receiver:
        # 127.0.0.2 is loopback with nothing listening; the fallback reaches the
        # server on 127.0.0.1 without re-resolving.
        sock = transport._open_pinned_socket(["127.0.0.2", "127.0.0.1"], receiver.port, 2.0)
        sock.close()


def test_open_pinned_socket_raises_when_no_address_is_reachable() -> None:
    port = free_port()
    with pytest.raises(OSError):
        transport._open_pinned_socket(["127.0.0.2", "127.0.0.3"], port, 2.0)


def test_safe_opener_delivers_to_a_pinned_public_alias(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    with _Receiver() as receiver:
        original = socket.getaddrinfo

        def resolve(host: str, port: int, *_a: object, **_k: object) -> list[Any]:
            calls.append(host)
            if host == "pinned.test":
                # First resolution is loopback; any later resolution would rebind
                # to an unroutable address — pinning must connect to the first.
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
            return original(host, port, type=socket.SOCK_STREAM)

        monkeypatch.setattr("synapse_channel.safe_webhook_transport.socket.getaddrinfo", resolve)
        opener = transport.build_safe_opener(allow_local=True)
        req = Request(
            f"http://pinned.test:{receiver.port}/hook",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req, timeout=HANG_GUARD_SECONDS) as response:
            transport.read_bounded(response)

    assert receiver.paths == ["/hook"]
    assert calls.count("pinned.test") == 1


def test_safe_opener_follows_a_307_redirect_and_preserves_the_post(
    tmp_path: Path,
) -> None:
    with _Receiver() as receiver:
        with _Redirect(location=f"http://localhost:{receiver.port}/final", code=307) as proxy:
            opener = transport.build_safe_opener(allow_local=True)
            req = Request(
                f"http://localhost:{proxy.port}/start",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req, timeout=HANG_GUARD_SECONDS) as response:
                transport.read_bounded(response)

    assert proxy.paths == ["/start"]
    assert receiver.paths == ["/final"]
    assert receiver.methods == ["POST"]


def test_safe_opener_follows_a_plain_302_redirect() -> None:
    with _Receiver() as receiver:
        with _Redirect(location=f"http://localhost:{receiver.port}/moved", code=302) as proxy:
            opener = transport.build_safe_opener(allow_local=True)
            with opener.open(
                f"http://localhost:{proxy.port}/start", timeout=HANG_GUARD_SECONDS
            ) as response:
                transport.read_bounded(response)

    assert receiver.paths == ["/moved"]
    assert receiver.methods == ["GET"]


@pytest.mark.parametrize("header_name", ["Authorization", "Webhook-Signature"])
@pytest.mark.parametrize("tls", [False, True])
@pytest.mark.parametrize("code", [307, 308])
def test_authenticated_same_origin_redirect_preserves_post_and_sensitive_header(
    tmp_path: Path,
    header_name: str,
    tls: bool,
    code: int,
) -> None:
    """Keep an authenticated POST and its exact credential on one HTTP(S) origin."""
    certfile, keyfile = _localhost_cert(tmp_path) if tls else (None, None)
    with _Redirect(location="/final", code=code, certfile=certfile, keyfile=keyfile) as endpoint:
        opener = transport.build_safe_opener(
            allow_local=True, ca_file=str(certfile) if certfile else None
        )
        req = Request(
            f"{endpoint.url}/start",
            data=b'{"task":"safe"}',
            headers={
                header_name: "test-only-secret",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with opener.open(req, timeout=HANG_GUARD_SECONDS) as response:
            transport.read_bounded(response)

    assert endpoint.paths == ["/start", "/final"]
    assert endpoint.methods == ["POST", "POST"]
    assert endpoint.sensitive_header_names == [{header_name.casefold()}, {header_name.casefold()}]
    assert [item[header_name.casefold()] for item in endpoint.received_headers] == [
        "test-only-secret",
        "test-only-secret",
    ]
    assert endpoint.bodies == [b'{"task":"safe"}', b'{"task":"safe"}']


@pytest.mark.parametrize("header_name", ["Authorization", "Webhook-Signature"])
@pytest.mark.parametrize("code", [301, 302, 303])
def test_authenticated_redirect_refuses_method_rewrite_statuses(
    header_name: str, code: int
) -> None:
    """Reject status codes that could rewrite a credential-bearing request."""
    with _Redirect(location="/final", code=code) as endpoint:
        opener = transport.build_safe_opener(allow_local=True)
        req = Request(
            f"{endpoint.url}/start",
            data=b"{}",
            headers={header_name: "test-only-secret"},
            method="POST",
        )
        with pytest.raises(URLError, match="require status 307 or 308"):
            opener.open(req, timeout=2.0)

    assert endpoint.paths == ["/start"]


@pytest.mark.parametrize(
    "header_name",
    [
        "Authorization",
        "authorization",
        "Proxy-Authorization",
        "Cookie",
        "Cookie2",
        "Webhook-Signature",
        "wEbHoOk-SiGnAtUrE",
    ],
)
@pytest.mark.parametrize("code", [307, 308])
def test_sensitive_header_never_crosses_origin(
    header_name: str,
    code: int,
) -> None:
    """Refuse a second origin before it can receive any signed request bytes."""
    with _Receiver() as receiver:
        with _Redirect(location=f"{receiver.url}/final", code=code) as proxy:
            opener = transport.build_safe_opener(allow_local=True)
            req = Request(
                f"{proxy.url}/start",
                data=b"{}",
                headers={header_name: "test-only-secret"},
                method="POST",
            )
            with pytest.raises(URLError, match="must not cross origins"):
                opener.open(req, timeout=2.0)

    assert proxy.paths == ["/start"]
    assert receiver.paths == []


@pytest.mark.parametrize("header_name", ["Authorization", "Webhook-Signature"])
def test_sensitive_header_never_crosses_hostname_on_the_same_port(header_name: str) -> None:
    """An unredirected credential also remains bound to its original hostname."""
    with _Redirect(location="/unused", code=307) as endpoint:
        endpoint.location = f"http://127.0.0.1:{endpoint.port}/final"
        opener = transport.build_safe_opener(allow_local=True)
        req = Request(
            f"{endpoint.url}/start",
            data=b"{}",
            method="POST",
        )
        req.add_unredirected_header(header_name, "test-only-secret")
        with pytest.raises(URLError, match="must not cross origins"):
            opener.open(req, timeout=2.0)

    assert endpoint.paths == ["/start"]


@pytest.mark.parametrize("header_name", ["Authorization", "Webhook-Signature"])
def test_authenticated_http_to_https_redirect_is_refused(tmp_path: Path, header_name: str) -> None:
    """Changing scheme creates a different credential authority even with TLS."""
    certfile, keyfile = _localhost_cert(tmp_path)
    with _Receiver(certfile=certfile, keyfile=keyfile) as receiver:
        with _Redirect(location=f"{receiver.url}/upgraded", code=307) as proxy:
            opener = transport.build_safe_opener(allow_local=True, ca_file=str(certfile))
            req = Request(
                f"{proxy.url}/start",
                data=b"{}",
                headers={header_name: "test-only-secret"},
                method="POST",
            )
            with pytest.raises(URLError, match="must not cross origins"):
                opener.open(req, timeout=2.0)

    assert proxy.paths == ["/start"]
    assert receiver.paths == []


@pytest.mark.parametrize("authenticated", [False, True])
def test_https_to_http_redirect_is_always_refused(
    tmp_path: Path,
    authenticated: bool,
) -> None:
    certfile, keyfile = _localhost_cert(tmp_path)
    headers = {"Authorization": "Bearer test-only-secret"} if authenticated else {}
    with _Receiver() as receiver:
        with _Redirect(
            location=f"{receiver.url}/downgraded",
            code=307,
            certfile=certfile,
            keyfile=keyfile,
        ) as proxy:
            opener = transport.build_safe_opener(allow_local=True, ca_file=str(certfile))
            req = Request(
                f"{proxy.url}/start",
                data=b"{}",
                headers=headers,
                method="POST",
            )
            with pytest.raises(URLError, match="must not downgrade HTTPS to HTTP"):
                opener.open(req, timeout=2.0)

    assert proxy.paths == ["/start"]
    assert receiver.paths == []


@pytest.mark.parametrize(
    "location",
    [
        "http://user@localhost/final",
        "http://localhost:/final",
        "http://localhost,attacker.test/final",
        "http://localhost\\@attacker.test/final",
        "http://%6cocalhost/final",
    ],
)
def test_redirect_refuses_credential_or_ambiguous_authority(location: str) -> None:
    with _Redirect(location=location, code=307) as proxy:
        opener = transport.build_safe_opener(allow_local=True)
        with pytest.raises(URLError, match="one exact HTTP\\(S\\) origin"):
            opener.open(f"{proxy.url}/start", timeout=2.0)

    assert proxy.paths == ["/start"]


def test_scheme_relative_same_origin_307_is_permitted() -> None:
    with _Redirect(location="/unused", code=307) as endpoint:
        endpoint.location = f"//localhost:{endpoint.port}/final"
        opener = transport.build_safe_opener(allow_local=True)
        req = Request(
            f"{endpoint.url}/start",
            data=b"{}",
            headers={"Authorization": "Bearer test-only-secret"},
            method="POST",
        )
        with opener.open(req, timeout=HANG_GUARD_SECONDS) as response:
            transport.read_bounded(response)

    assert endpoint.paths == ["/start", "/final"]


def test_redirect_discards_body_before_following() -> None:
    """Do not wait for an advertised redirect body before the next request."""
    with _Redirect(location="/final", code=307, block_body_until_followed=True) as endpoint:
        opener = transport.build_safe_opener(allow_local=True)
        req = Request(
            f"{endpoint.url}/start",
            data=b"{}",
            headers={"Webhook-Signature": "v1,test-only-signature"},
            method="POST",
        )
        with opener.open(req, timeout=0.5) as response:
            transport.read_bounded(response)

    assert endpoint.paths == ["/start", "/final"]
    assert endpoint.followed.is_set()


@pytest.mark.parametrize(
    ("kind", "status", "reason"),
    [
        ("downgrade", 307, transport.REDIRECT_DOWNGRADE_ERROR),
        ("cross-origin", 307, transport.AUTH_REDIRECT_ORIGIN_ERROR),
        ("signed-post", 301, transport.AUTH_REDIRECT_STATUS_ERROR),
        ("signed-post", 302, transport.AUTH_REDIRECT_STATUS_ERROR),
        ("signed-post", 303, transport.AUTH_REDIRECT_STATUS_ERROR),
        ("limit", 307, transport.REDIRECT_LIMIT_ERROR),
    ],
)
def test_each_redirect_refusal_keeps_its_status_and_reason(
    tmp_path: Path, kind: str, status: int, reason: str
) -> None:
    """A refused redirect carries the receiver status and the existing reason text."""
    certfile: Path | None = None
    keyfile: Path | None = None
    ca_file: str | None = None
    headers: dict[str, str] = {"Webhook-Signature": "v1,test-only-signature"}
    location = "/final"
    always_redirect = False
    if kind == "downgrade":
        certfile, keyfile = _localhost_cert(tmp_path)
        ca_file = str(certfile)
        headers = {"Authorization": "Bearer test-only-secret"}
    elif kind == "cross-origin":
        headers = {"Authorization": "Bearer test-only-secret"}
    elif kind == "limit":
        headers = {"Authorization": "Bearer test-only-secret"}
        location = "/loop"
        always_redirect = True

    def open_refused(proxy: _Redirect) -> None:
        opener = transport.build_safe_opener(allow_local=True, ca_file=ca_file)
        request = Request(
            f"{proxy.url}/start",
            data=b"{}",
            headers=headers,
            method="POST",
        )
        with pytest.raises(transport.RedirectRefusedError, match=reason) as caught:
            opener.open(request, timeout=2.0)
        assert caught.value.status == status
        assert caught.value.reason == reason
        assert isinstance(caught.value, URLError)

    if kind == "downgrade":
        with _Receiver() as receiver:
            with _Redirect(
                location=f"{receiver.url}/downgraded",
                code=status,
                certfile=certfile,
                keyfile=keyfile,
            ) as proxy:
                open_refused(proxy)
            assert receiver.paths == []
    elif kind == "cross-origin":
        with _Receiver() as receiver:
            with _Redirect(location=f"{receiver.url}/final", code=status) as proxy:
                open_refused(proxy)
            assert receiver.paths == []
    else:
        with _Redirect(location=location, code=status, always_redirect=always_redirect) as proxy:
            open_refused(proxy)


def test_redirect_chain_limit_is_explicit_and_bounded() -> None:
    with _Redirect(location="/loop", code=307, always_redirect=True) as endpoint:
        opener = transport.build_safe_opener(allow_local=True)
        req = Request(
            f"{endpoint.url}/start",
            data=b"{}",
            headers={"Authorization": "Bearer test-only-secret"},
            method="POST",
        )
        with pytest.raises(URLError, match="redirect limit exceeded") as exc_info:
            opener.open(req, timeout=2.0)

    assert len(endpoint.paths) <= transport.WEBHOOK_MAX_REDIRECTS + 1
    assert "test-only-secret" not in str(exc_info.value)


def test_a_refused_redirect_leaves_no_socket_open() -> None:
    """A kept redirect refusal holds no open socket: the response is closed first."""
    with _Redirect(location="/loop", code=307, always_redirect=True) as endpoint:
        opener = transport.build_safe_opener(allow_local=True)
        req = Request(f"{endpoint.url}/start", data=b"{}", method="POST")
        with unclosed_resources() as leaked:
            kept = keep_failure(lambda: opener.open(req, timeout=HANG_GUARD_SECONDS), URLError)
    assert kept.text == f"<urlopen error {transport.REDIRECT_LIMIT_ERROR}>"
    assert kept.http_errors == 0  # the refusal is raised in the handler, not as an HTTP error
    assert leaked == []


def test_webhook_redirect_policy_descriptor_is_stable_and_value_free() -> None:
    assert transport.describe_webhook_redirect_policy() == {
        "https_downgrade": "deny",
        "sensitive_headers": [
            "authorization",
            "cookie",
            "cookie2",
            "proxy-authorization",
            "webhook-signature",
        ],
        "authenticated_statuses": [307, 308],
        "authenticated_origin": "exact",
        "max_redirects": 5,
    }


def test_safe_opener_refuses_a_redirect_to_a_non_http_scheme() -> None:
    with _Redirect(location="ftp://example.invalid/loot", code=302) as proxy:
        opener = transport.build_safe_opener(allow_local=True)
        with pytest.raises(URLError, match="one exact HTTP\\(S\\) origin"):
            opener.open(f"http://localhost:{proxy.port}/start", timeout=2.0)


def test_safe_opener_ignores_environment_proxies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("http_proxy", "http://10.0.0.9:3128")
    with _Receiver() as receiver:
        opener = transport.build_safe_opener(allow_local=True)
        with opener.open(
            f"http://localhost:{receiver.port}/direct", timeout=HANG_GUARD_SECONDS
        ) as response:
            transport.read_bounded(response)

    assert receiver.paths == ["/direct"]


def test_https_pinned_connection_verifies_the_hostname(tmp_path: Path) -> None:
    certfile, keyfile = _localhost_cert(tmp_path)
    with _Receiver(certfile=certfile, keyfile=keyfile) as receiver:
        opener = transport.build_safe_opener(allow_local=True, ca_file=str(certfile))
        req = Request(
            f"https://localhost:{receiver.port}/secure",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req, timeout=HANG_GUARD_SECONDS) as response:
            transport.read_bounded(response)

    assert receiver.paths == ["/secure"]


def test_read_bounded_caps_the_response_body() -> None:
    class _Body:
        def __init__(self) -> None:
            self.requested: int | None = None

        def read(self, amount: int) -> bytes:
            self.requested = amount
            return b"x" * amount

    body = _Body()
    transport.read_bounded(body)
    assert body.requested == transport.WEBHOOK_MAX_RESPONSE_BYTES


def test_remote_public_http_webhook_is_refused_before_opening_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default safe transport refuses remote plaintext HTTP before TCP connect."""
    from synapse_channel import a2a_push

    connect_calls: list[object] = []

    def fake_getaddrinfo(
        host: str, port: int, *_args: object, **_kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        assert host == "hooks.example"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    def forbid_connect(*args: object, **kwargs: object) -> socket.socket:
        connect_calls.append((args, kwargs))
        raise AssertionError("socket.create_connection must not be called")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", forbid_connect)

    opener = transport.build_safe_opener(allow_local=False)
    req = Request(
        "http://hooks.example/hook",
        data=b'{"task":{}}',
        headers={"Authorization": "Bearer secret-token"},
        method="POST",
    )
    with pytest.raises(URLError, match=transport.INSECURE_WEBHOOK_ERROR):
        opener.open(req, timeout=2.0)

    with pytest.raises(URLError, match=a2a_push.INSECURE_WEBHOOK_ERROR):
        a2a_push.WebhookDeliveryClient()(
            {
                "url": "http://hooks.example/hook",
                "headers": {"Authorization": "Bearer secret-token"},
                "payload": {"task": {"id": "t-1"}},
            }
        )

    assert connect_calls == []


def test_remote_http_opt_in_permits_public_http_while_still_blocking_local_rebind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """allow_insecure_http permits explicit remote HTTP without weakening SSRF."""
    from synapse_channel import a2a_push

    with _Receiver() as receiver:
        seen_addresses: list[list[str]] = []
        original_getaddrinfo = socket.getaddrinfo

        def fake_getaddrinfo(host: str, port: int, *_args: object, **_kwargs: object) -> list[Any]:
            if host == "rebind-allow.example":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
            if host == "public-allow.example":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
            return original_getaddrinfo(host, port, type=socket.SOCK_STREAM)

        def redirect_pinned_to_receiver(
            addresses: list[str], _port: int, timeout: float | None
        ) -> socket.socket:
            seen_addresses.append(list(addresses))
            return socket.create_connection(("127.0.0.1", receiver.port), timeout)

        monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
        monkeypatch.setattr(transport, "_open_pinned_socket", redirect_pinned_to_receiver)

        opener = transport.build_safe_opener(allow_local=False, allow_insecure_http=True)
        with opener.open(
            "http://public-allow.example/plaintext", timeout=HANG_GUARD_SECONDS
        ) as response:
            transport.read_bounded(response)

        client = a2a_push.WebhookDeliveryClient(
            allow_local_targets=False,
            allow_insecure_http=True,
            timeout_seconds=HANG_GUARD_SECONDS,
        )
        client(
            {
                "url": "http://public-allow.example/client-plaintext",
                "headers": {},
                "payload": {"task": {"id": "t-plaintext"}},
            }
        )

        with pytest.raises(URLError, match=transport.LOCAL_TARGET_ERROR):
            opener.open("http://rebind-allow.example/blocked", timeout=2.0)
        with pytest.raises(URLError, match=transport.LOCAL_TARGET_ERROR):
            transport.build_safe_opener(allow_local=False).open(
                "http://rebind-allow.example/blocked-default", timeout=2.0
            )

    assert seen_addresses == [["93.184.216.34"], ["93.184.216.34"]]
    assert receiver.paths == ["/plaintext", "/client-plaintext"]


class _Receiver:
    def __init__(self, *, certfile: Path | None = None, keyfile: Path | None = None) -> None:
        self.paths: list[str] = []
        self.methods: list[str] = []
        self.port = free_port()
        self._scheme = "https" if certfile is not None else "http"
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self) -> None:
                owner.paths.append(self.path)
                owner.methods.append(self.command)
                length = int(self.headers.get("Content-Length") or "0")
                if length:
                    self.rfile.read(length)
                self.send_response(HTTPStatus.NO_CONTENT)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = _handle
            do_POST = _handle

            def log_message(self, _format: str, *_args: Any) -> None:
                return None

        self._server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        if certfile is not None and keyfile is not None:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(certfile, keyfile)
            self._server.socket = context.wrap_socket(self._server.socket, server_side=True)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> _Receiver:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=HANG_GUARD_SECONDS)

    @property
    def url(self) -> str:
        return f"{self._scheme}://localhost:{self.port}"


class _Redirect:
    def __init__(
        self,
        *,
        location: str,
        code: int,
        certfile: Path | None = None,
        keyfile: Path | None = None,
        always_redirect: bool = False,
        block_body_until_followed: bool = False,
    ) -> None:
        """Capture native request evidence and serve controlled HTTP(S) redirects."""
        self.location = location
        self.code = code
        self.always_redirect = always_redirect
        self.block_body_until_followed = block_body_until_followed
        self.followed = threading.Event()
        self.port = free_port()
        self.paths: list[str] = []
        self.methods: list[str] = []
        self.sensitive_header_names: list[set[str]] = []
        self.received_headers: list[dict[str, str]] = []
        self.bodies: list[bytes] = []
        self._scheme = "https" if certfile is not None else "http"
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self) -> None:
                """Record literal headers and bytes before issuing the response."""
                owner.paths.append(self.path)
                owner.methods.append(self.command)
                owner.received_headers.append(
                    {str(name).casefold(): value for name, value in self.headers.items()}
                )
                owner.sensitive_header_names.append(
                    {
                        str(name).casefold()
                        for name in self.headers
                        if str(name).casefold() in transport.SENSITIVE_WEBHOOK_HEADERS
                    }
                )
                length = int(self.headers.get("Content-Length") or "0")
                owner.bodies.append(self.rfile.read(length) if length else b"")
                should_redirect = owner.always_redirect or self.path == "/start"
                self.send_response(owner.code if should_redirect else HTTPStatus.NO_CONTENT)
                if should_redirect:
                    self.send_header("Location", owner.location)
                self.send_header(
                    "Content-Length",
                    "1048576" if should_redirect and owner.block_body_until_followed else "0",
                )
                self.end_headers()
                if should_redirect and owner.block_body_until_followed:
                    owner.followed.wait(timeout=HANG_GUARD_SECONDS)
                else:
                    owner.followed.set()

            do_GET = _handle
            do_POST = _handle

            def log_message(self, _format: str, *_args: Any) -> None:
                return None

        self._server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        if certfile is not None and keyfile is not None:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(certfile, keyfile)
            self._server.socket = context.wrap_socket(self._server.socket, server_side=True)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"{self._scheme}://localhost:{self.port}"

    def __enter__(self) -> _Redirect:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        """Release the controlled withheld body and close the owned server."""
        self.followed.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=HANG_GUARD_SECONDS)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _localhost_cert(tmp_path: Path) -> tuple[Path, Path]:
    certfile = tmp_path / "cert.pem"
    keyfile = tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=DNS:localhost,IP:127.0.0.1",
            "-keyout",
            str(keyfile),
            "-out",
            str(certfile),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return certfile, keyfile
