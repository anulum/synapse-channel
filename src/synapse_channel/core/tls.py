# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — hub TLS context construction
"""TLS helpers for native ``wss://`` hub deployment."""

from __future__ import annotations

import os
import ssl
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from typing import Protocol, cast

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.member_text import MemberText
from synapse_channel.core.secret_files import (
    SecretFileError,
    read_regular_file_bytes,
    read_secret_file,
)
from synapse_channel.core.secure_path import open_new_owner_only_file


class HubTLSConfigError(SynapseError, ValueError):
    """Raised when the hub TLS certificate configuration is incomplete or invalid."""

    code = "hub_tls_config"


def _require_certificate_pin_support() -> None:
    """Refuse certificate-pin operation when its optional parser is absent.

    Live TLS peers expose DER bytes only after OpenSSL has accepted the
    certificate, but Synapse deliberately parses and re-encodes those bytes so
    file and socket pins share one canonical representation.  A serving policy
    therefore needs the ``encryption`` extra before the hub begins accepting
    connections, not after the first peer reaches the authorisation gate.
    """
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
    except ImportError as exc:
        raise HubTLSConfigError(
            "certificate-pin verification requires the optional cryptography package; "
            "install synapse-channel[encryption]"
        ) from exc
    _ = x509, serialization


def _write_private_tls_material(path: Path, material: bytes) -> None:
    """Write one new TLS staging file for this account alone."""
    descriptor = open_new_owner_only_file(path, strict=True)
    try:
        view = memoryview(material)
        written = 0
        while written < len(view):
            written += os.write(descriptor, view[written:])
    finally:
        os.close(descriptor)


def load_client_certificate_chain(
    context: ssl.SSLContext,
    *,
    certfile: str | Path | None,
    keyfile: str | Path | None,
) -> None:
    """Load one paired owner-only client identity into ``context``.

    Both operator files are captured through the no-follow owner-only loader,
    then staged in a fresh private directory for ``SSLContext.load_cert_chain``.
    The TLS library never reopens the operator paths, so a concurrent rotation
    cannot combine certificate and key bytes from different generations.

    Parameters
    ----------
    context : ssl.SSLContext
        TLS context the identity is loaded into.
    certfile : str | Path | None
        Owner-only PEM client certificate; given with ``keyfile``, or neither.
    keyfile : str | Path | None
        Owner-only PEM key of that certificate; given with it, or neither.

    Raises
    ------
    HubTLSConfigError
        If only one path is supplied, either file is unsafe, or the captured
        certificate and key are malformed or mismatched.
    """
    if (certfile is None) != (keyfile is None):
        raise HubTLSConfigError(
            "multi-hub client certificate and private key must be configured together"
        )
    if certfile is None or keyfile is None:
        return
    try:
        certificate = read_secret_file(
            certfile,
            flag="--multihub-client-certfile",
            require_single_link=True,
        ).encode("utf-8")
        private_key = read_secret_file(
            keyfile,
            flag="--multihub-client-keyfile",
            require_single_link=True,
        ).encode("utf-8")
        with tempfile.TemporaryDirectory(prefix="synapse-multihub-client-") as directory:
            root = Path(directory)
            captured_cert = root / "client-cert.pem"
            captured_key = root / "client-key.pem"
            _write_private_tls_material(captured_cert, certificate)
            _write_private_tls_material(captured_key, private_key)
            context.load_cert_chain(certfile=str(captured_cert), keyfile=str(captured_key))
    except (OSError, ssl.SSLError, SecretFileError) as exc:
        raise HubTLSConfigError(f"could not load multi-hub client identity: {exc}") from exc


class MTLSVerificationResult(MemberText, StrEnum):
    """Stable mutual-TLS peer verification result strings."""

    VALID = "valid"
    MISSING_CERTIFICATE = "missing_certificate"
    UNKNOWN_PEER = "unknown_peer"
    REVOKED_PEER = "revoked_peer"
    BAD_CERTIFICATE_PIN = "bad_certificate_pin"
    PROJECT_SCOPE_MISMATCH = "project_scope_mismatch"
    UNKNOWN_SIGNING_KEY = "unknown_signing_key"


