# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — public HTTPS sites on this host, for programs that read fixed addresses
"""Serve fixed public addresses from this host over real TLS.

A tool that reads only fixed addresses cannot be pointed at a local server. The sites here
stand behind a real HTTP proxy: the tool runs unchanged in its own process, asks the proxy
for ``https://some.host`` and speaks TLS with a certificate for that name. The process gets
the proxy and the trust through the environment that every HTTPS client honours.
"""

from __future__ import annotations

import os
import ssl
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from hang_guard import HANG_GUARD_SECONDS
from self_signed_support import write_self_signed


@dataclass(frozen=True)
class Answer:
    """What one address answers."""

    body: bytes = b""
    status: int = 200
    headers: Mapping[str, str] = field(default_factory=dict)


class PublicSites:
    """The sites of some public addresses, while the ``with`` block runs."""

    def __init__(self, directory: Path, answers: Mapping[str, Answer]) -> None:
        """Prepare the sites.

        Parameters
        ----------
        directory : pathlib.Path
            Folder for the certificate and its key.
        answers : Mapping[str, Answer]
            The answer of each address. An address without a query also answers every
            query that has no answer of its own; any other address answers 404.
        """
        self.answers = dict(answers)
        self.requests: list[tuple[str, dict[str, str]]] = []
        """Every address asked, with the headers of its request."""
        hosts = sorted({str(urlsplit(url).hostname) for url in answers})
        self._certificate, key = write_self_signed(directory, "public sites", hosts)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(self._certificate, key)
        sites = self

        class Site(BaseHTTPRequestHandler):
            host = ""

            def do_GET(self) -> None:
                sites._answer(self, f"https://{self.host}{self.path}")

            def log_message(self, _format: str, *_args: object) -> None:
                return None

        class Proxy(BaseHTTPRequestHandler):
            def do_CONNECT(self) -> None:
                self.send_response(200)
                self.end_headers()
                name = self.path.rpartition(":")[0]
                handler = type("NamedSite", (Site,), {"host": name})
                try:
                    with tls.wrap_socket(self.connection, server_side=True) as channel:
                        handler(channel, self.client_address, self.server)
                except OSError:
                    # The client ended the connection, for one because it refused the certificate.
                    return

            def log_message(self, _format: str, *_args: object) -> None:
                return None

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def environment(self, **extra: str) -> dict[str, str]:
        """Return the environment of a process that reaches these sites and no others."""
        proxy = f"http://127.0.0.1:{self._server.server_port}"
        left = {
            name: value
            for name, value in os.environ.items()
            if not name.lower().endswith("_proxy") and name != "GITHUB_TOKEN"
        }
        return {
            **left,
            "HTTPS_PROXY": proxy,
            "HTTP_PROXY": proxy,
            "SSL_CERT_FILE": str(self._certificate),
            **extra,
        }

    def __enter__(self) -> PublicSites:
        """Start answering."""
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        """Stop the sites and close their socket."""
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=HANG_GUARD_SECONDS)

    def _answer(self, handler: BaseHTTPRequestHandler, address: str) -> None:
        self.requests.append((address, dict(handler.headers.items())))
        plain = address.partition("?")[0]
        answer = self.answers.get(address) or self.answers.get(plain) or Answer(status=404)
        handler.send_response(answer.status)
        for name, value in answer.headers.items():
            handler.send_header(name, value)
        handler.send_header("Content-Length", str(len(answer.body)))
        handler.end_headers()
        handler.wfile.write(answer.body)
