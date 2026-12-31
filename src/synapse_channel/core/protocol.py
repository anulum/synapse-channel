# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — single source of truth for the on-wire message envelope
"""Wire protocol for Synapse messages.

Every message exchanged between an agent and the hub is a JSON object with a
small, fixed envelope: ``sender``, ``target``, ``type``, ``payload``, and a
``timestamp``. Hub-originated messages additionally carry ``hub_id``. This
module is the one place that constructs those envelopes and names the message
types, so the client, the hub, and any future transport agree on the format.

The builders are pure functions; pass ``now`` to make timestamps deterministic
in tests.
"""

from __future__ import annotations

import fnmatch
import json
import math
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from synapse_channel.core.errors import SynapseError

SENDER_HUB = "SynapseHub"
"""Reserved sender name stamped on every hub-originated message."""

WIRE_PROTOCOL_VERSION = 7
"""The version of the hub's wire protocol.

Advertised in the ``WELCOME`` handshake so a client — including an out-of-tree
consumer that syncs across possibly version-skewed hubs during a rolling upgrade
— can read the peer's wire version on connect rather than infer it from a
separate query. It is **decoupled from the package version on purpose**: a patch
or feature release that leaves the wire shapes unchanged does not bump it, and it
bumps only on a wire vocabulary change, so it is a stable compatibility signal
rather than a release counter. Version ``2`` adds the client→hub ``ACK`` verb and
the deferred delivery receipt it drives; a client gates emitting an ``ACK`` on the
peer advertising version ``2`` or newer (:data:`MIN_ACK_PROTOCOL_VERSION`), so it
never sends the verb to a hub that predates it — and an older hub, never taught the
verb, is never sent it, which is what keeps the addition backward-compatible.

Version-skewed peers remain accepted rather than rejected. Consumers negotiate
to the lowest common version through :func:`negotiate_protocol_version`, warn on
an absent, older, or newer peer version, and gate optional capabilities against
the effective version. The multi-hub network fetcher records that decision and
the follower exposes it per peer; the hub itself does not reject a connection
solely for version skew. Version ``3`` adds session-bound delivery intents,
explicit recipient stages and cancellation; version-two ``ACK`` remains a
transport-only mailbox acknowledgement.
Version ``4`` adds signed, project-scoped local attachment transfers while
version-three delivery sessions remain valid on newer connections.
Version ``5`` adds hub-to-hub message forwarding: a hub forwards a chat or delivery
addressed to ``PROJECT/seat@HUB_ID`` to that peer and relays its answer. The frames
travel only between hubs; agent-facing frames are unchanged.
Version ``6`` adds private recipient-granted attachment metadata and chunk reads between hubs.
Version ``7`` adds the record-only ``native_message_record`` verb.
"""

MIN_ACK_PROTOCOL_VERSION = 2
"""Lowest advertised wire version at which a client may emit an ``ACK``.

The ``ACK`` verb and its deferred delivery receipt arrived at wire version ``2``, so
a client only sends an ``ACK`` when the hub advertises this version or newer — a
fixed capability floor, not the moving :data:`WIRE_PROTOCOL_VERSION`, so a future
hub at a higher version still qualifies while a pre-``2`` hub that never learnt the
verb is never sent it.
"""

MIN_DELIVERY_PROTOCOL_VERSION = 3
"""Lowest negotiated wire version admitted for session-bound delivery intents."""

MIN_ATTACHMENT_PEER_PROTOCOL_VERSION = 6
"""Lowest wire version supporting recipient-granted cross-hub attachment reads."""

MIN_ATTACHMENT_PROTOCOL_VERSION = 4
"""Lowest negotiated wire version admitted for scoped attachment transfers."""

MIN_MESSAGE_FORWARD_PROTOCOL_VERSION = 5
"""Lowest wire version at which a hub serves forwarded messages from a peer hub."""

MIN_NATIVE_MESSAGE_RECORD_PROTOCOL_VERSION = 7
"""Lowest wire version at which a hub records a native vendor message."""


@dataclass(frozen=True)
class ProtocolNegotiation:
    """Compatibility result after comparing local and peer wire versions."""

    local_version: int
    """Wire version spoken by this process."""

    peer_version: int | None
    """Wire version advertised by the peer, or ``None`` when absent or malformed."""

    effective_version: int
    """Lowest common version to use for optional capabilities."""

    warning: str | None
    """Operator-visible warning when the peer is version-skewed or did not advertise a version."""