@dataclass(frozen=True)
class MTLSTrustedPeer:
    """One operator-managed trusted peer entry.

    Attributes
    ----------
    peer_id : str
        Stable peer identifier.
    certificate_pins : frozenset[str]
        Accepted certificate SHA-256 pins in ``sha256:<hex>`` form.
    signing_key_ids : frozenset[str]
        Event-signing key ids this peer may use.
    projects : frozenset[str]
        Local project namespaces this peer may address.
    revoked : bool, default=False
        When ``True``, the peer fails verification with ``revoked_peer``.
    """

    peer_id: str
    certificate_pins: frozenset[str]
    signing_key_ids: frozenset[str]
    projects: frozenset[str]
    revoked: bool = False


@dataclass(frozen=True)
class MTLSPeerTrustBundle:
    """Operator-managed mutual-TLS peer trust bundle.

    Attributes
    ----------
    peers : dict[str, MTLSTrustedPeer]
        Trusted peer entries keyed by peer id.
    """

    peers: dict[str, MTLSTrustedPeer]

    def verify_peer_certificate(
        self,
        peer_id: str,
        *,
        certfile: str | Path,
        project: str,
        signing_key_id: str,
    ) -> MTLSVerificationResult:
        """Verify a peer certificate pin, project scope, and signing key.

        Parameters
        ----------
        peer_id : str
            Peer id expected in the trust bundle.
        certfile : str | Path
            PEM certificate file presented by the peer.
        project : str
            Local project namespace for the connection or event.
        signing_key_id : str
            Event-signing key id associated with this peer.

        Returns
        -------
        MTLSVerificationResult
            Stable result describing success or the refusal reason.
        """
        resolved = self._resolve_peer(peer_id, project=project, signing_key_id=signing_key_id)
        if isinstance(resolved, MTLSVerificationResult):
            return resolved
        try:
            pin = certificate_sha256_pin(certfile)
        except HubTLSConfigError:
            return MTLSVerificationResult.MISSING_CERTIFICATE
        if pin not in resolved.certificate_pins:
            return MTLSVerificationResult.BAD_CERTIFICATE_PIN
        return MTLSVerificationResult.VALID

    def verify_peer_pin(
        self,
        peer_id: str,
        *,
        pin: str,
        project: str,
        signing_key_id: str,
    ) -> MTLSVerificationResult:
        """Verify an already-computed certificate pin, project scope, and signing key.

        The pin counterpart of :meth:`verify_peer_certificate` for a peer whose certificate
        arrives as live bytes rather than an operator-pinned file — the serving side of a
        multi-hub pull hashes the peer's certificate off the live mutual-TLS socket and checks
        it here, while the file-based method serves the following side. The peer, revocation,
        project-scope, and signing-key checks run in the same deny-by-default order; only the
        final pin comparison differs in where the pin came from.

        Parameters
        ----------
        peer_id : str
            Peer id expected in the trust bundle.
        pin : str
            Certificate SHA-256 pin in ``sha256:<hex>`` form, computed from the presented
            certificate (for example by :func:`certificate_sha256_pin_from_der`).
        project : str
            Local project namespace for the connection or event.
        signing_key_id : str
            Event-signing key id associated with this peer.

        Returns
        -------
        MTLSVerificationResult
            Stable result describing success or the refusal reason.
        """
        resolved = self._resolve_peer(peer_id, project=project, signing_key_id=signing_key_id)
        if isinstance(resolved, MTLSVerificationResult):
            return resolved
        if pin not in resolved.certificate_pins:
            return MTLSVerificationResult.BAD_CERTIFICATE_PIN
        return MTLSVerificationResult.VALID

    def _resolve_peer(
        self, peer_id: str, *, project: str, signing_key_id: str
    ) -> MTLSTrustedPeer | MTLSVerificationResult:
        """Resolve the trusted peer and run the checks that precede the pin comparison.

        Returns the :class:`MTLSTrustedPeer` when the peer is known, active, scoped to the
        project, and accepts the signing key; otherwise the first refusing
        :class:`MTLSVerificationResult`. Shared by :meth:`verify_peer_certificate` and
        :meth:`verify_peer_pin` so both keep the same deny-by-default order.
        """
        peer = self.peers.get(peer_id)
        if peer is None:
            return MTLSVerificationResult.UNKNOWN_PEER
        if peer.revoked:
            return MTLSVerificationResult.REVOKED_PEER
        if project not in peer.projects:
            return MTLSVerificationResult.PROJECT_SCOPE_MISMATCH
        if signing_key_id not in peer.signing_key_ids:
            return MTLSVerificationResult.UNKNOWN_SIGNING_KEY
        return peer


