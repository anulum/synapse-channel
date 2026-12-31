# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — file/event-store CLI commands (relay, ingest, compact)
"""The file- and event-store-oriented ``synapse`` subcommands.

These three commands read or maintain a hub's on-disk artefacts rather than
talking to a live hub over WebSocket: ``relay`` decodes the lite relay log,
``ingest`` streams durable events from the event store since a cursor (the
read-side memory seam), and ``compact`` applies a retention policy to bound the
durable log. They are grouped here, apart from the hub-client command flows, so
each module stays one responsibility; :func:`add_parsers` registers their
subparsers on the top-level CLI.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.archive_report import (
    ArchiveReportOptions,
    render_archive_report,
    write_archive_report,
)
from synapse_channel.core.compaction import (
    CompactionResult,
    FeedConsumerUnknown,
    RetentionPolicy,
    compact,
)
from synapse_channel.core.journal import MEMORY_KINDS
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.persistence_reader import EventLogReader
from synapse_channel.core.protocol import MessageType, addresses_project, is_recipient
from synapse_channel.core.relay import decode_lite, load_offset, read_jsonl_since, save_offset
from synapse_channel.terminal_text import terminal_text


def _format_relay_line(message: dict[str, Any], *, hide_channel_body: bool = False) -> str:
    """Render one decoded relay event as a single human-readable line."""
    timestamp = message.get("timestamp", 0.0)
    channel = str(message.get("channel") or "")
    channel_note = f" channel={terminal_text(channel)}" if channel else ""
    payload = (
        "<private channel body hidden>"
        if hide_channel_body and channel
        else terminal_text(message.get("payload", ""))
    )
    return (
        f"[{float(timestamp):.3f}] "
        f"{terminal_text(message.get('sender', '?'))} -> "
        f"{terminal_text(message.get('target', 'all'))} "
        f"({terminal_text(message.get('type', 'chat'))}{channel_note}): {payload}"
    )


def _cmd_relay(args: argparse.Namespace) -> int:
    """Decode and print a lite relay log a hub mirrored with ``--relay-log``.

    Reads the compact newline-delimited log, decodes each event back to a full
    envelope, and prints one line per event. With ``--cursor`` the read position
    is persisted between runs so repeated calls show only what was appended
    since; otherwise reading starts at the ``--since`` byte offset.
    """
    start = load_offset(args.cursor) if args.cursor else max(int(args.since), 0)
    events, cursor = read_jsonl_since(args.relay_log, start)
    roles = tuple(r.strip() for r in (getattr(args, "role", None) or ()) if r.strip())
    for lite in events:
        message = decode_lite(lite)
        channel = str(message.get("channel") or "")
        if args.channel is not None and channel != str(args.channel):
            continue
        if args.public_only and channel:
            continue
        if args.for_name or args.project or roles:
            is_chat = message.get("type") == MessageType.CHAT
            target = str(message.get("target", "all"))
            if args.project:
                keep = is_chat and addresses_project(target, args.project)
            else:
                # A role the reader holds also addresses it, so a per-agent inbox
                # surfaces messages sent to <project>/<role>, not only to its name.
                keep = is_chat and is_recipient(target, args.for_name or "", roles=roles)
            if not keep:
                continue
        print(_format_relay_line(message, hide_channel_body=bool(args.channel_metadata)))
    if args.cursor:
        save_offset(args.cursor, cursor)
    return 0


def _cmd_ingest(args: argparse.Namespace) -> int:
    """Stream durable events from a hub event store since a sequence cursor.

    This is the read-side ingest seam: it opens a hub's SQLite event store
    (``--db``, e.g. ``~/synapse/hub.db``), reads every event whose sequence is
    above the cursor, and prints one JSON object per line (``seq``/``ts``/``kind``/
    ``payload``). With ``--cursor`` the last sequence is persisted between runs so
    successful calls resume after the last printed event; ``--memory``
    (or explicit ``--kind``) restricts the stream to the memory kinds a
    persistent-memory adapter ingests. Printing is not downstream acknowledgement:
    the consumer must durably accept events before advancing its own cursor and
    handle replay. Opening the normal EventStore connection initializes its schema;
    SQLite WAL permits a separate live hub connection.
    """
    start = load_offset(args.cursor) if args.cursor else max(int(args.since), 0)
    if args.memory:
        kinds: frozenset[str] | set[str] | None = MEMORY_KINDS
    elif args.kind:
        kinds = set(args.kind)
    else:
        kinds = None
    try:
        store = EventLogReader(args.db, key_file=getattr(args, "db_key_file", None))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        print(f"ingest: cannot open event store: {exc}", file=sys.stderr)
        return 2
    try:
        events = store.read_since(start, kinds=kinds, limit=args.limit)
    finally:
        store.close()
    last = start
    for event in events:
        print(
            json.dumps(
                {"seq": event.seq, "ts": event.ts, "kind": event.kind, "payload": event.payload},
                ensure_ascii=True,
                separators=(",", ":"),
            )
        )
        last = event.seq
    if args.cursor and events:
        save_offset(args.cursor, last)
    return 0


def _outbox_only_request(args: argparse.Namespace) -> bool:
    """Return whether ``args`` asks solely for outbox maintenance with no event or feed flags."""
    has_outbox_knob = (
        getattr(args, "settled_outbox_seconds", None) is not None
        or getattr(args, "undelivered_receipt_ttl_seconds", None) is not None
    )
    touches_events_or_feed = (
        args.max_checkpoints_per_task is not None
        or args.finding_grace_seconds is not None
        or bool(args.drop_corrupt)
        or bool(args.past_feed_acks)
        or bool(args.release_feed_consumer)
    )
    return has_outbox_knob and not touches_events_or_feed


def _select_cli_floor(args: argparse.Namespace, store: EventStore) -> tuple[int | None, bool]:
    """Resolve the CLI compaction floor; returns ``(floor, ok)``."""
    if args.all:
        return store.max_seq(), True
    if args.floor_seq is not None:
        return max(0, int(args.floor_seq)), True
    if _outbox_only_request(args):
        return None, True
    print(
        "compact needs a floor: pass --floor-seq <seq> (the lowest sequence every "
        "memory consumer has ingested) or --all to treat the whole log as settled.",
        file=sys.stderr,
    )
    return None, False


def _cmd_compact(args: argparse.Namespace) -> int:
    """Apply a retention policy to a hub event store, bounding the durable log.

    The opt-in compaction knob for the durable write log: resume checkpoints and
    authored findings are kept at full durability and otherwise accumulate
    without bound. It keeps the latest ``--max-checkpoints-per-task`` checkpoints
    per task and ages out findings whose validity window closed more than
    ``--finding-grace-seconds`` ago, deleting only events at or below a floor
    sequence. A registered feed consumer's acknowledgement lowers that floor;
    ``--past-feed-acks`` overrides it, ``--release-feed-consumer NAME`` leaves one
    consumer out of it until that consumer acknowledges again, and the consumers
    passed are journalled. A consumer
    that only keeps a sequence cursor is not registered, so the caller still
    establishes that it has ingested the floor. Pass it with ``--floor-seq``, or
    ``--all`` to treat the whole log as settled when no read-side consumer lags;
    when only outbox options (``--settled-outbox-seconds`` and/or
    ``--undelivered-receipt-ttl-seconds``) are given, no event row is touched and
    the floor may be omitted.
    The floor applied is journalled for the feed to report. ``--vacuum``
    reclaims the freed disk pages afterwards. Quarantined rows are removed only
    with ``--drop-corrupt`` and a mandatory ``--archive-report``.
    """
    if args.drop_corrupt and not args.archive_report:
        print(
            "compact --drop-corrupt requires --archive-report <path> so the safe "
            "row digest and reasons survive deletion.",
            file=sys.stderr,
        )
        return 2
    if (
        args.archive_report
        and Path(args.archive_report).expanduser().resolve() == Path(args.db).expanduser().resolve()
    ):
        print("compact archive report must not overwrite the event store.", file=sys.stderr)
        return 2
    try:
        store = EventStore(args.db, key_file=getattr(args, "db_key_file", None))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        print(f"compact: cannot open event store: {exc}", file=sys.stderr)
        return 2
    try:
        floor, floor_ok = _select_cli_floor(args, store)
        if not floor_ok:
            return 2
        policy = _build_retention_policy(args)
        if policy is None:
            return 2
        archive_events = store.read_all() if args.archive_report else []
        feed = {
            "past_feed_acks": bool(args.past_feed_acks),
            "release_feed_consumers": tuple(args.release_feed_consumer or ()),
        }
        result = _compact_with_archive(args, store, policy, floor, archive_events, feed)
        if result is None:
            return 2
        if args.vacuum:
            store.vacuum()
    finally:
        store.close()
    _report_compaction(args, archive_events, result)
    return 0


def _build_retention_policy(args: argparse.Namespace) -> RetentionPolicy | None:
    """Validate and return the retention policy from CLI arguments, or ``None`` on error."""
    try:
        policy = RetentionPolicy(
            max_checkpoints_per_task=args.max_checkpoints_per_task,
            finding_grace_seconds=args.finding_grace_seconds,
            drop_corrupt_rows=bool(args.drop_corrupt),
            settled_outbox_retention_seconds=getattr(args, "settled_outbox_seconds", None),
            undelivered_receipt_ttl_seconds=getattr(args, "undelivered_receipt_ttl_seconds", None),
        )
    except ValueError as exc:
        print(f"invalid retention policy: {exc}", file=sys.stderr)
        return None
    if policy.is_noop:
        print(
            "compact needs a retention knob: --max-checkpoints-per-task N and/or "
            "--finding-grace-seconds S and/or --drop-corrupt and/or "
            "--settled-outbox-seconds S and/or --undelivered-receipt-ttl-seconds S.",
            file=sys.stderr,
        )
        return None
    return policy


def _compact_with_archive(
    args: argparse.Namespace,
    store: EventStore,
    policy: RetentionPolicy,
    floor: int | None,
    archive_events: list[StoredEvent],
    feed: dict[str, Any],
) -> CompactionResult | None:
    """Write the planned archive when corrupt rows go, then compact.

    Returns ``None``, after naming the reason, when a released feed consumer is
    not registered or the planned archive cannot be written; nothing is written or
    deleted then. The first sweep refuses an unknown release: the dry run when an
    archive is planned.
    """
    try:
        return _archive_then_compact(args, store, policy, floor, archive_events, feed)
    except FeedConsumerUnknown as exc:
        print(f"compact: {exc}", file=sys.stderr)
        return None


def _archive_then_compact(
    args: argparse.Namespace,
    store: EventStore,
    policy: RetentionPolicy,
    floor: int | None,
    archive_events: list[StoredEvent],
    feed: dict[str, Any],
) -> CompactionResult | None:
    """Write the planned archive when corrupt rows go, then compact, or return ``None``."""
    if args.drop_corrupt and args.archive_report:
        preview = compact(store, policy, floor_seq=floor, dry_run=True, **feed)
        preview_report = render_archive_report(
            archive_events,
            result=preview,
            options=ArchiveReportOptions(
                source_path=str(args.db),
                generated_at=time.time(),
                max_items=int(args.archive_report_limit),
                compaction_completed=False,
            ),
        )
        try:
            write_archive_report(args.archive_report, preview_report)
        except OSError as exc:
            print(f"compact: cannot write archive report before deletion: {exc}", file=sys.stderr)
            return None
    return compact(store, policy, floor_seq=floor, **feed)


def _report_compaction(
    args: argparse.Namespace, archive_events: list[StoredEvent], result: CompactionResult
) -> None:
    """Write the completed archive, when asked, and print what the run removed and why."""
    if args.archive_report:
        report = render_archive_report(
            archive_events,
            result=result,
            options=ArchiveReportOptions(
                source_path=str(args.db),
                generated_at=time.time(),
                max_items=int(args.archive_report_limit),
            ),
        )
        write_archive_report(args.archive_report, report)
    vacuum_note = " (vacuumed)" if args.vacuum else ""
    print(
        f"compacted below seq {result.floor_seq}: removed "
        f"{result.checkpoints_removed} checkpoint(s), "
        f"{result.findings_removed} finding(s), "
        f"{result.corrupt_rows_removed} corrupt row(s), "
        f"{result.operation_outbox_removed} settled operation outbox row(s), "
        f"{result.delivery_receipt_outbox_removed} settled receipt outbox row(s), "
        f"retired {result.delivery_receipt_outbox_retired} waiting receipt outbox row(s)"
        f"{vacuum_note}"
    )
    if result.held_by_feed_acks:
        holders = ", ".join(f"{name} at {acked}" for name, acked in result.held_by_feed_acks)
        print(
            f"the floor was held at seq {result.floor_seq} (requested "
            f"{result.requested_floor_seq}) by feed acknowledgements: {holders}"
        )
    if result.passed_feed_acks:
        passed = ", ".join(f"{name} at {acked}" for name, acked in result.passed_feed_acks)
        print(f"compacted past feed acknowledgements (journalled): {passed}")
    if args.archive_report:
        print(f"archive report: {args.archive_report}")


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``relay``, ``ingest``, and ``compact`` subparsers."""
    relay = subparsers.add_parser("relay", help="Decode and print a hub's lite relay log.")
    relay.add_argument("relay_log", help="Path to the lite relay log to read.")
    relay.add_argument("--since", type=int, default=0, help="Byte offset to start reading from.")
    relay.add_argument(
        "--cursor",
        default=None,
        help="File holding a persisted read offset; resumes where the last run left off.",
    )
    relay.add_argument(
        "--for",
        dest="for_name",
        default=None,
        help="Show only chats addressed to this name (or broadcast), dropping other "
        "traffic and presence noise — a per-agent inbox view.",
    )
    relay.add_argument(
        "--project",
        default=None,
        help="Show chats addressing any agent in this project (the name, 'project/...', "
        "or a broadcast) — a project-stable inbox that survives changing instance ids.",
    )
    relay.add_argument(
        "--role",
        action="append",
        default=None,
        metavar="PROJECT/ROLE",
        help="Also show chats addressed to this <project>/<role> you hold (repeatable), so "
        "a role-addressed message lands in your inbox alongside your name; combine with --for.",
    )
    channel_group = relay.add_mutually_exclusive_group()
    channel_group.add_argument(
        "--channel",
        default=None,
        help="Show only private-channel events for this channel id.",
    )
    channel_group.add_argument(
        "--public-only",
        action="store_true",
        help="Show only events without a private-channel id.",
    )
    relay.add_argument(
        "--channel-metadata",
        action="store_true",
        help="Hide private-channel payload bodies while showing sender, target, and channel id.",
    )
    relay.set_defaults(func=_cmd_relay)

    ingest = subparsers.add_parser(
        "ingest",
        help="Stream durable events from a hub event store since a sequence cursor "
        "(the persistent-memory read-side seam).",
    )
    ingest.add_argument("db", help="Path to the hub event store (e.g. ~/synapse/hub.db).")
    ingest.add_argument(
        "--db-key-file",
        default=None,
        help=(
            "Owner-only SQLCipher key for an encrypted event store "
            "(same as synapse hub --db-key-file)."
        ),
    )
    ingest.add_argument(
        "--since", type=int, default=0, help="Return events whose sequence is above this."
    )
    ingest.add_argument(
        "--cursor",
        default=None,
        help="Save the last printed sequence; downstream ingestion needs separate confirmation.",
    )
    ingest.add_argument(
        "--kind",
        action="append",
        default=None,
        metavar="KIND",
        help="Restrict to this event kind (repeatable); omit for every kind.",
    )
    ingest.add_argument(
        "--memory",
        action="store_true",
        help="Restrict to the memory kinds (recall/finding/checkpoint/handoff).",
    )
    ingest.add_argument(
        "--limit", type=int, default=None, help="Cap the number of events returned."
    )
    ingest.set_defaults(func=_cmd_ingest)

    _add_compact_parser(subparsers)


