# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — self-signed certificates for tests, made without the openssl program
"""Write one-day self-signed certificates for tests that serve or pin TLS.

The certificates carry the extensions of ``openssl req -x509``, so a client may trust
one directly. The library makes them, because Windows has no ``openssl`` program.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
from collections.abc import Sequence
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from synapse_channel.core.tls import certificate_sha256_pin


def write_self_signed(
    directory: Path, common_name: str = "localhost", hosts: Sequence[str] = ()
) -> tuple[Path, Path]:
    """Write a certificate and its owner-only key.

    Parameters
    ----------
    directory : pathlib.Path
        Folder for ``cert.pem`` and ``key.pem``; it is created when it is missing.
    common_name : str, default="localhost"
        Subject of the certificate. ``localhost`` is also named, with ``127.0.0.1``, as
        a subject alternative name.
    hosts : Sequence[str], default=()
        Further host names the certificate is valid for.

    Returns
    -------
    tuple[pathlib.Path, pathlib.Path]
        The certificate and the key, both PEM.
    """
    directory.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = dt.datetime.now(dt.UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(hours=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False
        )
    )
    addresses: list[x509.GeneralName] = [x509.DNSName(host) for host in hosts]
    if common_name == "localhost":
        addresses += [
            x509.DNSName("localhost"),
            x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
        ]
    if addresses:
        builder = builder.add_extension(x509.SubjectAlternativeName(addresses), critical=False)
    certfile = directory / "cert.pem"
    keyfile = directory / "key.pem"
    certfile.write_bytes(
        builder.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)
    )
    keyfile.touch(mode=0o600)
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return certfile, keyfile


def write_peer_certificate(directory: Path, common_name: str = "peer") -> tuple[str, bytes]:
    """Write the certificate of a peer hub and return how a hub recognises it.

    Parameters
    ----------
    directory : pathlib.Path
        Folder for the certificate and its key; it is created when it is missing.
    common_name : str, default="peer"
        Subject of the certificate.

    Returns
    -------
    tuple[str, bytes]
        The SHA-256 pin of the certificate and its DER bytes, as a live connection
        presents them.
    """
    certfile, _ = write_self_signed(directory, common_name)
    certificate = x509.load_pem_x509_certificate(certfile.read_bytes())
    return certificate_sha256_pin(certfile), certificate.public_bytes(serialization.Encoding.DER)
