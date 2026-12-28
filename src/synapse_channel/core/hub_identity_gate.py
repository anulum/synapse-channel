# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — admit a socket only when it proves the identity it registers as
"""Connection-identity admission gate for the routing hub.

:class:`HubIdentityGate` runs one check at the moment a socket first binds a name,
in one of two postures:

- **Operator-managed binding** (``--require-identity-binding``): the registering
  frame must carry a valid identity signature verified against the operator's
  identity trust bundle (:mod:`synapse_channel.core.identity_binding`). A socket
  that cannot prove its identity is refused and closed, fail-closed. Unchanged.
- **Trust-on-first-use** (the default loopback posture): no operator input at
  all. A registration signed with the auto-provisioned machine key
  (:mod:`synapse_channel.machine_identity`) that also presents its public half
  is verified self-contained; on the first valid proof the hub *pins* the name
  to that key (:mod:`synapse_channel.core.identity_pins`). From then on the
  name binds only to a frame proving possession of the pinned key — a missing
  signature or a different key is refused with an actionable error. Names that
  never sign stay unpinned and keep classic first-come semantics, so a
  pre-TOFU client is never locked out. With ``--require-identity-proof``
  such a name is refused instead, so every admitted socket proved a key.

The gate resolves the connection credential to the claimed audit subject before
the hub trusts that subject for the ``-rx`` mailbox gate or a role claim. It
carries no back-reference to the hub: like
:class:`~synapse_channel.core.hub_frame_gates.HubFrameGates` it takes the hub's
per-socket send and system-message factory as injected callbacks, and its
denials are logged through a logger named ``synapse.hub`` so their records stay
under the hub's log namespace.
"""

from __future__ import annotations

import base64
import binascii
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import Any

from synapse_channel.core.frame_signing import KeySource
from synapse_channel.core.identity_binding import (
    DEFAULT_IDENTITY_REPLAY_CAPACITY,
    verify_registration,
)
from synapse_channel.core.identity_pins import IdentityPin, IdentityPinStore
from synapse_channel.core.message_auth import (
    DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS,
    EventSignatureKey,
    EventSignatureTrustBundle,
    MessageReplayCache,
    SignedEventVerificationResult,
    verify_event_signature,
)
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.release_sidecar import is_release_sidecar, release_owner
from synapse_channel.core.terminal_text import (
    shell_command_arg,
    shell_long_option,
    terminal_text,
)

logger = logging.getLogger("synapse.hub")

IDENTITY_BINDING_CLOSE_CODE = 4013
"""WebSocket close code for a socket refused because it did not prove its identity."""

IDENTITY_PROOF_REQUIRED = "identity_proof_required"
"""Refusal for an unpinned registration without a proof when the hub requires one."""

DEFAULT_PINNED_IDENTITY_REPLAY_CAPACITY = 512
"""Per-subject replay-cache capacity for registrations of pinned identities.

A legitimate owner retrying a name conflict (4009) every 50 ms can submit up to
200 signed registrations inside one 10-second freshness window; 512 keeps honest
reconnect and retry bursts well below capacity while isolating pinned subjects
from unpinned first-use floods and keeping per-subject replay state bounded.
"""

_ED25519_RAW_PUBLIC_KEY_BYTES = 32
_MAX_REPORTED_KEY_ID_CHARS = 64


def _presented_key_id(signature: Mapping[str, Any]) -> str:
    """Return the non-blank ``key_id`` from a registration ``signature``, or ``""``."""
    raw = signature.get("key_id")
    if not isinstance(raw, str) or not raw.strip():
        return ""
    return raw


def _safe_key_id_token(raw: str) -> str:
    r"""Render an untrusted key id as one bounded, whitespace-free, terminal-safe token.

    A literal backslash is doubled first, so the rendering is one-to-one: the
    text ``\x20`` never reads as an escaped space. Control characters and
    bidi/format code points are then escaped by
    :func:`~synapse_channel.core.terminal_text.terminal_text`; remaining
    whitespace (including ASCII spaces and Unicode line separators) is escaped
    so structured ``key=value`` hub logs cannot be split or spoofed.
    """
    sample = raw[: _MAX_REPORTED_KEY_ID_CHARS + 1].replace("\\", "\\\\")
    escaped = "".join(
        f"\\x{ord(ch):02x}"
        if ch.isspace() and ord(ch) <= 0xFF
        else (f"\\u{ord(ch):04x}" if ch.isspace() else ch)
        for ch in terminal_text(sample)
    )
    if len(escaped) > _MAX_REPORTED_KEY_ID_CHARS:
        return f"{escaped[:_MAX_REPORTED_KEY_ID_CHARS]}..."
    return escaped