def _add_compact_parser(subparsers: _SubParsers) -> None:
    """Register the ``compact`` subparser: the retention knobs, the floor and the feed release."""
    compact_parser = subparsers.add_parser(
        "compact",
        help="Bound the durable event log: keep the latest-N checkpoints per task and "
        "age out expired findings (the retention knob).",
    )
    compact_parser.add_argument("db", help="Path to the hub event store (e.g. ~/synapse/hub.db).")
    compact_parser.add_argument(
        "--db-key-file",
        default=None,
        help=(
            "Owner-only SQLCipher key for an encrypted event store "
            "(same as synapse hub --db-key-file)."
        ),
    )
    compact_parser.add_argument(
        "--max-checkpoints-per-task",
        type=int,
        default=None,
        metavar="N",
        help="Keep only the latest N resume checkpoints per task; older ones are removed.",
    )
    compact_parser.add_argument(
        "--finding-grace-seconds",
        type=float,
        default=None,
        metavar="S",
        help="Remove findings whose validity window closed more than S seconds ago.",
    )
    compact_parser.add_argument(
        "--drop-corrupt",
        action="store_true",
        help=(
            "Explicitly remove quarantined rows at or below the settled floor; "
            "requires --archive-report."
        ),
    )
    compact_parser.add_argument(
        "--settled-outbox-seconds",
        type=float,
        default=None,
        metavar="S",
        help="Remove settled operation and delivery-receipt outbox rows older than S seconds.",
    )
    compact_parser.add_argument(
        "--undelivered-receipt-ttl-seconds",
        type=float,
        default=None,
        metavar="S",
        help=(
            "Retire waiting delivery-receipt notices older than S seconds "
            "(such as 604800 for seven days) without deleting events."
        ),
    )
    _add_compact_floor_arguments(compact_parser)
    compact_parser.set_defaults(func=_cmd_compact)


