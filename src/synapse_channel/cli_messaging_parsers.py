# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — messaging CLI parser registration
"""Parser registration for send, wait, and listen commands."""

from __future__ import annotations

import argparse

from synapse_channel.cli_messaging_listen import _cmd_listen
from synapse_channel.cli_messaging_send import _cmd_send
from synapse_channel.cli_messaging_wait import _cmd_wait
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.client.agent import default_hub_uri
from synapse_channel.connect_failures import WAITER_WELCOME_SECONDS
from synapse_channel.core.outbound_send import DEFAULT_RECEIPT_TIMEOUT
from synapse_channel.core.wake_capability import WAKE_PASSIVE


class _DefaultTarget(str):
    """Mark the unrequested ``send`` target so the first ``--target`` replaces it."""

    __slots__ = ()


class _CombineTargets(argparse.Action):
    """Join every ``--target`` into one comma-separated target.

    A plain single-value option keeps only the last repeated flag, so
    ``--target A --target B`` silently addressed B alone. Each value now adds its
    recipients to the same comma list the hub already accepts. The hub treats
    ``all`` as a broadcast only when it is the whole target, so ``all`` beside any
    other recipient, in one value or across flags, is refused instead of being sent
    to a seat called ``all``.
    """

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        """Replace the default target, or append ``values`` to an explicit one."""
        del option_string
        current = getattr(namespace, self.dest, None)
        value = str(values)
        if isinstance(current, _DefaultTarget) or not str(current or "").strip():
            combined = value
        elif not value.strip():
            return
        else:
            combined = f"{current},{value}"
        parts = [part.strip() for part in combined.split(",") if part.strip()]
        if "all" in parts and len(parts) > 1:
            parser.error(
                "--target all broadcasts on its own and cannot be combined with other "
                "recipients; drop 'all' or send the broadcast separately"
            )
        setattr(namespace, self.dest, combined)


_ALL = _DefaultTarget("all")
_TARGET = (
    "Recipients: a seat name, a comma list or a group glob (default: all). "
    "Repeat the flag to add recipients; every value is delivered."
)


def _message_limit(value: str) -> int:
    """Parse a non-negative decimal count before connecting to a hub."""
    if not value.isdecimal():
        raise argparse.ArgumentTypeError("expected a non-negative integer")
    return int(value)


def _add_send_encryption_arguments(send: argparse.ArgumentParser) -> None:
    """Register the ``send`` options that encrypt the payload before it leaves."""
    send.add_argument(
        "--encrypt-key-file",
        default=None,
        help="Encrypt the message payload with this 32-byte local key file before sending.",
    )
    send.add_argument(
        "--encrypt-key-id",
        default="",
        help="Visible key id to carry in the encrypted payload envelope.",
    )
    send.add_argument(
        "--encrypt-recipient",
        dest="encrypt_recipients",
        action="append",
        default=None,
        help="Recipient identity bound into encrypted payload AAD; repeatable.",
    )


def _add_send_mark_arguments(send: argparse.ArgumentParser) -> None:
    """Add the two marks with which a sender says what it needs of the receiver."""
    send.add_argument(
        "--expect-ack",
        action="store_true",
        help="Mark a directed message as a request that needs a reply (see synapse attention).",
    )
    send.add_argument(
        "--notice",
        action="store_true",
        help=(
            "Mark a message that expects nothing of the receiver. It is delivered and wakes "
            "as before; not with --expect-ack or --priority."
        ),
    )


def _add_send_parser(subparsers: _SubParsers) -> None:
    """Register the ``send`` subparser."""
    send = subparsers.add_parser("send", help="Send one message and optionally await replies.")
    send.add_argument("--uri", default=default_hub_uri())
    send.add_argument(
        "--name",
        default=None,
        help=(
            "Sender identity. A one-shot send defaults to a unique ephemeral name so it "
            "never collides with a listener of the same name (the hub allows one owner per name)."
        ),
    )
    send.add_argument("--target", default=_ALL, action=_CombineTargets, help=_TARGET)
    send.add_argument(
        "--channel",
        default="",
        help="Deliver only to this private channel's online members (you must be a member).",
    )
    send.add_argument("--wait-seconds", type=float, default=2.0)
    send.add_argument(
        "--priority",
        action="store_true",
        help="Mark as priority so it wakes even directed-only waiters (use sparingly).",
    )
    send.add_argument(
        "--require-recipient",
        action="store_true",
        help=(
            "Request and print a positive receipt (directed sends request one by default). "
            "Exit 1 for a negative receipt, 3 if delivery remains unconfirmed."
        ),
    )
    _add_send_mark_arguments(send)
    send.add_argument(
        "--undelivered-dir",
        default=None,
        help=(
            "Also write a directed message that no recipient received (none online, none "
            "live, no completed write) as a file under this folder; default: "
            "$SYNAPSE_UNDELIVERED_DIR, else off. Encrypted text is withheld."
        ),
    )
    send.add_argument(
        "--receipt-timeout",
        type=float,
        default=DEFAULT_RECEIPT_TIMEOUT,
        help="Bound send and receipt together: finite seconds greater than 0, at most 300.",
    )
    _add_send_encryption_arguments(send)
    send.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    send.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    send.add_argument("message")
    send.set_defaults(func=_cmd_send)