def _canonical_der(data: bytes) -> bytes:
    """Parse PEM or DER certificate bytes and return their canonical DER encoding.

    Re-encoding through ``cryptography`` normalises the bytes so a PEM file, a DER file, and
    the live socket's ``getpeercert(binary_form=True)`` of the same certificate all hash to the
    same pin.
    """
    _require_certificate_pin_support()
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    try:
        certificate = x509.load_pem_x509_certificate(data)
    except ValueError:
        try:
            certificate = x509.load_der_x509_certificate(data)
        except ValueError as exc:
            raise HubTLSConfigError("could not parse peer certificate") from exc
    return certificate.public_bytes(serialization.Encoding.DER)


def _load_certificate_der(certfile: str | Path) -> bytes:
    """Load a PEM or DER certificate file and return canonical DER bytes.

    Opens with ``O_NOFOLLOW`` and requires a regular file so a final-path
    symlink cannot substitute the operator's pin material.
    Public PEMs may remain mode 0644 — this is not an owner-only secret floor.
    """
    path = Path(certfile)
    try:
        data = read_regular_file_bytes(path, label="peer-certificate-pin")
    except SecretFileError as exc:
        raise HubTLSConfigError(f"could not load peer certificate: {exc}") from exc
    return _canonical_der(data)


def certificate_sha256_pin(certfile: str | Path) -> str:
    """Return the SHA-256 certificate pin for a PEM or DER certificate.

    Parameters
    ----------
    certfile : str | Path
        Certificate file to hash after DER canonicalisation.

    Returns
    -------
    str
        Pin formatted as ``sha256:<hex>``.
    """
    return "sha256:" + sha256(_load_certificate_der(certfile)).hexdigest()


def certificate_sha256_pin_from_der(der: bytes) -> str:
    """Return the SHA-256 certificate pin for a certificate's raw DER bytes.

    The counterpart of :func:`certificate_sha256_pin` for a certificate read off a live socket
    (``ssl.SSLObject.getpeercert(binary_form=True)``) rather than a file. The bytes are
    canonicalised the same way, so a peer pinned by an operator's certificate file and the same
    peer presenting that certificate on a live mutual-TLS connection hash to the identical pin.

    Parameters
    ----------
    der : bytes
        DER-encoded certificate bytes, as presented by the peer on the live connection.

    Returns
    -------
    str
        Pin formatted as ``sha256:<hex>``.

    Raises
    ------
    HubTLSConfigError
        If the bytes are empty or cannot be parsed as a certificate.
    """
    if not der:
        raise HubTLSConfigError("no peer certificate presented")
    return "sha256:" + sha256(_canonical_der(der)).hexdigest()


class _ExtraInfoTransport(Protocol):
    """Transport surface needed to inspect the live TLS object."""

    def get_extra_info(self, name: str, default: object = None) -> object: ...


class _PeerCertificate(Protocol):
    """TLS object surface that exposes the peer certificate bytes."""

    def getpeercert(self, binary_form: bool = False) -> object: ...


def pin_trust_client_context() -> ssl.SSLContext:
    """Build a client TLS context for certificate-pin trust.

    The context skips hostname checks and CA verification because the caller is
    explicitly pinning a self-signed or private-CA peer: trust is established by
    hashing the live peer certificate immediately after the handshake and
    comparing it against an operator-supplied ``sha256:<hex>`` pin (see
    :func:`live_peer_certificate_pin`), not by chain validation. Callers MUST
    perform that comparison before trusting any application frame.

    Returns
    -------
    ssl.SSLContext
        Client context suitable for a pin-checked ``wss://`` connection.
    """
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def live_peer_certificate_pin(transport: _ExtraInfoTransport) -> str:
    """Return the SHA-256 pin of a live connection's peer certificate.

    Parameters
    ----------
    transport : _ExtraInfoTransport
        The connection transport (``asyncio`` transport of an established
        websocket) whose ``ssl_object`` extra info exposes the peer certificate.

    Returns
    -------
    str
        Pin formatted as ``sha256:<hex>``, canonicalised identically to
        :func:`certificate_sha256_pin`, so a file pin and a live pin of the same
        certificate compare equal.

    Raises
    ------
    HubTLSConfigError
        If the connection is not TLS, the peer presented no certificate, or the
        presented bytes cannot be parsed as a certificate.
    """
    ssl_object = transport.get_extra_info("ssl_object")
    if ssl_object is None:
        raise HubTLSConfigError("peer connection is not TLS; no certificate pin can be checked")
    certificate = cast(_PeerCertificate, ssl_object)
    der = certificate.getpeercert(binary_form=True)
    if not isinstance(der, bytes):
        raise HubTLSConfigError("peer did not present a certificate")
    try:
        return certificate_sha256_pin_from_der(der)
    except HubTLSConfigError as exc:
        msg = f"peer certificate cannot be pinned: {exc}"
        raise HubTLSConfigError(msg) from exc