def _add_compact_floor_arguments(compact_parser: argparse.ArgumentParser) -> None:
    """Register the floor, the feed-release and the archive options of ``compact``."""
    floor_group = compact_parser.add_mutually_exclusive_group()
    floor_group.add_argument(
        "--floor-seq",
        type=int,
        default=None,
        help="Only compact events at or below this sequence (the min ingested cursor).",
    )
    floor_group.add_argument(
        "--all",
        action="store_true",
        help=(
            "Treat the whole log as settled (use only when no read-side consumer lags; "
            "a registered feed consumer still holds the floor at its acknowledgement)."
        ),
    )
    feed_release = compact_parser.add_mutually_exclusive_group()
    feed_release.add_argument(
        "--past-feed-acks",
        action="store_true",
        help=(
            "Apply the floor even above a registered feed consumer's acknowledgement; "
            "the consumers passed are journalled and their next page reports the gap."
        ),
    )
    feed_release.add_argument(
        "--release-feed-consumer",
        action="append",
        default=[],
        metavar="NAME",
        help=(
            "Leave one registered feed consumer, such as one that is gone, out of the "
            "floor (repeatable) until it acknowledges again; the others still hold it, "
            "and it is journalled as passed."
        ),
    )
    compact_parser.add_argument(
        "--vacuum",
        action="store_true",
        help="Reclaim freed disk pages after compaction (rewrites the database file).",
    )
    compact_parser.add_argument(
        "--archive-report",
        default=None,
        metavar="PATH",
        help="Write a static HTML report from the pre-compaction event snapshot.",
    )
    compact_parser.add_argument(
        "--archive-report-limit",
        type=int,
        default=200,
        metavar="N",
        help="Maximum rows shown in each bounded archive-report section.",
    )