def _bundle_for_connection(
    bundle: EventSignatureTrustBundle, sender: str
) -> EventSignatureTrustBundle:
    """Return the bundle that judges ``sender`` while the signature stays its own.

    A seat uses the operator bundle unchanged. A release sidecar keeps the
    signed connection name. Keys enrolled for its owner also admit that
    connection. Keys that do not name the owner lose the sidecar name, so a
    key enrolled only for the sidecar does not admit it.
    """
    owner = release_owner(sender) if is_release_sidecar(sender) else None
    if owner is None:
        return bundle
    keys = {
        key_id: replace(
            key,
            senders=(key.senders | {sender}) if owner in key.senders else (key.senders - {sender}),
        )
        for key_id, key in bundle.keys.items()
    }
    return EventSignatureTrustBundle(keys=keys, replay_cache=bundle.replay_cache)


def _came_too_late(
    result: SignedEventVerificationResult,
    bundle: EventSignatureTrustBundle,
    signature: dict[str, Any],
    *,
    now: float,
) -> bool:
    """Return whether the right key signed too long ago, and has not itself expired.

    Only then does it help to sign in again. A key that has reached its end needs an
    operator.
    """
    if result is not SignedEventVerificationResult.EXPIRED:
        return False
    ends_at = bundle.keys[str(signature["key_id"])].expires_at
    return ends_at is None or ends_at >= now


