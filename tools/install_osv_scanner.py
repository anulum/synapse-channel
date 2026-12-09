# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — install one pinned OSV-Scanner release after two digest checks
"""Install the pinned OSV-Scanner Linux x86-64 release for the CI lint job.

The release's checksum document and its binary are each pinned by SHA-256; the
document must also name the binary with that same digest. Downloads come only
from GitHub's release hosts, each redirect hop checked before it is followed,
and are bounded in size. The executable is written to a new temporary file,
synced, made owner-only and moved into place, so a failed or tampered download
never leaves a runnable file behind.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import stat
import sys
import urllib.error
import urllib.request
from http.client import HTTPMessage
from pathlib import Path
from typing import IO, cast
from urllib.parse import urlparse

OSV_SCANNER_VERSION = "2.7.1"
OSV_SCANNER_BINARY_NAME = "osv-scanner_linux_amd64"
OSV_SCANNER_CHECKSUM_NAME = "osv-scanner_SHA256SUMS"
OSV_SCANNER_CHECKSUM_DIGEST = "f7d6b86d974ad856e2e944e3556d58033d76b7bb7126c76731129f1f1a12fd89"
OSV_SCANNER_BINARY_DIGEST = "fb7dab19a8bd9bbe5c3189f09d4b7ee1820c9553a23bac202648a56efd2f6ee8"
RELEASE_URL = f"https://github.com/google/osv-scanner/releases/download/v{OSV_SCANNER_VERSION}"
MAX_CHECKSUM_BYTES = 16 * 1024
MAX_BINARY_BYTES = 96 * 1024 * 1024
ALLOWED_DOWNLOAD_HOSTS = frozenset({"github.com", "release-assets.githubusercontent.com"})


def _on_release_host(url: str) -> bool:
    """Return whether ``url`` is HTTPS on one of GitHub's release hosts."""
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname in ALLOWED_DOWNLOAD_HOSTS


class ReleaseHostRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to GitHub's release hosts, checked before connecting."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Refuse a hop off GitHub's release hosts before any connection is made to it."""
        if not _on_release_host(newurl):
            raise urllib.error.HTTPError(
                newurl, code, "redirect outside GitHub's release hosts", headers, fp
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def sha256_hex(payload: bytes) -> str:
    """Return the lowercase SHA-256 digest of ``payload``."""
    return hashlib.sha256(payload).hexdigest()


def download(url: str, maximum_bytes: int) -> bytes:
    """Return one release asset, read from GitHub's release hosts and bounded in size.

    Parameters
    ----------
    url : str
        The HTTPS asset URL on ``github.com``.
    maximum_bytes : int
        The largest accepted body.

    Returns
    -------
    bytes
        The asset bytes.

    Raises
    ------
    RuntimeError
        When the URL or any redirect hop is off GitHub's release hosts (a hop is
        refused before it is connected to), the request fails, or the body is
        larger than ``maximum_bytes``.
    """
    if not _on_release_host(url):
        raise RuntimeError("OSV-Scanner download URL is outside GitHub's release hosts")
    request = urllib.request.Request(
        url, headers={"User-Agent": "synapse-channel-osv-scanner-installer/1"}
    )
    opener = urllib.request.build_opener(ReleaseHostRedirects())
    try:
        with opener.open(request, timeout=30) as response:
            # Each redirect hop was checked before it was followed; the final URL is checked again.
            if not _on_release_host(response.geturl()):
                raise RuntimeError("OSV-Scanner download redirected outside GitHub's release hosts")
            declared = response.headers.get("Content-Length")
            if declared is not None and int(declared) > maximum_bytes:
                raise RuntimeError("OSV-Scanner release asset exceeds its byte bound")
            payload = cast(bytes, response.read(maximum_bytes + 1))
    except (OSError, ValueError, urllib.error.URLError) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            # An error status or a refused redirect hop holds the response open; close
            # it now, not at garbage collection (CPython 3.14 warns about the latter).
            exc.close()
        raise RuntimeError("cannot retrieve the pinned OSV-Scanner release asset") from exc
    if len(payload) > maximum_bytes:
        raise RuntimeError("OSV-Scanner release asset exceeds its byte bound")
    return payload


def verify_release_payloads(checksums: bytes, binary: bytes) -> None:
    """Refuse a checksum document or binary that is not the pinned release.

    Parameters
    ----------
    checksums : bytes
        The release's SHA-256 checksum document.
    binary : bytes
        The Linux x86-64 executable.

    Raises
    ------
    ValueError
        When either digest differs from its pin, or the document does not bind the
        pinned binary exactly once under its release name.
    """
    if sha256_hex(checksums) != OSV_SCANNER_CHECKSUM_DIGEST:
        raise ValueError("OSV-Scanner checksum document digest does not match the release pin")
    if sha256_hex(binary) != OSV_SCANNER_BINARY_DIGEST:
        raise ValueError("OSV-Scanner binary digest does not match the release pin")
    try:
        lines = checksums.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError("OSV-Scanner checksum document is not UTF-8") from exc
    named = [line.split() for line in lines if line.endswith(f"  {OSV_SCANNER_BINARY_NAME}")]
    if named != [[OSV_SCANNER_BINARY_DIGEST, OSV_SCANNER_BINARY_NAME]]:
        raise ValueError("OSV-Scanner checksum document does not bind the pinned binary")


def install_osv_scanner(destination: Path) -> Path:
    """Download, verify and atomically install the pinned executable at ``destination``.

    Parameters
    ----------
    destination : pathlib.Path
        Where the executable goes; its parent is created when missing.

    Returns
    -------
    pathlib.Path
        The absolute installed path.
    """
    checksums = download(f"{RELEASE_URL}/{OSV_SCANNER_CHECKSUM_NAME}", MAX_CHECKSUM_BYTES)
    binary = download(f"{RELEASE_URL}/{OSV_SCANNER_BINARY_NAME}", MAX_BINARY_BYTES)
    verify_release_payloads(checksums, binary)
    destination = destination.absolute()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.verified-new")
    descriptor = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0), 0o600
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(binary)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
        os.replace(temporary, destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return destination


def main(argv: list[str] | None = None) -> int:
    """Install the pinned release; ``--destination`` names the executable path."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--destination", type=Path, default=Path(sys.prefix) / "bin" / "osv-scanner"
    )
    args = parser.parse_args(argv)
    installed = install_osv_scanner(args.destination)
    print(f"installed OSV-Scanner {OSV_SCANNER_VERSION} at {installed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
