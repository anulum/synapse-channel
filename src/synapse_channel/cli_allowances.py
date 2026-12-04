# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner-local allowance evidence commands
"""Import, inspect and export subscription observations through the existing CLI."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from synapse_channel.cli_allowance_alerts import add_allowance_alert_command
from synapse_channel.core.allowance_ledger import allowance_report, import_allowance
from synapse_channel.core.allowance_snapshot import (
    ALLOWANCE_SNAPSHOT_MAX_BYTES,
    AllowanceSnapshotError,
)
from synapse_channel.core.entitlement_store import EntitlementStoreError, default_entitlement_store
from synapse_channel.core.owner_only_output import write_new_owner_only_text
from synapse_channel.core.secure_path import SecurePathError, read_owner_only_file_bytes


def _export(register: Path, report: str, now: datetime) -> Path:
    """Write a new owner-only snapshot beside an existing operator register."""
    if register.is_symlink() or not register.is_file():
        raise AllowanceSnapshotError("register must name an existing regular file")
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    output = register.with_name(f"ALLOWANCE_SNAPSHOT_{stamp}_{uuid4().hex[:12]}.json")
    write_new_owner_only_text(output, report + "\n")
    return output


def _allowances(args: argparse.Namespace) -> int:
    """Run one private allowance command without opening a vendor connection."""
    store = Path(args.store).expanduser() if args.store else default_entitlement_store()
    now = datetime.now(UTC)
    try:
        if args.entitlement_command == "import-allowance":
            raw = read_owner_only_file_bytes(
                args.file, purpose="allowance snapshot", max_bytes=ALLOWANCE_SNAPSHOT_MAX_BYTES
            )
            report = import_allowance(store, args.account_id, raw, now=now)
        else:
            report = allowance_report(store, as_of=now)
        rendered = json.dumps(report, indent=2, sort_keys=True)
        if args.entitlement_command == "export-allowances":
            print(_export(Path(args.register).expanduser(), rendered, now))
        else:
            print(rendered)
    except (AllowanceSnapshotError, EntitlementStoreError, SecurePathError) as exc:
        print(f"entitlements: {exc}", file=sys.stderr)
        return 2
    except OSError:
        print("entitlements: could not read or write allowance evidence", file=sys.stderr)
        return 2
    return 0


def add_allowance_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register owner-local collection, inspection and notification entry points."""
    add_allowance_alert_command(commands)
    importer = commands.add_parser("import-allowance", help="Record a private collector snapshot.")
    importer.add_argument("--file", required=True, help="Owner-only allowance snapshot JSON.")
    importer.add_argument("--account-id", required=True, help="Exact bound entitlement account id.")
    show = commands.add_parser("show-allowances", help="Read allowance headroom and history.")
    export = commands.add_parser(
        "export-allowances", help="Write a new private report beside a register."
    )
    export.add_argument(
        "--register", required=True, help="Existing register to place the export beside."
    )
    for command in (importer, show, export):
        command.add_argument("--store", help="Private SQLite entitlement ledger path.")
        command.set_defaults(func=_allowances)
