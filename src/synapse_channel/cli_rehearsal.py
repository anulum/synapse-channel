# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — isolated identity rehearsal commands
"""Rehearse hybrid identity creation without any trust store writes."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from synapse_channel.cli_parser_types import SubParsers
from synapse_channel.cli_role_documents import add_role_document_parsers
from synapse_channel.cli_root_keys import add_root_key_parsers
from synapse_channel.core.rehearsal_bundle import ROLES, identity
from synapse_channel.core.rehearsal_store import create, destroy
from synapse_channel.terminal_text import terminal_text


def _generate(args: argparse.Namespace) -> dict[str, object]:
    if not all((args.hybrid, args.dry_run, args.role, args.out, args.epoch)):
        raise ValueError("incomplete dry run")
    if any((args.sender, args.key_id, args.private_out, args.trust, args.expires_at is not None)):
        raise ValueError("mixed enrolment and rehearsal options")
    from cryptography.exceptions import InternalError, UnsupportedAlgorithm

    try:
        return create(Path(args.out), args.role, args.epoch)
    # A backend without the algorithm raises the first; an OpenSSL configuration
    # that does not offer it, such as FIPS-only without that provider, the second.
    except (UnsupportedAlgorithm, InternalError) as exc:
        raise ImportError("missing ML-DSA backend") from exc


def run_rehearsal(args: argparse.Namespace) -> int:
    """Print public identifiers or a destruction receipt without echoing file contents."""
    try:
        if args.identity_command == "bundle-digest":
            with Path(args.file).open("rb") as stream:
                result = identity(stream.read(8193))
        elif args.identity_command == "destroy-dry-run":
            result = destroy(Path(args.directory))
        else:
            result = _generate(args)
    except ImportError:
        print(
            "Hybrid rehearsal requires cryptography with ML-DSA and OpenSSL 3.5 or later, "
            "configured to offer Ed25519 and ML-DSA."
        )
        return 2
    except (ValueError, OSError, OverflowError) as exc:
        print(f"identity {args.identity_command} error: {terminal_text(exc)}")
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


def add_rehearsal(nested: SubParsers, keygen: argparse.ArgumentParser) -> None:
    """Register the commands of the hybrid keys: rehearsal, public bundle, role and root."""
    keygen.add_argument(
        "--hybrid", action="store_true", help="Rehearse hybrid keys with --dry-run only."
    )
    keygen.add_argument("--dry-run", action="store_true", help="Create throwaway files only.")
    keygen.add_argument("--role", choices=ROLES)
    keygen.add_argument("--epoch", type=int)
    keygen.add_argument("--out", metavar="DIR", help="New dry-run-* directory on Linux scratch.")
    digest = nested.add_parser("bundle-digest", help="Check a canonical public hybrid bundle.")
    digest.add_argument("file")
    digest.set_defaults(func=run_rehearsal)
    remove = nested.add_parser("destroy-dry-run", help="Unlink a marked rehearsal and record it.")
    remove.add_argument("directory")
    remove.set_defaults(func=run_rehearsal)
    add_root_key_parsers(nested)
    add_role_document_parsers(nested)