def _add_welcome_argument(waiter: argparse.ArgumentParser) -> None:
    """Add how long a command that waits for messages waits for the welcome of its hub."""
    waiter.add_argument(
        "--ready-timeout",
        type=float,
        default=WAITER_WELCOME_SECONDS,
        help="Seconds to await the hub's welcome (default 60); an absent hub ends it at once.",
    )


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``send``, ``wait``, and ``listen`` subparsers."""
    _add_send_parser(subparsers)

    wait = subparsers.add_parser(
        "wait", help="Block until a message addressed to you arrives, then exit (a wake trigger)."
    )
    wait.add_argument("--uri", default=default_hub_uri())
    wait.add_argument("--name", default="USER")
    wait.add_argument(
        "--for",
        dest="for_name",
        default=None,
        help="Whose messages to wake on (one, a group, or broadcast); defaults to --name.",
    )
    wait.add_argument(
        "--timeout", type=float, default=0.0, help="Seconds to wait; 0 waits indefinitely."
    )
    wait.add_argument(
        "--directed-only",
        action="store_true",
        help="Wake only on messages that name you (or a group you are in), not broadcasts.",
    )
    wait.add_argument(
        "--role",
        action="append",
        default=None,
        metavar="PROJECT/ROLE",
        help="A <project>/<role> name you also answer to (repeatable), so a message "
        "addressed to the role wakes you, not only your instance name.",
    )
    wait.add_argument(
        "--wake-jitter",
        type=float,
        default=8.0,
        help="Random seconds (0..N) to delay exiting on a broadcast wake, so many "
        "terminals do not re-invoke at once and trip the provider rate limit; 0 disables.",
    )
    _add_wait_registration_arguments(wait)
    _add_bridge_wait_arguments(wait)
    _add_welcome_argument(wait)
    wait.add_argument(
        "--capability-card",
        default=None,
        metavar="FILE",
        help="JSON dispatch card re-registered for the waited-for identity on every "
        "(re)connect (persistent advertise), so automated dispatch can discover "
        "this seat across reconnects and hub restarts.",
    )
    wait.add_argument(
        "--capability-refresh-seconds",
        type=float,
        default=21_600.0,
        metavar="SECONDS",
        help="Re-advertise the --capability-card at this interval while waiting "
        "(default 21600 = 6h), so a long-lived waiter's 24h registration never "
        "lapses; 0 disables.",
    )
    wait.set_defaults(func=_cmd_wait)

    _add_listen_parser(subparsers)


def _add_listen_parser(subparsers: _SubParsers) -> None:
    """Register listener selection, output limits and payload display options."""
    listen = subparsers.add_parser("listen", help="Stream channel messages until interrupted.")
    listen.add_argument("--uri", default=default_hub_uri())
    listen.add_argument("--name", default="USER")
    listen.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    _add_welcome_argument(listen)
    listen.add_argument(
        "--max-messages",
        type=_message_limit,
        metavar="N",
        help="Stop after N displayed chat or presence updates. Use 0 to probe the connection.",
    )
    listen.add_argument(
        "--for",
        dest="for_name",
        default=None,
        help="Show only chats addressed to this name (or broadcast) and suppress "
        "presence updates — a focused per-agent inbox.",
    )
    listen.add_argument(
        "--decrypt-key-file",
        default=None,
        help="Decrypt encrypted chat payloads with this 32-byte local key file. Each "
        "version-2 envelope is opened once: a replayed, stale or future-dated one is "
        "refused through a durable owner-only replay ledger.",
    )
    listen.add_argument(
        "--replay-ledger",
        default=None,
        metavar="PATH",
        help="Replay ledger for --decrypt-key-file (default: "
        "$XDG_DATA_HOME/synapse/payload-replay/<listener>.db).",
    )
    listen.add_argument(
        "--require-replay-protection",
        action="store_true",
        help="Refuse version-1 encrypted payloads, which carry no replay identity, "
        "instead of showing them marked as not replay-protected.",
    )
    listen.set_defaults(func=_cmd_listen)


def _add_wait_registration_arguments(wait: argparse.ArgumentParser) -> None:
    """Add the ``wait`` options that shape how its connection registers.

    Parameters
    ----------
    wait : argparse.ArgumentParser
        The ``wait`` subcommand parser.
    """
    wait.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    wait.add_argument(
        "--no-takeover",
        action="store_true",
        help="Register only a free name: never evict a live holder. When a live "
        "connection holds the name, exit 6 and hold nothing.",
    )


def _add_bridge_wait_arguments(wait: argparse.ArgumentParser) -> None:
    """Add the hidden ``wait`` options that only a pane bridge passes.

    Parameters
    ----------
    wait : argparse.ArgumentParser
        The ``wait`` subcommand parser.
    """
    wait.add_argument(
        "--wake-capability",
        default=WAKE_PASSIVE,
        choices=("direct", "passive", "pane_bridge"),
        help=argparse.SUPPRESS,
    )
    # The bridge's pid: the wait stops with the bridge so it never keeps
    # advertising a pane receiver nobody serves.
    wait.add_argument("--exit-with-parent", type=int, default=None, help=argparse.SUPPRESS)
