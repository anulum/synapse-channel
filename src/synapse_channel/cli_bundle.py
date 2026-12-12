# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — forensic evidence bundle CLI commands
"""CLI subcommands for exporting and offline-verifying forensic evidence bundles."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.acl import AclError, load_acl_policy
from synapse_channel.core.forensic_bundle import (
    LEVEL_AUTHORITATIVE,
    LEVEL_FULL,
    ForensicBundleError,
    export_forensic_bundle,
    verify_forensic_bundle,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.signature_suite import (
    SUITE_ED25519,
    SUITES,
    SignatureSuiteError,
    load_key,
    load_trust,
)


def _cmd_export(args: argparse.Namespace) -> int:
    """Export one signed forensic evidence bundle from a local SQLite event store."""
    try:
        key = load_key(args.signing_key, suite=args.suite)
        acl_policy = load_acl_policy(args.acl_policy) if args.acl_policy else None
        store = EventStore(args.db, key_file=getattr(args, "db_key_file", None))
        try:
            bundle = export_forensic_bundle(
                store,
                scope=args.scope,
                level=args.level,
                signing_key=key,
                from_seq=args.from_seq,
                to_seq=args.to_seq,
                operator=args.operator,
                acl_policy=acl_policy,
                authenticated=bool(args.operator),
            )
        finally:
            store.close()
    except (ForensicBundleError, SignatureSuiteError, AclError, ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    rendered = json.dumps(bundle, indent=2, sort_keys=True) + "\n"
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    """Verify one forensic evidence bundle offline against a signature trust file."""
    try:
        trusted = load_trust(args.trust_file)
        document = loads_document(Path(args.bundle).read_text(encoding="utf-8"))
        verified = verify_forensic_bundle(document, trusted)
    except (ForensicBundleError, SignatureSuiteError, ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    payload = {
        "ok": True,
        "scope": verified.scope,
        "level": verified.level,
        "from_seq": verified.from_seq,
        "to_seq": verified.to_seq,
        "entry_count": verified.entry_count,
        "disclosed_count": verified.disclosed_count,
        "stub_count": verified.stub_count,
        "bundle_digest": verified.bundle_digest,
        "key_id": verified.key_id,
        "suite": verified.suite,
        "anchor_count": verified.anchor_count,
    }
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


def add_parsers(subparsers: _SubParsers) -> None:
    """Register ``synapse bundle`` (``export`` and ``verify``)."""
    bundle_parser = subparsers.add_parser(
        "bundle",
        help="Export and offline-verify signed forensic evidence bundles.",
    )
    sub = bundle_parser.add_subparsers(dest="bundle_cmd", required=True)

    exp = sub.add_parser("export", help="Export a signed forensic bundle from an event store.")
    exp.add_argument("db", help="Path to the SQLite event store.")
    exp.add_argument("--scope", required=True, help="Scope label (task, attempt, or window).")
    exp.add_argument(
        "--level",
        choices=(LEVEL_AUTHORITATIVE, LEVEL_FULL),
        default=LEVEL_AUTHORITATIVE,
        help="Disclosure level (full requires operator ACL authorisation).",
    )
    exp.add_argument("--signing-key", required=True, help="Owner-only signature suite key file.")
    exp.add_argument("--suite", choices=SUITES, default=SUITE_ED25519, help="Signature suite.")
    exp.add_argument("--from-seq", type=int, default=None, help="Inclusive start sequence.")
    exp.add_argument("--to-seq", type=int, default=None, help="Inclusive end sequence.")
    exp.add_argument("--operator", default=None, help="Authenticated operator for full export.")
    exp.add_argument("--acl-policy", default=None, help="ACL policy JSON for full export.")
    exp.add_argument("--db-key-file", default=None, help="SQLCipher key file if encrypted.")
    exp.add_argument("--output", default=None, help="Output JSON file (defaults to stdout).")
    exp.set_defaults(func=_cmd_export)

    ver = sub.add_parser("verify", help="Verify a forensic bundle offline.")
    ver.add_argument("bundle", help="Path to the forensic bundle JSON file.")
    ver.add_argument("--trust-file", required=True, help="Signature trust JSON file.")
    ver.set_defaults(func=_cmd_verify)
