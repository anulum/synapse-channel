# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — deny-by-default authorisation for a cross-host multi-hub pull
"""Deny-by-default authorisation for a cross-host multi-hub event-log pull.

The transport (:mod:`synapse_channel.core.multihub_transport`) can follow a peer hub over a
real connection, but a follower must only pull from a peer an operator has explicitly granted.
This module composes the existing trust primitives into one decision for that case, joining the
federation policy (:class:`~synapse_channel.core.federation.FederationBundle`) with mutual-TLS
peer verification (:meth:`~synapse_channel.core.tls.MTLSPeerTrustBundle.verify_peer_certificate`)
through the composition law :func:`~synapse_channel.core.federation.compose_cross_domain` — a
pull is permitted only when *every* layer permits it, and federation never widens a check.

The result is deny-by-default and fail-closed: an unknown, revoked, or expired peering, a
namespace the peering does not grant, a certificate whose pin is not accepted, or a certificate
file that cannot even be loaded all refuse the pull. :func:`peer_authoriser` binds a credential
into the zero-argument gate the transport calls before each fetch, sampling the clock per call
so a peering's expiry and revocation are re-evaluated on every poll rather than once at
start-up. The module is pure of the network: it verifies an operator-pinned peer certificate
file and policy, leaving the live connection to the transport.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from synapse_channel.core.federation import (
    AUTHORISED,
    FederationBundle,
    FederationDecision,
    ScopeGrant,
    compose_cross_domain,
)
from synapse_channel.core.tls import (
    HubTLSConfigError,
    MTLSPeerTrustBundle,
    MTLSVerificationResult,
    certificate_sha256_pin,
)

SIGNATURE_UNVERIFIED = "signature_unverified"
"""Refusal reason when an event-signature check is required but not satisfied."""

ACL_DENIED = "acl_denied"
"""Refusal reason when the local ACL denies the mapped scope."""

_PEER_PRINCIPAL_DOMAIN = b"synapse-channel:multihub-peer-principal:v1\x00"


@dataclass(frozen=True)
class MultiHubPeerCredential:
    """The operator-pinned identity a peer hub is followed under.

    Attributes
    ----------
    domain_id : str
        The peer's trust-domain id, looked up in both the federation and mTLS bundles.
    namespace : str
        The local namespace whose log is being pulled; the peering must grant it.
    signing_key_id : str
        The peer's event-signing key id, which both bundles must accept.
    certfile : str | Path
        The peer hub's pinned PEM/DER certificate file, hashed to the pin the bundles check.
    """

    domain_id: str
    namespace: str
    signing_key_id: str
    certfile: str | Path


@dataclass(frozen=True)
class MultiHubAuthorisation:
    """The composed outcome of authorising a multi-hub pull from a peer.

    Attributes
    ----------
    allowed : bool
        Whether every layer permits the pull.
    reason : str
        :data:`~synapse_channel.core.federation.AUTHORISED` on success, otherwise the first
        refusing layer's reason (a federation deny reason, an mTLS result, or a local one).
    scope : tuple[ScopeGrant, ...], default=field(default_factory=tuple)
        The bounded local scope the peering maps for the namespace when allowed; empty on a deny.
    principal : str, default=""
        Opaque, stable identity derived from the federation trust domain after the live certificate
        passes that domain's mutual-TLS policy. Empty on a deny. Security decisions that need peer
        distinctness MUST use this value rather than a sender or operator label.
    """

    allowed: bool
    reason: str
    scope: tuple[ScopeGrant, ...] = field(default_factory=tuple)
    principal: str = ""


def verified_peer_principal(*, domain_id: str) -> str:
    """Return an opaque principal bound to the peer's verified trust material.

    The live certificate must first satisfy the domain's pinned mutual-TLS policy but is not itself
    the stable identity, so certificate rotation cannot manufacture a second approver. The grant's
    signing-key id is also excluded because relay frames do not yet prove possession of that key;
    rotating it within one domain cannot manufacture quorum either. Audit records receive only a
    domain-separated SHA-256 fingerprint, never the configured domain id.
    """
    digest = hashlib.sha256()
    digest.update(_PEER_PRINCIPAL_DOMAIN)
    encoded = domain_id.encode("utf-8")
    digest.update(len(encoded).to_bytes(4, "big"))
    digest.update(encoded)
    return f"federation-peer:{digest.hexdigest()}"


def authorise_multihub_pull(
    *,
    federation: FederationBundle,
    mtls: MTLSPeerTrustBundle,
    credential: MultiHubPeerCredential,
    now: float,
    signature_ok: bool = True,
    acl_ok: bool = True,
) -> MultiHubAuthorisation:
    """Authorise a multi-hub pull from a peer by composing every trust layer.

    The certificate file is hashed to a pin once; an unloadable file fails closed before any
    policy is consulted. The federation policy and mutual-TLS verification then run, and
    :func:`~synapse_channel.core.federation.compose_cross_domain` permits the pull only when
    both — and the optional event-signature and ACL checks — allow it.

    Parameters
    ----------
    federation : FederationBundle
        The operator's peered-domain policy.
    mtls : MTLSPeerTrustBundle
        The operator's mutual-TLS peer trust bundle.
    credential : MultiHubPeerCredential
        The pinned peer identity being verified.
    now : float
        Current UNIX epoch time used to evaluate peering expiry.
    signature_ok : bool, default=True
        Whether an event-signature check is satisfied. Defaults to ``True``; the
        connection-establishment gate does not require per-event signing, but a caller may
        tighten it.
    acl_ok : bool, default=True
        Whether the local ACL permits the mapped scope. Defaults to ``True``.

    Returns
    -------
    MultiHubAuthorisation
        The composed decision; ``allowed`` is ``True`` only when every layer permits the pull.
    """
    try:
        pin = certificate_sha256_pin(credential.certfile)
    except HubTLSConfigError:
        return MultiHubAuthorisation(
            allowed=False, reason=MTLSVerificationResult.MISSING_CERTIFICATE.value
        )

    return authorise_multihub_peer(
        federation=federation,
        mtls=mtls,
        certificate_pin=pin,
        domain_id=credential.domain_id,
        namespace=credential.namespace,
        signing_key_id=credential.signing_key_id,
        now=now,
        signature_ok=signature_ok,
        acl_ok=acl_ok,
    )


def authorise_multihub_peer(
    *,
    federation: FederationBundle,
    mtls: MTLSPeerTrustBundle,
    certificate_pin: str,
    domain_id: str,
    namespace: str,
    signing_key_id: str,
    now: float,
    signature_ok: bool = True,
    acl_ok: bool = True,
) -> MultiHubAuthorisation:
    """Compose every trust layer for a multi-hub peer whose certificate pin is already known.

    The pin-based core of :func:`authorise_multihub_pull`. The following side computes the pin
    from an operator-pinned certificate file; the serving side computes it from the certificate
    the peer presents on the live mutual-TLS socket. Both then share this composition: the
    federation policy and mutual-TLS pin verification run, and
    :func:`~synapse_channel.core.federation.compose_cross_domain` permits the pull only when
    both — and the optional event-signature and ACL checks — allow it. The reason on a deny is
    the first refusing layer's, in federation-then-mTLS-then-signature-then-ACL order.

    Parameters
    ----------
    federation : FederationBundle
        The operator's peered-domain policy.
    mtls : MTLSPeerTrustBundle
        The operator's mutual-TLS peer trust bundle.
    certificate_pin : str
        The peer certificate's SHA-256 pin in ``sha256:<hex>`` form.
    domain_id : str
        The peer's trust-domain id, looked up in both bundles.
    namespace : str
        The local namespace the pull concerns; the peering must grant it.
    signing_key_id : str
        The peer's event-signing key id, which both bundles must accept.
    now : float
        Current UNIX epoch time used to evaluate peering expiry.
    signature_ok : bool, default=True
        Whether an event-signature check is satisfied. Defaults to ``True``.
    acl_ok : bool, default=True
        Whether the local ACL permits the mapped scope. Defaults to ``True``.

    Returns
    -------
    MultiHubAuthorisation
        The composed decision; ``allowed`` is ``True`` only when every layer permits the pull.
    """
    decision = federation.authorise(
        domain_id,
        namespace=namespace,
        signing_key_id=signing_key_id,
        certificate_pin=certificate_pin,
        now=now,
    )
    mtls_result = mtls.verify_peer_pin(
        domain_id,
        pin=certificate_pin,
        project=namespace,
        signing_key_id=signing_key_id,
    )
    return _composed(
        decision,
        domain_id=domain_id,
        mtls_ok=mtls_result == MTLSVerificationResult.VALID,
        mtls_reason=mtls_result.value,
        signature_ok=signature_ok,
        acl_ok=acl_ok,
    )


def authorise_multihub_identity_peer(
    *,
    federation: FederationBundle,
    domain_id: str,
    namespace: str,
    signing_key_id: str,
    now: float,
    signature_ok: bool = True,
    acl_ok: bool = True,
) -> MultiHubAuthorisation:
    """Compose every trust layer for a peer proven by an operator-granted identity key.

    The serving side calls this instead of :func:`authorise_multihub_peer` when the peer's
    registration on the live connection was verified against the hub's identity trust
    bundle under the identity key its serving grant names. That verified key stands in for
    the mutual-TLS layer, which a TLS-terminating proxy cannot carry. The federation checks
    (:meth:`FederationBundle.authorise_identity_bound`), the event-signature check and the
    ACL still run, and the first refusing layer's reason is returned.

    Parameters
    ----------
    federation : FederationBundle
        The operator's peered-domain policy.
    domain_id : str
        The peer's trust-domain id.
    namespace : str
        The local namespace the request concerns; the peering must grant it.
    signing_key_id : str
        The peer's event-signing key id, which the peering must accept.
    now : float
        Current UNIX epoch time used to evaluate peering expiry.
    signature_ok : bool, default=True
        Whether an event-signature check is satisfied. Defaults to ``True``.
    acl_ok : bool, default=True
        Whether the local ACL permits the mapped scope. Defaults to ``True``.

    Returns
    -------
    MultiHubAuthorisation
        The composed decision; ``allowed`` is ``True`` only when every layer permits it.
    """
    decision = federation.authorise_identity_bound(
        domain_id, namespace=namespace, signing_key_id=signing_key_id, now=now
    )
    return _composed(
        decision,
        domain_id=domain_id,
        mtls_ok=True,
        mtls_reason="",
        signature_ok=signature_ok,
        acl_ok=acl_ok,
    )


def _composed(
    decision: FederationDecision,
    *,
    domain_id: str,
    mtls_ok: bool,
    mtls_reason: str,
    signature_ok: bool,
    acl_ok: bool,
) -> MultiHubAuthorisation:
    """Compose the layers and name the first refusing one, federation first."""
    if compose_cross_domain(decision, mtls_ok=mtls_ok, signature_ok=signature_ok, acl_ok=acl_ok):
        return MultiHubAuthorisation(
            allowed=True,
            reason=AUTHORISED,
            scope=decision.scope,
            principal=verified_peer_principal(
                domain_id=domain_id,
            ),
        )
    if not decision.allowed:
        reason = decision.reason
    elif not mtls_ok:
        reason = mtls_reason
    elif not signature_ok:
        reason = SIGNATURE_UNVERIFIED
    else:
        reason = ACL_DENIED
    return MultiHubAuthorisation(allowed=False, reason=reason)


MultiHubAuthoriser = Callable[[], MultiHubAuthorisation]
"""A zero-argument gate the transport consults before a fetch."""


def peer_authoriser(
    *,
    federation: FederationBundle,
    mtls: MTLSPeerTrustBundle,
    credential: MultiHubPeerCredential,
    clock: Callable[[], float],
    signature_ok: bool = True,
    acl_ok: bool = True,
) -> MultiHubAuthoriser:
    """Bind a credential into the gate the transport calls before each fetch.

    The returned callable samples ``clock`` on every call, so a peering's expiry and revocation
    are re-evaluated on each poll rather than fixed when the follower started.

    Parameters
    ----------
    federation : FederationBundle
        The operator's peered-domain policy.
    mtls : MTLSPeerTrustBundle
        The operator's mutual-TLS peer trust bundle.
    credential : MultiHubPeerCredential
        The pinned peer identity authorised on each call.
    clock : Callable[[], float]
        Returns the current UNIX epoch time; sampled per call.
    signature_ok : bool, default=True
        Forwarded to :func:`authorise_multihub_pull`. Defaults to ``True``.
    acl_ok : bool, default=True
        Forwarded to :func:`authorise_multihub_pull`. Defaults to ``True``.

    Returns
    -------
    MultiHubAuthoriser
        A zero-argument callable returning the current :class:`MultiHubAuthorisation`.
    """

    def authorise() -> MultiHubAuthorisation:
        return authorise_multihub_pull(
            federation=federation,
            mtls=mtls,
            credential=credential,
            now=clock(),
            signature_ok=signature_ok,
            acl_ok=acl_ok,
        )

    return authorise