def read_protocol_version(value: object) -> int | None:
    """Return a wire protocol version read from a frame, or ``None`` if absent or malformed.

    A hub that predates the advertised version omits the field, and a boolean is
    not a version even though ``bool`` is an ``int`` subclass. Versions count from
    one, so zero and a negative number name none either. All of these degrade to
    ``None`` rather than a spurious version a compatibility check might act on.

    Parameters
    ----------
    value : object
        The raw ``protocol_version`` field from a decoded frame, or ``None``.

    Returns
    -------
    int | None
        The version when ``value`` is a positive, non-boolean integer, else ``None``.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def negotiate_protocol_version(
    peer_version: int | None,
    *,
    local_version: int = WIRE_PROTOCOL_VERSION,
    fallback_version: int = 1,
) -> ProtocolNegotiation:
    """Return the negotiated wire version and any operator-visible warning.

    Parameters
    ----------
    peer_version : int | None
        Peer wire version read from the handshake. ``None`` means the peer did not
        advertise a usable version, as older hubs did. A number below one is no
        version and counts as ``None``.
    local_version : int, default=WIRE_PROTOCOL_VERSION
        Local wire version. Defaults to :data:`WIRE_PROTOCOL_VERSION`.
    fallback_version : int, default=1
        Compatibility version assumed for peers that omit the field. Defaults to
        ``1``, the pre-advertisement wire.

    Returns
    -------
    ProtocolNegotiation
        Lowest-common effective version plus a warning when the peer is skewed.
    """
    warning: str | None
    if peer_version is None or peer_version < 1:
        warning = (
            "peer did not advertise a wire protocol version; "
            f"using compatibility version {fallback_version}"
        )
        return ProtocolNegotiation(
            local_version=local_version,
            peer_version=None,
            effective_version=min(local_version, fallback_version),
            warning=warning,
        )
    effective = min(local_version, peer_version)
    if peer_version == local_version:
        warning = None
    elif peer_version < local_version:
        warning = (
            f"peer wire protocol version {peer_version} is older than local "
            f"version {local_version}; using compatibility version {effective}"
        )
    else:
        warning = (
            f"peer wire protocol version {peer_version} is newer than local "
            f"version {local_version}; using compatibility version {effective}"
        )
    return ProtocolNegotiation(
        local_version=local_version,
        peer_version=peer_version,
        effective_version=effective,
        warning=warning,
    )


MAX_JSON_DEPTH = 64
"""Deepest array/object nesting accepted in an inbound wire frame.

A frame nested deeper than this is rejected before parsing, so an adversarially
deep payload cannot drive the JSON decoder into a ``RecursionError``. The hub's
``--max-msg-kb`` cap already bounds a frame's *width*; this bounds its *depth*.
Real Synapse envelopes nest only a few levels, so the bound is generous headroom
well under the interpreter recursion limit.
"""

MAX_DOCUMENT_DEPTH = 512
"""Deepest array/object nesting accepted in a stored or exchanged JSON document.

Files, captured outputs and stored rows read with :func:`loads_document` are
refused past this depth before decoding. From Python 3.14 the JSON decoder's own
recursion limit follows the C stack and differs between platforms, so a decoder
``RecursionError`` is no longer a dependable bound. Real documents nest a few
levels; the bound stays below every decoder's own limit.
"""


_JSON_STRING_LITERAL = re.compile(r'"[^"\\]*+(?:\\[\s\S][^"\\]*+)*+(?:"|\\?\Z)')
"""One JSON string literal with its escapes, or the unterminated rest of one.

