# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — backup create and verify commands
"""Create a consistent hub backup and verify its manifest."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.backup_manifest import (
    CHECKPOINT_NAME,
    BackupError,
    create_backup,
    verify_backup,
)
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.persistence_store_format import StoreFormatRefused


def _create(args: argparse.Namespace) -> int:
    """Write one backup and print the manifest path."""
    try:
        checkpoint = Path(args.checkpoint_db) if args.checkpoint_db else None
        manifest = create_backup(Path(args.db), Path(args.dest), checkpoint=checkpoint)
    except (SynapseError, StoreFormatRefused, OSError, sqlite3.Error) as exc:
        print(f"synapse backup: {exc}", file=sys.stderr)
        return 1
    print(manifest)
    if not (manifest.parent / CHECKPOINT_NAME).exists():
        print(
            "synapse backup: no checkpoint store beside the database; "
            "the backup holds the log only",
            file=sys.stderr,
        )
    return 0


def _verify(args: argparse.Namespace) -> int:
    """Return 0 when the manifest matches its files, and 1 when it does not."""
    try:
        verify_backup(Path(args.manifest))
    except BackupError as exc:
        print(f"synapse backup: {exc}", file=sys.stderr)
        return 1
    print("backup manifest matches its files")
    return 0


def _cmd_backup(args: argparse.Namespace) -> int:
    """Dispatch ``backup create`` or ``backup verify``."""
    if args.backup_command == "verify":
        return _verify(args)
    return _create(args)


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``backup`` command."""
    parser = subparsers.add_parser(
        "backup",
        help="Copy a hub database consistently and check that copy.",
    )
    nested = parser.add_subparsers(dest="backup_command", required=True)
    create = nested.add_parser("create", help="Write a consistent snapshot and its manifest.")
    create.add_argument("--db", required=True, help="Hub event-store file to snapshot.")
    create.add_argument("--dest", required=True, help="Directory that receives the snapshot.")
    create.add_argument(
        "--checkpoint-db",
        default=None,
        help="Override the checkpoint store location (default: DB.checkpoint.db).",
    )
    create.set_defaults(func=_cmd_backup)
    verify = nested.add_parser("verify", help="Check a manifest against the snapshot it names.")
    verify.add_argument("--manifest", required=True, help="Manifest written by backup create.")
    verify.set_defaults(func=_cmd_backup)