def build_server_ssl_context(
    *,
    certfile: str | Path | None,
    keyfile: str | Path | None,
    client_ca_file: str | Path | None = None,
    client_ca_data: bytes | None = None,
) -> ssl.SSLContext | None:
    """Build a server-side SSL context for native WSS.

    Parameters
    ----------
    certfile : str | Path | None
        PEM certificate chain file passed to ``SSLContext.load_cert_chain``.
    keyfile : str | Path | None
        PEM private-key file paired with ``certfile``.
    client_ca_file : str | Path | None, default=None
        CA bundle used to request and verify optional client certificates.
        Ordinary clients may still connect without one; multi-hub handlers
        independently require a certificate through their serving policy.
    client_ca_data : bytes | None, default=None
        Already-captured PEM CA data. Mutually exclusive with
        ``client_ca_file``; avoids reopening a validated operator path.

    Returns
    -------
    ssl.SSLContext | None
        A TLS server context when both paths are supplied, otherwise ``None``
        when TLS is disabled.

    Raises
    ------
    HubTLSConfigError
        If only one server path is supplied, a client CA is configured without
        native TLS, or certificate material cannot be loaded.
    """
    if client_ca_file is not None and client_ca_data is not None:
        raise HubTLSConfigError("mTLS client CA path and captured data are mutually exclusive")
    if certfile is None and keyfile is None and client_ca_file is None and client_ca_data is None:
        return None
    if certfile is None or keyfile is None:
        raise HubTLSConfigError("native WSS requires both --tls-certfile and --tls-keyfile")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        context.load_cert_chain(certfile=str(certfile), keyfile=str(keyfile))
    except (OSError, ssl.SSLError) as exc:
        raise HubTLSConfigError(f"could not load hub TLS certificate chain: {exc}") from exc
    if client_ca_file is not None or client_ca_data is not None:
        context.verify_mode = ssl.CERT_OPTIONAL
        try:
            if client_ca_data is not None:
                context.load_verify_locations(cadata=client_ca_data.decode("ascii"))
            else:
                context.load_verify_locations(cafile=str(client_ca_file))
        except (OSError, ssl.SSLError, UnicodeDecodeError) as exc:
            raise HubTLSConfigError(f"could not load mTLS client CA bundle: {exc}") from exc
    return context


def build_mutual_tls_server_ssl_context(
    *,
    certfile: str | Path | None,
    keyfile: str | Path | None,
    client_ca_file: str | Path | None,
) -> ssl.SSLContext:
    """Build a server-side SSL context requiring client certificates.

    Parameters
    ----------
    certfile : str | Path | None
        PEM certificate chain file for the hub.
    keyfile : str | Path | None
        PEM private-key file paired with ``certfile``.
    client_ca_file : str | Path | None
        CA bundle used to verify client certificates.

    Returns
    -------
    ssl.SSLContext
        TLS server context with ``CERT_REQUIRED`` client verification.

    Raises
    ------
    HubTLSConfigError
        If certificate material or the client CA cannot be loaded.
    """
    if client_ca_file is None:
        raise HubTLSConfigError("mutual TLS requires --mtls-client-ca-file")
    if certfile is None or keyfile is None:
        raise HubTLSConfigError("mutual TLS requires --tls-certfile and --tls-keyfile")
    context = build_server_ssl_context(
        certfile=certfile,
        keyfile=keyfile,
        client_ca_file=client_ca_file,
    )
    if context is None:  # pragma: no cover
        raise HubTLSConfigError("mutual TLS requires --tls-certfile and --tls-keyfile")
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = False
    return context