It matches at every ``"``: after the escapes and plain characters, the next
character is a closing quote, a lone backslash at the very end, or the end.
Plain characters and escapes never overlap, so every quantifier is possessive
(``*+``): the expression never backtracks and runs in time linear in the text,
whatever the text holds.
"""

_ASCII_NOT_A_BRACKET = dict.fromkeys(code for code in range(128) if chr(code) not in "[]{}")
"""A ``str.translate`` table deleting every ASCII character that opens or closes nothing."""

_SPARSE_STRING_MARKS = 16
"""A text with escapes drops its strings by regular expression only when at most
one character in this many is a backslash or a quote; each of them costs the
expression a step, so denser texts are cheaper to walk character by character."""


def exceeds_json_depth(text: str, max_depth: int) -> bool:
    """Return whether ``text`` nests arrays/objects deeper than ``max_depth``.

    Tracks ``[``/``{`` nesting outside string literals (honouring backslash
    escapes), so a brace written inside a string is never miscounted, and any
    closer ends the innermost level, never going below zero. Returns at the first
    level over the bound rather than walking the whole text.

    Each level opens with one ``[`` or ``{``, so a text with no more of them in
    total than ``max_depth`` cannot nest deeper; that is checked first at C speed.
    A text with more takes the cheapest exact way to find what lies outside its
    strings, chosen by counts taken at C speed:

    - with no backslash, every quote opens or closes a string, so splitting on
      quotes leaves the outside in the even pieces;
    - with backslashes and quotes sparse, one regular expression drops every
      string literal;
    - otherwise the text is walked character by character.

    What lies outside strings then drops every ASCII character that is not a
    bracket at C speed, and only what is left is walked. The first two ways hold
    up to two copies of the text at once. Each way decides every text as the
    character walk does.

    Parameters
    ----------
    text : str
        The raw JSON text.
    max_depth : int
        The deepest array/object nesting permitted.

    Returns
    -------
    bool
        ``True`` as soon as the nesting exceeds ``max_depth``.

    Examples
    --------
    >>> exceeds_json_depth('{"a": [[1]]}', 2)
    True
    >>> exceeds_json_depth('{"a": "[[[["}', 1)
    False
    """
    if text.count("[") + text.count("{") <= max_depth:
        return False
    if "\\" not in text:
        return _exceeds_without_escapes(text, max_depth)
    sparse = len(text) // _SPARSE_STRING_MARKS
    escapes = text.count("\\")
    if escapes <= sparse and escapes + text.count('"') <= sparse:
        return _exceeds_with_sparse_strings(text, max_depth)
    return _exceeds_by_characters(text, max_depth)


def _exceeds_without_escapes(text: str, max_depth: int) -> bool:
    """Decide a text with no backslash: its even quote-split pieces lie outside strings."""
    return _brackets_exceed("".join(text.split('"')[::2]), max_depth)


def _exceeds_with_sparse_strings(text: str, max_depth: int) -> bool:
    """Decide a text with few backslashes and quotes by dropping its string literals."""
    return _brackets_exceed(_JSON_STRING_LITERAL.sub("", text), max_depth)


def _brackets_exceed(outside: str, max_depth: int) -> bool:
    """Walk the brackets of text that lies outside every string literal.

    ASCII text (the only kind valid JSON has outside strings) is reduced to its
    brackets in one C-speed pass first; any other text is walked as it is, its
    other characters skipped.
    """
    if outside.isascii():
        outside = outside.translate(_ASCII_NOT_A_BRACKET)
        if outside.count("[") + outside.count("{") <= max_depth:
            return False
    depth = 0
    for char in outside:
        if char in "[{":
            depth += 1
            if depth > max_depth:
                return True
        elif char in "]}" and depth:
            depth -= 1
    return False


def _exceeds_by_characters(text: str, max_depth: int) -> bool:
    """Walk every character, tracking strings and escapes; for texts dense in both."""
    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > max_depth:
                return True
        elif char in "]}":
            depth = max(depth - 1, 0)
    return False


def loads_bounded(raw: str | bytes, max_depth: int = MAX_JSON_DEPTH) -> Any:
    """Parse one inbound JSON frame, rejecting one nested past ``max_depth``.

    The depth guard runs before :func:`json.loads`, so an adversarially deep frame
    raises a clean :class:`json.JSONDecodeError` instead of crashing the decoder
    with a ``RecursionError``.

    Parameters
    ----------
    raw : str | bytes
        The raw frame received from a socket.
    max_depth : int, default=MAX_JSON_DEPTH
        Deepest array/object nesting accepted. Defaults to :data:`MAX_JSON_DEPTH`.

    Returns
    -------
    Any
        The decoded JSON value.

    Raises
    ------
    json.JSONDecodeError
        When the frame is malformed, is not decodable text (a non-UTF-8 binary
        frame), or is nested deeper than ``max_depth``.

    Examples
    --------
    >>> loads_bounded('{"type": "chat"}')
    {'type': 'chat'}
    >>> loads_bounded("[" * 65 + "]" * 65)
    Traceback (most recent call last):
        ...
    json.decoder.JSONDecodeError: JSON nested deeper than 64 levels: line 1 column 1 (char 0)
    """
    text = raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
    if exceeds_json_depth(text, max_depth):
        raise json.JSONDecodeError(f"JSON nested deeper than {max_depth} levels", text, 0)

    def _reject_non_finite(constant: str) -> float:
        # RFC 8259 has no NaN/Infinity, but json.loads accepts those tokens by
        # default. A non-finite float slips past a downstream type check and then
        # breaks ordering comparisons (nan compares unequal to everything) or
        # overflows an int()/float() conversion, so reject it at the single decode
        # boundary every inbound frame passes through — a defence in depth beneath
        # the per-field guards. The hub never emits a non-finite float, so no
        # legitimate frame carries one.
        msg = f"non-finite JSON constant {constant!r} is not permitted"
        raise json.JSONDecodeError(msg, text, 0)

    def _parse_bounded_int(integer: str) -> int:
        try:
            return int(integer)
        except ValueError as exc:
            # CPython's integer-string conversion limit rejects an adversarially
            # long literal with ValueError. Preserve that interpreter policy, but
            # normalize its exception to the one every frame caller already handles.
            raise json.JSONDecodeError("JSON integer literal is too long", text, 0) from exc

    def _parse_finite_float(number: str) -> float:
        value = float(number)
        if not math.isfinite(value):
            raise json.JSONDecodeError("non-finite JSON number is not permitted", text, 0)
        return value

    try:
        return json.loads(
            raw,
            parse_constant=_reject_non_finite,
            parse_float=_parse_finite_float,
            parse_int=_parse_bounded_int,
        )
    except UnicodeDecodeError as exc:
        # json.loads decodes bytes itself (RFC 8259 auto-detection of UTF-8/16/32),
        # so a non-decodable binary frame raises UnicodeDecodeError, not
        # JSONDecodeError. A frame that is not valid text is not valid JSON, so
        # honour this function's documented contract that only JSONDecodeError
        # escapes: every caller guards with ``except json.JSONDecodeError``, and
        # without this an unhandled UnicodeDecodeError would kill a hub connection
        # with a 1011 instead of returning a clean "Malformed JSON." error frame.
        raise json.JSONDecodeError("frame is not valid UTF-8 text", text, 0) from exc


class JSONDepthError(SynapseError, json.JSONDecodeError):
    """A JSON document nested deeper than the bound its reader accepts.

    A :class:`json.JSONDecodeError`, so a reader that refuses malformed JSON
    refuses it too; a reader with its own message for excessive nesting can tell
    it apart.
    """

    code = "json_depth"


def loads_document(
    raw: str | bytes | bytearray, *, max_depth: int = MAX_DOCUMENT_DEPTH, **options: Any
) -> Any:
    """Decode one JSON document like :func:`json.loads`, refusing it past ``max_depth``.

    Bytes are decoded the way :func:`json.loads` decodes them (UTF-8, UTF-16 or
    UTF-32, detected from the first bytes) before the nesting is scanned, so the
    scan reads the same text the decoder would.

    Parameters
    ----------
    raw : str | bytes | bytearray
        The JSON text or its encoded bytes.
    max_depth : int, default=MAX_DOCUMENT_DEPTH
        Deepest array/object nesting accepted. Defaults to :data:`MAX_DOCUMENT_DEPTH`.
    **options : Any
        Keyword arguments passed to :func:`json.loads` unchanged, for example
        ``object_pairs_hook`` or ``parse_constant``.

    Returns
    -------
    Any
        The decoded JSON value.

    Raises
    ------
    JSONDepthError
        When the document nests deeper than ``max_depth``, or deeper than this
        interpreter's decoder can recurse.
    json.JSONDecodeError
        When the document is malformed.
    UnicodeDecodeError
        When bytes are not valid in the encoding detected for them.
    TypeError
        When ``raw`` is not ``str``, ``bytes`` or ``bytearray``, as for :func:`json.loads`;
        no other value is coerced to bytes.

    Examples
    --------
    >>> loads_document('{"a": [1, 2]}')
    {'a': [1, 2]}
    >>> loads_document("[" * 513 + "]" * 513)  # doctest: +ELLIPSIS
    Traceback (most recent call last):
        ...
    synapse_channel.core.protocol.JSONDepthError: JSON nested deeper than 512 levels...
    """
    value: object = raw
    if isinstance(value, str):
        text = value
    elif isinstance(value, bytes | bytearray):
        data = bytes(value)
        text = data.decode(json.detect_encoding(data), "surrogatepass")
    else:
        raise TypeError(
            f"the JSON object must be str, bytes or bytearray, not {type(value).__name__}"
        )
    if exceeds_json_depth(text, max_depth):
        raise JSONDepthError(f"JSON nested deeper than {max_depth} levels", text, 0)
    try:
        return json.loads(text, **options)
    except RecursionError:
        # Belt and braces: an interpreter whose decoder recursion limit is below
        # the bound still refuses with the typed error, never a bare traceback.
        raise JSONDepthError("JSON nested too deep to decode here", text, 0) from None


class MessageType:
    """String constants for every Synapse message ``type``.

    The upper group is sent by agents to the hub; the lower group is emitted by
    the hub back to agents. Values are the literal strings that travel on the
    wire — never rename a value without migrating every peer.
    """

    # Agent -> hub.
    CHAT = "chat"
    ACK = "ack"
    DELIVERY_REQUEST = "delivery_request"
    DELIVERY_BOUNDARY = "delivery_boundary"
    DELIVERY_ACK = "delivery_ack"
    DELIVERY_OUTCOME = "delivery_outcome"
    DELIVERY_CANCEL = "delivery_cancel"
    DELIVERY_STATUS_REQUEST = "delivery_status_request"
    DELIVERY_RECEIPT = "delivery_receipt"
    HEARTBEAT = "heartbeat"
    CLAIM = "claim"
    RELEASE = "release"
    STATE_REQUEST = "state_request"
    SERVICE_REGISTER = "service.register"
    SERVICE_CALL = "service.call"
    SERVICE_REPLY = "service.reply"
    SERVICE_SUMMARY = "service.summary"
    SERVICE_REGISTERED = "service.registered"
    SERVICE_FORWARD = "service.forward"
    SERVICE_RESULT = "service.result"
    SERVICE_SUMMARY_EVENT = "service.summary_event"
    SERVICE_SUMMARY_SENT = "service.summary_sent"
    SERVICE_ERROR = "service.error"
    WHO_REQUEST = "who_request"
    HISTORY_REQUEST = "history_request"
    FEED_ACK = "feed_ack"
    FEED_BIND = "feed_bind"
    RESUME_REQUEST = "resume_request"
    WAIT_REQUEST = "wait_request"
    TASK_UPDATE = "task_update"
    HANDOFF = "handoff"
    CHECKPOINT = "checkpoint"
    RESOURCE = "resource"
    LEDGER_TASK = "ledger_task"
    LEDGER_TASK_UPDATE = "ledger_task_update"
    LEDGER_PROGRESS = "ledger_progress"
    BOARD_REQUEST = "board_request"
    ADVERTISE = "advertise"
    MANIFEST_REQUEST = "manifest_request"
    RECALL_LOG = "recall_log"
    FINDING = "finding"
    CHANNEL_CREATE = "channel_create"
    CHANNEL_INVITE = "channel_invite"
    CHANNEL_JOIN = "channel_join"
    CHANNEL_LEAVE = "channel_leave"
    CHANNEL_LIST_REQUEST = "channel_list_request"
    CHANNEL_HISTORY_REQUEST = "channel_history_request"
    MULTIHUB_LOG_REQUEST = "multihub_log_request"
    MULTIHUB_CLAIM_REQUEST = "multihub_claim_request"
    ATTACHMENT_PEER_REQUEST = "attachment_peer_request"
    SPEND_REQUEST = "spend_request"
    MULTIHUB_MESSAGE_FORWARD = "multihub_message_forward"
    OPERATOR_RELAY_REQUEST = "operator_relay_request"
    FEDERATION_OFFER_REQUEST = "federation_offer_request"
    IDENTITY_PIN_RECLAIM = "identity_pin_reclaim"
    MAILBOX_HANDOVER = "mailbox_handover"
    OPERATION_RECORD = "operation_record"
    OPERATION_ATTEMPT = "operation_attempt"
    OPERATION_STATE = "operation_state"
    OPERATION_STOP = "operation_stop"
    OPERATION_RESUME = "operation_resume"
    OPERATION_LEVEL = "operation_level"
    OPERATION_LEVEL_CRITERIA = "operation_level_criteria"
    OPERATION_LEVEL_JUDGEMENT = "operation_level_judgement"
    OPERATION_LEVEL_RAISE = "operation_level_raise"
    OPERATION_LEVEL_LOWER = "operation_level_lower"
    OPERATION_ADMISSION = "operation_admission"
    OPERATION_CUSTODY = "operation_custody"
    OPERATION_CUSTODY_WITHDRAWAL = "operation_custody_withdrawal"
    OPERATION_SETTLEMENT = "operation_settlement"
    IDENTITY_ENROLL = "identity_enroll"
    IDENTITY_REVOKE = "identity_revoke"
    ENTITLEMENT_ADVERT = "entitlement_advert"
    GUARD_DENIAL = "guard_denial"
    RELEASE_RECEIPT_RECORD = "release_receipt_record"
    GUARDRAIL_RECORD = "guardrail_record"
    NATIVE_MESSAGE_RECORD = "native_message_record"
    ATTACHMENT_BEGIN = "attachment_begin"
    ATTACHMENT_CHUNK = "attachment_chunk"
    ATTACHMENT_COMMIT = "attachment_commit"
    ATTACHMENT_ABORT = "attachment_abort"
    ATTACHMENT_INFO = "attachment_info"
    ATTACHMENT_READ = "attachment_read"
    ATTACHMENT_REF = "attachment_ref"
    ATTACHMENT_GC = "attachment_gc"

    # Hub -> agent.
    SYSTEM = "system"
    WELCOME = "welcome"
    PRESENCE_UPDATE = "presence_update"
    CLAIM_GRANTED = "claim_granted"
    CLAIM_DENIED = "claim_denied"
    GUARD_DENIAL_RECORDED = "guard_denial_recorded"
    RELEASE_RECEIPT_RECORDED = "release_receipt_recorded"
    GUARDRAIL_RECEIPT = "guardrail_receipt"
    NATIVE_MESSAGE_RECORDED = "native_message_recorded"
    NATIVE_MESSAGE_REJECTED = "native_message_rejected"
    ATTACHMENT_RESULT = "attachment_result"
    RELEASE_GRANTED = "release_granted"
    RELEASE_DENIED = "release_denied"
    TASK_UPDATED = "task_updated"
    HANDOFF_GRANTED = "handoff_granted"
    HANDOFF_DENIED = "handoff_denied"
    CHECKPOINT_SAVED = "checkpoint_saved"
    CHECKPOINT_DENIED = "checkpoint_denied"
    RESOURCE_OFFERED = "resource_offered"
    STATE_SNAPSHOT = "state_snapshot"
    WHO_SNAPSHOT = "who_snapshot"
    HISTORY_SNAPSHOT = "history_snapshot"
    FEED_ACK_RESULT = "feed_ack_result"
    FEED_BIND_RESULT = "feed_bind_result"
    RESUME_SNAPSHOT = "resume_snapshot"
    WAIT_GRANTED = "wait_granted"
    WAIT_DENIED = "wait_denied"
    LEASE_GRANTED = "lease_granted"
    LEDGER_TASK_POSTED = "ledger_task_posted"
    LEDGER_TASK_UPDATED = "ledger_task_updated"
    LEDGER_PROGRESS_POSTED = "ledger_progress_posted"
    BOARD_SNAPSHOT = "board_snapshot"
    CAPABILITY_ADVERTISED = "capability_advertised"
    DELIVERY_SESSION = "delivery_session"
    DELIVERY_OFFER = "delivery_offer"
    DELIVERY_STATUS = "delivery_status"
    DELIVERY_REFUSED = "delivery_refused"
    RECALL_LOGGED = "recall_logged"
    FINDING_RECORDED = "finding_recorded"
    FINDING_REJECTED = "finding_rejected"
    MANIFEST_SNAPSHOT = "manifest_snapshot"
    CHANNEL_RESULT = "channel_result"
    CHANNEL_LIST = "channel_list"
    CHANNEL_HISTORY = "channel_history"
    MULTIHUB_LOG_SNAPSHOT = "multihub_log_snapshot"
    MULTIHUB_CLAIM_RESULT = "multihub_claim_result"
    ATTACHMENT_PEER_RESULT = "attachment_peer_result"
    SPEND_RESULT = "spend_result"
    MULTIHUB_MESSAGE_RESULT = "multihub_message_result"
    OPERATOR_RELAY_RESULT = "operator_relay_result"
    FEDERATION_OFFER = "federation_offer"
    IDENTITY_PIN_RECLAIM_RESULT = "identity_pin_reclaim_result"
    MAILBOX_HANDOVER_RESULT = "mailbox_handover_result"
    OPERATION_RECORD_RESULT = "operation_record_result"
    OPERATION_ATTEMPT_RESULT = "operation_attempt_result"
    OPERATION_STATE_RESULT = "operation_state_result"
    OPERATION_STOP_RESULT = "operation_stop_result"
    OPERATION_LEVEL_RESULT = "operation_level_result"
    OPERATION_SETTLEMENT_RESULT = "operation_settlement_result"
    IDENTITY_ENROLL_RESULT = "identity_enroll_result"
    IDENTITY_REVOKE_RESULT = "identity_revoke_result"
    ENTITLEMENT_ADVERT_RESULT = "entitlement_advert_result"
    DEAD_LETTER_ESCALATION = "dead_letter_escalation"
    DEAD_LETTER_FORWARDING = "dead_letter_forwarding"
    RECIPIENT_LIVENESS_WARNING = "recipient_liveness_warning"
    DARK_SEAT_ALERT = "dark_seat_alert"
    ERROR = "error"
    NAME_CONFLICT = "name_conflict"
    AUTH_DENIED = "auth_denied"


RESOURCE_TYPE_ALIASES = frozenset({"resource", "resource_offer", "offer_resource"})
"""Inbound ``type`` values the hub accepts as a resource offer."""

ATTACHMENT_REQUEST_TYPES = frozenset(
    {
        MessageType.ATTACHMENT_BEGIN,
        MessageType.ATTACHMENT_CHUNK,
        MessageType.ATTACHMENT_COMMIT,
        MessageType.ATTACHMENT_ABORT,
        MessageType.ATTACHMENT_INFO,
        MessageType.ATTACHMENT_READ,
        MessageType.ATTACHMENT_REF,
        MessageType.ATTACHMENT_GC,
    }
)
"""Signed project-local attachment API verbs, available from wire version four."""


def _stamp(now: float | None) -> float:
    """Return ``now`` as a float, or the current wall-clock time when ``None``."""
    return time.time() if now is None else float(now)


def build_envelope(
    sender: str,
    msg_type: str,
    *,
    target: str = "all",
    payload: str = "",
    now: float | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Build the agent-side message envelope sent to the hub.

    Parameters
    ----------
    sender : str
        Name of the sending agent.
    msg_type : str
        One of the :class:`MessageType` constants.
    target : str, default="all"
        Recipient agent name, or ``"all"`` for a broadcast. Defaults to ``"all"``.
    payload : str, default=""
        Free-form text body of the message.
    now : float | None, default=None
        Override timestamp, in seconds. ``None`` uses the system clock.
    **extra : Any
        Additional protocol fields (e.g. ``task_id``, ``limit``) merged into
        the envelope after the base fields.

    Returns
    -------
    dict[str, Any]
        A JSON-serialisable envelope ready to hand to ``json.dumps``.
    """
    msg: dict[str, Any] = {
        "sender": sender,
        "target": target,
        "type": msg_type,
        "payload": payload,
        "timestamp": _stamp(now),
    }
    msg.update(extra)
    return msg


def system_message(
    payload: str,
    *,
    hub_id: str,
    msg_type: str = MessageType.SYSTEM,
    target: str = "all",
    now: float | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Build a hub-originated system message.

    Parameters
    ----------
    payload : str
        Human-readable body of the system message.
    hub_id : str
        Identifier of the emitting hub, stamped into the envelope.
    msg_type : str, default=MessageType.SYSTEM
        One of the hub-side :class:`MessageType` constants. Defaults to
        :attr:`MessageType.SYSTEM`.
    target : str, default="all"
        Recipient agent name, or ``"all"`` for a broadcast. Defaults to ``"all"``.
    now : float | None, default=None
        Override timestamp, in seconds. ``None`` uses the system clock.
    **extra : Any
        Additional fields (e.g. ``task_id``, ``online_agents``, ``snapshot``)
        merged into the envelope after the base fields.

    Returns
    -------
    dict[str, Any]
        A JSON-serialisable envelope with ``sender`` set to :data:`SENDER_HUB`.
    """
    msg: dict[str, Any] = {
        "sender": SENDER_HUB,
        "target": target,
        "type": msg_type,
        "payload": payload,
        "timestamp": _stamp(now),
        "hub_id": hub_id,
    }
    msg.update(extra)
    return msg


def target_parts(target: str | None) -> tuple[str, ...]:
    """Split a recipient field into the parts delivery matches, stripped and non-blank.

    This is the one splitter for a ``target``: :func:`is_recipient` reads it, and
    so does the ACL access mapper, so a target is authorised exactly as it is
    delivered. An empty or absent target is the broadcast ``"all"``.

    Parameters
    ----------
    target : str | None
        The recipient field of a message.

    Returns
    -------
    tuple[str, ...]
        ``("all",)`` for a broadcast; otherwise every comma part with its
        surrounding whitespace removed, blank parts left out, in order.
    """
    cleaned = (target or "all").strip()
    if cleaned in ("", "all"):
        return ("all",)
    return tuple(part for part in (raw.strip() for raw in cleaned.split(",")) if part)


def is_recipient(target: str, name: str, roles: Iterable[str] = ()) -> bool:
    """Return whether ``name`` is an addressee of a message sent to ``target``.

    The hub broadcasts every chat to every connected client and carries the
    intended recipient in ``target``; a reader uses this predicate to keep only
    the messages meant for it.

    Beyond its own ``name``, an identity may also answer to one or more ``roles``
    — full ``<project>/<role>`` names it has bound (e.g. ``"quantum/coordinator"``)
    — so a message addressed to a role reaches whichever instance currently holds
    it. A role is matched exactly like a name (a case-sensitive glob), so a role
    target is exact and a group glob still covers it.

    Parameters
    ----------
    target : str
        The recipient field: the broadcast keyword ``"all"`` (or empty), a single
        name, a comma-separated list, or a glob such as ``"quantum/*"`` (every
        agent in the ``quantum`` project) or ``"quantum/worker-*"``.
    name : str
        The reader's own agent name, e.g. ``"quantum/worker-build"``.
    roles : Iterable[str], default=()
        Additional full ``<project>/<role>`` names this identity answers to. Empty
        by default, which preserves plain name/project matching.

    Returns
    -------
    bool
        ``True`` for a broadcast or when ``name``, its bare project, or one of its
        ``roles`` matches one of the target parts (each part is matched as a
        case-sensitive glob, so a plain name is exact). A bare project target also
        reaches that project's ``<project>/...`` agents, so a message to
        ``"quantum"`` addresses ``"quantum/worker-build"`` — keeping this consistent
        with :func:`addresses_project`, so a sole agent armed under a
        ``<project>/<id>`` identity still receives project-addressed messages.
    """
    cleaned = (target or "all").strip()
    if cleaned in ("", "all"):
        return True
    # A ``<project>/<id>`` name is also addressed by its bare project, so a target
    # of the project reaches every agent in it (mirrors ``addresses_project``).
    project = name.split("/", 1)[0]
    role_names = tuple(roles)
    return any(
        fnmatch.fnmatchcase(name, candidate)
        or fnmatch.fnmatchcase(project, candidate)
        or any(fnmatch.fnmatchcase(role, candidate) for role in role_names)
        for part in target_parts(cleaned)
        for candidate in _target_candidates(part)
    )


GLOB_CHARACTERS = frozenset("*?[")
"""The characters that make a target part a glob for :func:`fnmatch.fnmatchcase`."""

SEND_TARGET_SUFFIX = "-tx"
"""Suffix of the ephemeral send-only sidecar routed to its owning seat."""


def send_target_part(part: str) -> str:
    """Map a literal local ``<name>-tx`` target part to ``<name>``; leave others unchanged.

    Parameters
    ----------
    part : str
        One stripped, non-blank part of a comma-separated target.

    Returns
    -------
    str
        The owning seat or bare project name when ``part`` is a literal local
        ``-tx`` sidecar address, otherwise ``part`` unchanged.
    """
    if (
        len(part) <= len(SEND_TARGET_SUFFIX)
        or not part.endswith(SEND_TARGET_SUFFIX)
        or "@" in part
        or GLOB_CHARACTERS.intersection(part)
    ):
        return part
    owner = part[: -len(SEND_TARGET_SUFFIX)]
    if not owner or owner.endswith("/") or owner != owner.strip():
        return part
    return owner


def _target_candidates(part: str) -> tuple[str, ...]:
    """Return ``part`` plus its owning name when ``part`` is a literal ``-tx`` target."""
    owner = send_target_part(part)
    return (part, owner) if owner != part else (part,)


def _has_literal_project_segment(part: str) -> bool:
    """Return whether a target part names its project without a glob.

    Parameters
    ----------
    part : str
        One stripped, non-blank part of a comma-separated target.

    Returns
    -------
    bool
        ``True`` when the text before the part's first ``/`` (the whole part when it
        has none) holds none of ``*``, ``?`` or ``[``.
    """
    return not GLOB_CHARACTERS.intersection(part.split("/", 1)[0])


def is_directed(target: str, name: str, roles: Iterable[str] = ()) -> bool:
    """Return whether ``target`` names ``name`` specifically rather than broadcasting.

    Stricter than :func:`is_recipient` in two ways: ``"all"`` (and an empty target) is
    *not* a match, and a target part must match the **full** ``name`` (or one of its
    ``roles``) rather than its bare project. So a bare ``<project>`` directs the waiter
    armed as that project, but is a *routine broadcast* — not a wake — for a
    ``<project>/<seat>`` sub-seat. A reader uses this to wake only on messages addressed
    to it, a role it holds, or a group glob it is in, and to treat both ``all`` broadcasts
    and project-level traffic as read-when-convenient.

    A group glob is directed only inside a named project: a part counts only when its
    project segment — the text before its first ``/``, or the whole part when it has
    none — holds no glob character. So ``"quantum/*"`` and ``"quantum/seat-*"`` wake
    the ``quantum`` seats they cover, while ``"*"``, ``"*/*"`` or ``"q*/*"`` are
    audiences like ``"all"`` and never count as directed. As with ``"all"``, only a
    priority flag or a priority sender then wakes a directed-only waiter (see
    :func:`wakes`), and an interactive pane bridge is not woken at all.

    This is the WAKE question, deliberately distinct from the INBOX question
    (:func:`is_recipient`): a sub-seat still *receives* a bare-project message, it just is
    not *woken* by one (which is why a multi-seat project's convene traffic no longer wakes
    every seat). A sole agent that wants project-addressed messages to wake it arms
    ``--for <project>`` (the bare project), not a ``<project>/<id>`` sub-identity. A message
    to a role the waiter holds *is* a directed wake, so addressing a role reaches its
    current holder promptly.

    Parameters
    ----------
    target : str
        The recipient field.
    name : str
        The reader's own agent name.
    roles : Iterable[str], default=()
        Additional full ``<project>/<role>`` names this identity answers to. A directed
        target that matches one of them wakes the holder. Empty by default.

    Returns
    -------
    bool
        ``True`` only when a non-broadcast target part with a literal project segment
        matches ``name`` or one of its ``roles`` directly (an exact name/role or a glob
        covering it); a bare project matches a waiter named exactly that project, not
        its sub-seats.
    """
    cleaned = (target or "all").strip()
    if cleaned in ("", "all"):
        return False
    role_names = tuple(roles)
    return any(
        _has_literal_project_segment(part)
        and (
            fnmatch.fnmatchcase(name, candidate)
            or any(fnmatch.fnmatchcase(role, candidate) for role in role_names)
        )
        for part in (raw.strip() for raw in cleaned.split(",") if raw.strip())
        for candidate in _target_candidates(part)
    )


def addresses_project(target: str, project: str) -> bool:
    """Return whether a message to ``target`` reaches any agent in ``project``.

    Matches a broadcast, the project name itself, and any ``<project>/...`` identity
    or group glob — so a returning terminal catches up everything for its repo
    regardless of which instance id it now runs as.

    Parameters
    ----------
    target : str
        The recipient field of a message.
    project : str
        The project (repo) name, e.g. ``"quantum"``.

    Returns
    -------
    bool
        ``True`` for a broadcast, ``target == project``, or any ``project/...`` part.
    """
    cleaned = (target or "all").strip()
    if cleaned in ("", "all"):
        return True
    prefix = f"{project}/"
    return any(
        part.strip() == project or part.strip().startswith(prefix)
        for part in cleaned.split(",")
        if part.strip()
    )


PRIORITY_SENDERS = frozenset({"CEO"})
"""Senders whose message wakes a directed-only waiter even on a broadcast.

The CEO command session directs the fleet; a broadcast from it is never merely
routine peer chatter, so it must reach a quiet waiter promptly.
"""


def wakes(
    target: str,
    name: str,
    *,
    directed_only: bool,
    sender: str = "",
    priority: bool = False,
    roles: Iterable[str] = (),
) -> bool:
    """Return whether a chat to ``target`` should wake a waiter listening for ``name``.

    In the default mode any recipient match wakes (:func:`is_recipient`). In
    directed-only mode only a directed match wakes (:func:`is_directed`) — *except*
    that a priority-flagged message, or one from a :data:`PRIORITY_SENDERS` sender,
    also wakes when it still reaches this waiter (a broadcast, or a message addressed
    to it). So an ``"all"`` broadcast that genuinely matters (a CEO directive, a
    flagged announcement) reaches a quiet waiter promptly, while routine peer
    broadcasts stay suppressed — and a priority or CEO message directed to a *different*
    agent does not wake one it was never addressed to. Directed-only means "no
    *routine* broadcast wakes me", not "every priority message anywhere wakes me".

    A message addressed to a ``role`` this waiter holds is a directed wake, so a
    directed-only waiter still wakes promptly when its role — not just its instance
    name — is addressed.

    Parameters
    ----------
    target : str
        The recipient field of the message.
    name : str
        The waiter's own identity.
    directed_only : bool
        When ``True``, suppress routine broadcasts (wake only on a directed, priority,
        or priority-sender message).
    sender : str, default=""
        The message's sender, matched against :data:`PRIORITY_SENDERS`.
    priority : bool, default=False
        Whether the message carries an explicit priority flag.
    roles : Iterable[str], default=()
        Full ``<project>/<role>`` names this waiter answers to; a directed message to
        one of them wakes it. Empty by default.

    Returns
    -------
    bool
        Whether the waiter should wake on this message.
    """
    role_names = tuple(roles)
    if not directed_only:
        return is_recipient(target, name, role_names)
    # A directed match always wakes. A priority flag or a priority sender elevates a
    # message that still *reaches* this waiter — a broadcast, or one addressed to it —
    # so a flagged announcement or a CEO directive reaches a quiet waiter promptly. But
    # a priority or CEO message directed to a *different* agent must not wake this one:
    # gating on ``is_recipient`` keeps a targeted nudge from becoming a fleet-wide wake
    # storm across every directed-only waiter that the message was never addressed to.
    return is_directed(target, name, role_names) or (
        is_recipient(target, name, role_names) and (priority or sender in PRIORITY_SENDERS)
    )