class HubIdentityGate:
    """Admit a socket only when it proves the identity it registers as.

    Parameters
    ----------
    require_identity_binding : bool
        When ``True``, a socket's first (name-binding) frame must carry a valid
        identity signature against the operator trust bundle or the socket is
        refused and closed; the trust-on-first-use posture is skipped entirely.
        When ``False`` the gate runs trust-on-first-use against ``pin_store``.
    identity_trust_bundle : EventSignatureTrustBundle | None
        Operator-managed identity keys (separate material from federation and
        signed-event trust). With binding required but no bundle configured the gate
        fails closed — it can verify nobody, so it admits nobody.
    send_json : Callable[[Any, dict[str, Any]], Awaitable[None]]
        The hub's per-socket send (``hub.send_json``), used to deliver the denial.
    system : Callable[..., dict[str, Any]]
        The hub's system-message factory (``hub.system``), used to stamp the denial
        with the hub id.
    pin_store : IdentityPinStore | None, default=None
        The durable name→key pin table for the trust-on-first-use posture.
        ``None`` disables that posture, leaving the binding-off gate a pure
        pass-through (the pre-TOFU behaviour).
    clock : Callable[[], float], default=time.time
        Wall-clock source for signature freshness; defaults to :func:`time.time`
        (the signed-registration timestamp is wall-clock, not the hub's monotonic
        uptime clock).
    require_identity_proof : Callable[[], bool], default=lambda: False
        Whether the trust-on-first-use posture refuses an unpinned name that
        presents no proof, read at each registration; off by default.
    first_pinned : Callable[[str, Any], None], default=lambda name, websocket: None
        Told each name that gets its first pin, with the connection that proved the key,
        before anything else can run: a claim on the name that was admitted without a
        proof and still waits must not get it any more, and neither may a release
        connection go on whose proof nobody could judge. It must not wait.
    belongs_to_another : Callable[[str, dict[str, Any], Any], bool], default=lambda *claim: False
        Whether the registry refuses this claim because another client has the name,
        asked with the name, the frame and the connection. Such a claim gets no pin.
    """

    def __init__(
        self,
        *,
        require_identity_binding: bool,
        identity_trust_bundle: EventSignatureTrustBundle | None,
        send_json: Callable[[Any, dict[str, Any]], Awaitable[None]],
        system: Callable[..., dict[str, Any]],
        pin_store: IdentityPinStore | None = None,
        clock: Callable[[], float] = time.time,
        require_identity_proof: Callable[[], bool] = lambda: False,
        first_pinned: Callable[[str, Any], None] = lambda name, websocket: None,
        belongs_to_another: Callable[[str, dict[str, Any], Any], bool] = lambda *claim: False,
    ) -> None:
        self._first_pinned = first_pinned
        self._belongs_to_another = belongs_to_another
        self._require_identity_binding = require_identity_binding
        self._require_identity_proof = require_identity_proof
        self._identity_trust_bundle = identity_trust_bundle
        self._send_json = send_json
        self._system = system
        self._pin_store = pin_store
        self._clock = clock
        self._tofu_replay = MessageReplayCache(
            window_seconds=DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS,
            max_entries=DEFAULT_IDENTITY_REPLAY_CAPACITY,
        )
        self._pinned_replay: dict[str, tuple[MessageReplayCache, float]] = {}
        self._crypto_warning_logged = False

    def replace_trust_bundle(self, bundle: EventSignatureTrustBundle | None) -> None:
        """Verify later registrations against ``bundle`` (after an online enrolment)."""
        self._identity_trust_bundle = bundle

    def _warn_crypto_missing(self) -> None:
        """Log — once per gate — that trust-on-first-use is disabled.

        Without the optional ``cryptography`` package the gate can verify no
        proof, so no new pin is recorded and an unpinned name passes unverified.
        One warning names the remedy; repeating it per frame would drown the hub
        log. Pinned names are refused instead (:meth:`_refuse_pin_unverifiable`).
        """
        if self._crypto_warning_logged:
            return
        self._crypto_warning_logged = True
        logger.warning(
            "trust-on-first-use identity pinning is disabled: the optional "
            "cryptography package is not installed (pip install "
            "synapse-channel[encryption]); signed registrations of unpinned names "
            "are admitted unverified and pinned names are refused"
        )

    async def verify_identity(self, sender: str, data: dict[str, Any], websocket: Any) -> bool:
        """Verify a first frame's identity proof; refuse and close on failure.

        With operator binding required, the frame must prove ``sender`` against
        the trust bundle — missing signature, unknown or revoked key, sender
        mismatch, expiry, replay, or a required-but-absent bundle all refuse.
        With binding off, the trust-on-first-use posture applies (see the class
        docstring): a pinned name must prove its pinned key; an unpinned name
        that presents a valid self-contained proof is pinned; an unpinned,
        unsigned name passes unchanged unless the hub requires an identity proof,
        and so does every name when no pin store is configured. Every refusal
        sends an error naming the
        reason and closes the socket (:data:`IDENTITY_BINDING_CLOSE_CODE`), and
        returns ``False`` so the hub stops routing before the name is bound.
        """
        if is_release_sidecar(sender) and release_owner(sender) is None:
            await self._refuse(
                websocket,
                sender,
                message="release sidecar name is not a seat",
                reason="reserved suffix",
                verification_result="reserved suffix",
            )
            return False
        if self._require_identity_binding:
            return await self._verify_against_bundle(sender, data, websocket)
        if self._pin_store is None:
            return await self._admit_unproven(sender, websocket)
        return await self._verify_first_use(self._pin_store, sender, data, websocket)

    @property
    def trust_bundle(self) -> EventSignatureTrustBundle | None:
        """The identity trust bundle registrations are verified against now."""
        return self._identity_trust_bundle

    def proven_key(self, sender: str, data: dict[str, Any]) -> tuple[str, KeySource] | None:
        """Return the key a registration that :meth:`verify_identity` admitted proved.

        Call it only after ``verify_identity`` returned ``True`` for the same
        frame. With operator binding the signing key is a bundle key; in the
        trust-on-first-use posture it is the key now pinned to ``sender``, when
        the frame was signed with it. An unsigned admission proved nothing.

        Parameters
        ----------
        sender : str
            Registered sender; a release sidecar proves its owner's key.
        data : dict[str, Any]
            Admitted registration frame carrying the signature.

        Returns
        -------
        tuple[str, KeySource] | None
            The key identifier and where it is looked up, or ``None``.
        """
        signature = data.get("signature")
        key_id = signature.get("key_id") if isinstance(signature, dict) else None
        if not isinstance(key_id, str) or not key_id:
            return None
        if self._require_identity_binding:
            return key_id, "bundle"
        subject = release_owner(sender) if is_release_sidecar(sender) else sender
        pin = (
            None if self._pin_store is None or subject is None else self._pin_store.pinned(subject)
        )
        if pin is not None and pin.key_id == key_id:
            return key_id, "pin"
        return None

    async def _verify_against_bundle(
        self, sender: str, data: dict[str, Any], websocket: Any
    ) -> bool:
        """Run the operator-bundle posture: prove ``sender`` or be refused.

        A release sidecar is still signed as its connection name. The bundle is
        judged for that connection's owner: a key enrolled for the owner also
        admits the sidecar, and a key enrolled only for the sidecar name does not.
        """
        bundle = self._identity_trust_bundle
        if bundle is None:
            result = SignedEventVerificationResult.UNKNOWN_KEY
        else:
            now = self._clock()
            result = verify_registration(
                data,
                trust_bundle=_bundle_for_connection(bundle, sender),
                now=now,
                required_sender=sender,
            )
            signature: dict[str, Any] = data.get("signature") or {}
            if _came_too_late(result, bundle, signature, now=now):
                await self._refuse_expired_proof(
                    sender, signature, websocket, now=now, limits=bundle.replay_cache
                )
                return False
        if result is SignedEventVerificationResult.VALID:
            return True
        logger.warning("identity binding denied for %s: %s", sender, result.value)
        await self._refuse(
            websocket,
            sender,
            message=f"identity binding failed: {result.value}",
            reason="identity binding failed",
            verification_result=result.value,
        )
        return False

    async def _verify_first_use(
        self, pin_store: IdentityPinStore, sender: str, data: dict[str, Any], websocket: Any
    ) -> bool:
        """Run the trust-on-first-use posture against the pin store.

        The decision table, in order:

        - name pinned, frame proves the pinned key → admit;
        - name pinned, signature missing or proving anything else → refuse
          (the squatter path — omitting the signature must not bypass the pin);
        - either way, a signature read outside its time window → refuse this
          attempt only, so that the client signs in again;
        - name unpinned, frame carries a signature AND its public key, and the
          self-contained proof verifies → pin and admit (first use);
        - the same, but the name belongs to another client → no pin; the
          registry refuses the claim, and a refused claim takes nothing;
        - name unpinned, a presented proof FAILS → refuse (a broken proof is
          never admitted, and never pins);
        - name unpinned, no complete proof presented → admit unchanged (the
          pre-TOFU client, or a key provisioned for a different hub posture),
          or refuse when the hub requires an identity proof.

        A hub whose environment lacks the optional ``cryptography`` package
        cannot verify any proof. For an unpinned name the posture degrades to
        a pass-through with a once-per-gate warning rather than refusing (which
        would brick every signing client) or crashing the frame handler; a hub
        that requires an identity proof refuses it, since nothing was proven. A
        pinned name is refused: its pin was recorded while verification worked,
        so admitting it unverified would let any client take the name. The
        refusal names the missing package as the remedy.
        """
        # A sidecar is judged against its owner's pin. A pin stored under the
        # sidecar's own name is ignored, and this path never creates one.
        subject = release_owner(sender) if is_release_sidecar(sender) else sender
        assert subject is not None
        now = float(self._clock())
        pin = pin_store.pinned(subject)
        if pin is not None:
            return await self._verify_pinned(
                pin_store, pin, subject, sender, data, websocket, now=now
            )
        presented_key = str(data.get("identity_public_key") or "")
        signature = data.get("signature")
        if not isinstance(signature, dict) or not presented_key:
            return await self._admit_unproven(sender, websocket)
        key_id = str(signature.get("key_id") or "")
        try:
            result = self._verify_self_contained(
                sender,
                data,
                key_id,
                presented_key,
                replay_cache=self._tofu_replay,
                now=now,
            )
        except ImportError:
            self._warn_crypto_missing()
            return await self._admit_unproven(sender, websocket)
        if result is SignedEventVerificationResult.EXPIRED:
            await self._refuse_expired_proof(
                sender, signature, websocket, now=now, limits=self._tofu_replay
            )
            return False
        if result is not SignedEventVerificationResult.VALID:
            logger.warning("identity first-use proof failed for %s: %s", sender, result.value)
            await self._refuse(
                websocket,
                sender,
                message=f"identity signature invalid: {result.value}",
                reason="identity binding failed",
                verification_result=result.value,
            )
            return False
        if is_release_sidecar(sender) or self._belongs_to_another(sender, data, websocket):
            return True
        pin_store.pin(sender, key_id=key_id, public_key=presented_key, now=now)
        self._first_pinned(sender, websocket)
        self._record_first_use_in_pinned_replay(subject, sender, key_id, data, now=now)
        return True

    async def _verify_pinned(
        self,
        pin_store: IdentityPinStore,
        pin: IdentityPin,
        subject: str,
        sender: str,
        data: dict[str, Any],
        websocket: Any,
        *,
        now: float,
    ) -> bool:
        """Verify a registration against ``subject``'s existing TOFU pin."""
        signature = data.get("signature")
        if not isinstance(signature, dict):
            await self._refuse_pin_mismatch(
                pin_store, subject, websocket, detail="signature missing"
            )
            return False
        replay_cache = self._pinned_replay_cache(subject, now=now)
        try:
            result = self._verify_self_contained(
                sender,
                data,
                pin.key_id,
                pin.public_key,
                replay_cache=replay_cache,
                now=now,
            )
        except ImportError:
            await self._refuse_pin_unverifiable(subject, pin.key_id, websocket)
            return False
        if result is SignedEventVerificationResult.VALID:
            self._touch_pinned_replay(subject, signed_at=float(signature["signed_at"]))
            return True
        if result is SignedEventVerificationResult.EXPIRED:
            await self._refuse_expired_proof(
                sender, signature, websocket, now=now, limits=replay_cache
            )
            return False
        await self._refuse_pin_mismatch(
            pin_store,
            subject,
            websocket,
            detail=result.value,
            presented_key_id=_presented_key_id(signature),
        )
        return False

    def _pinned_replay_cache(self, subject: str, *, now: float) -> MessageReplayCache:
        """Return the per-subject replay cache isolating pinned ``subject`` from floods."""
        self._prune_expired_pinned_replays(now)
        entry = self._pinned_replay.get(subject)
        if entry is not None:
            return entry[0]
        cache = MessageReplayCache(
            window_seconds=DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS,
            max_entries=DEFAULT_PINNED_IDENTITY_REPLAY_CAPACITY,
        )
        self._pinned_replay[subject] = (cache, now + cache.window_seconds)
        return cache

    def _touch_pinned_replay(self, subject: str, *, signed_at: float) -> None:
        """Extend the lossless expiry watermark for ``subject``'s replay cache."""
        cache, prev_expiry = self._pinned_replay[subject]
        expiry = signed_at + cache.window_seconds
        if expiry > prev_expiry:
            self._pinned_replay[subject] = (cache, expiry)

    def _record_first_use_in_pinned_replay(
        self, subject: str, sender: str, key_id: str, data: dict[str, Any], *, now: float
    ) -> None:
        """Record an admitted first-use nonce under the newly pinned subject."""
        signature = data["signature"]
        signed_at = float(signature["signed_at"])
        cache = self._pinned_replay_cache(subject, now=now)
        cache.admit(
            key_id,
            sender,
            str(signature["nonce"]),
            int(signature["sequence"]),
            timestamp=signed_at,
            now=now,
        )
        self._touch_pinned_replay(subject, signed_at=signed_at)

    def _prune_expired_pinned_replays(self, now: float) -> None:
        """Reclaim per-subject caches whose recorded nonces have all aged past the window."""
        if len(self._pinned_replay) <= DEFAULT_IDENTITY_REPLAY_CAPACITY:
            return
        expired = [
            subject
            for subject, (_cache, expires_after) in self._pinned_replay.items()
            if now > expires_after
        ]
        for subject in expired:
            del self._pinned_replay[subject]

    def _verify_self_contained(
        self,
        sender: str,
        data: dict[str, Any],
        key_id: str,
        public_key: str,
        *,
        replay_cache: MessageReplayCache,
        now: float,
    ) -> SignedEventVerificationResult:
        """Verify the frame against exactly one expected key.

        Builds a single-key ephemeral bundle around ``replay_cache``, so freshness,
        replay, and sender binding come from the same primitives the operator-bundle
        posture uses — no parallel crypto path.
        """
        try:
            raw = base64.b64decode(public_key, validate=True)
        except (ValueError, binascii.Error):
            return SignedEventVerificationResult.UNKNOWN_KEY
        if len(raw) != _ED25519_RAW_PUBLIC_KEY_BYTES or not key_id:
            return SignedEventVerificationResult.UNKNOWN_KEY
        bundle = EventSignatureTrustBundle(
            keys={
                key_id: EventSignatureKey(
                    key_id=key_id, public_key=raw, senders=frozenset({sender})
                )
            },
            replay_cache=replay_cache,
        )
        return verify_event_signature(data, trust_bundle=bundle, now=now, required_sender=sender)

    async def _refuse_pin_mismatch(
        self,
        pin_store: IdentityPinStore,
        sender: str,
        websocket: Any,
        *,
        detail: str,
        presented_key_id: str = "",
    ) -> None:
        """Refuse a claim on a pinned name with the actionable recovery path."""
        pin = pin_store.pinned(sender)
        pinned_key_id = pin.key_id if pin is not None else "unknown"
        presented_token = _safe_key_id_token(presented_key_id) if presented_key_id else ""
        key_mismatch = bool(presented_key_id) and presented_key_id != pinned_key_id
        store_hint = (
            f" after inspecting {pin_store.path}"
            if pin_store.path is not None
            else " after inspecting the in-memory pin through the hub operator"
        )
        reclaim_command = (
            "synapse identity reclaim "
            f"{shell_long_option('--operator', 'OPERATOR_IDENTITY')} "
            f"{shell_long_option('--expected-key-id', pinned_key_id)} "
            f"{shell_long_option('--reason', 'REASON')} -- {shell_command_arg(sender)}"
        )
        logger.warning(
            "identity pin refused name=%s pinned_key=%s presented_key=%s detail=%s",
            sender,
            pinned_key_id,
            presented_token or "none",
            detail,
        )
        if key_mismatch:
            key_clause = f"is pinned to key {pinned_key_id}, not presented key {presented_token}"
            action_clause = (
                "Check whether XDG_DATA_HOME selects another machine key, "
                "connect from the machine holding that key"
            )
        else:
            key_clause = f"is pinned to key {pinned_key_id}"
            action_clause = "Connect from the machine holding that key"
        await self._refuse(
            websocket,
            sender,
            message=(
                f"identity pin: name {sender!r} {key_clause} ({detail}). "
                f"{action_clause}, or ask an identity-pin-reclaim ACL operator to run "
                f"{reclaim_command}{store_hint}; the hub needs --db for the mandatory audit."
            ),
            reason="identity pin mismatch",
            verification_result=detail,
        )

    async def _refuse_expired_proof(
        self,
        sender: str,
        signature: dict[str, Any],
        websocket: Any,
        *,
        now: float,
        limits: MessageReplayCache,
    ) -> None:
        """Refuse a proof read outside its time window, without calling its key foreign.

        A hub or client that stood still delivers a signature too late although the
        key is the right one. A client that reads ``identity`` in the close reason
        stops for good, so this reason does not contain the word and the client
        signs in again. Nothing is admitted or pinned here.
        """
        age = now - float(signature["signed_at"])
        logger.warning(
            "registration signature expired name=%s key=%s age_seconds=%.1f",
            sender,
            _safe_key_id_token(str(signature.get("key_id") or "")),
            age,
        )
        await self._refuse(
            websocket,
            sender,
            message=(
                f"registration signature expired: {sender!r} signed it {abs(age):.1f} seconds "
                f"{'before' if age >= 0 else 'after'} the time of this hub, and the hub accepts "
                f"at most {limits.window_seconds:g} before and {limits.future_skew_seconds:g} "
                "after. The key is not refused: connect again. If this repeats, compare the "
                "clocks of both machines."
            ),
            reason="registration signature expired",
            verification_result=SignedEventVerificationResult.EXPIRED.value,
        )

    async def _admit_unproven(self, sender: str, websocket: Any) -> bool:
        """Admit a registration that proved no key, unless the hub requires a proof."""
        if not self._require_identity_proof():
            return True
        logger.warning("identity proof required but not presented by %s", sender)
        await self._refuse(
            websocket,
            sender,
            message=(
                f"identity proof required: this hub admits {sender!r} only with a "
                "registration signed by its identity key that also carries the public "
                "key. Current synapse clients do this with the machine identity."
            ),
            reason="identity proof required",
            verification_result=IDENTITY_PROOF_REQUIRED,
        )
        return False

    async def _refuse_pin_unverifiable(self, sender: str, key_id: str, websocket: Any) -> None:
        """Refuse a pinned name this hub cannot verify because ``cryptography`` is gone."""
        logger.warning(
            "identity pin refused name=%s pinned_key=%s detail=cryptography unavailable",
            sender,
            key_id,
        )
        await self._refuse(
            websocket,
            sender,
            message=(
                f"identity pin: name {sender!r} is pinned to key {key_id}, but this hub "
                "cannot verify it because the optional cryptography package is not "
                "installed. Restore it (pip install synapse-channel[encryption]) and "
                "restart the hub; the pin is unchanged."
            ),
            reason="identity pin unverifiable",
            verification_result="cryptography_unavailable",
        )

    async def _refuse(
        self,
        websocket: Any,
        sender: str,
        *,
        message: str,
        reason: str,
        verification_result: str,
    ) -> None:
        """Send the denial frame and close the socket with the identity code."""
        await self._send_json(
            websocket,
            self._system(
                message,
                msg_type=MessageType.ERROR,
                target=sender,
                verification_result=verification_result,
            ),
        )
        await websocket.close(code=IDENTITY_BINDING_CLOSE_CODE, reason=reason)
