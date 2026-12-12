# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — verified release receipt CLI
"""Command-line support for observed release verification receipts."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shlex
import sys
import tempfile
from pathlib import Path
from typing import Any

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.merkle import MerkleRoot, root_to_json, run_root
from synapse_channel.core.receipt_body_signing import sign_receipt_body
from synapse_channel.core.receipt_log_binding import (
    ReceiptLogBindingError,
    bind_receipt_to_local_store,
    receipt_content_digest,
)
from synapse_channel.core.receipt_signing import (
    ReceiptSigningError,
    ReceiptSigningKey,
    load_receipt_signing_key,
    sign_merkle_commitment,
)
from synapse_channel.core.release_verification import (
    VerifiedReleaseReceipt,
    build_verified_release_receipt,
    collect_git_state,
)
from synapse_channel.core.secret_files import SecretFileError, read_secret_file
from synapse_channel.release_receipt_client import record_release_receipt_via_hub


def _write_receipt_file(output: Path, payload: str) -> None:
    """Atomically write the receipt with owner-only permissions.

    The receipt records verification command argv and output digests; an argv can
    carry a secret, so the file is created ``0600`` via ``mkstemp`` and renamed
    into place, so a reader never observes a partial or world-readable receipt.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=output.parent, prefix=f".{output.name}.", suffix=".tmp")
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload + "\n")
        os.replace(temp, output)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _resolve_hub_token(args: argparse.Namespace) -> str | None:
    """Resolve optional hub connect token from ``--token``, ``--token-file``, or env."""
    token = getattr(args, "token", None)
    if isinstance(token, str) and token:
        return token
    token_file = getattr(args, "token_file", None)
    if isinstance(token_file, str) and token_file:
        return read_secret_file(token_file, flag="--token-file")
    env_token = os.environ.get("SYNAPSE_TOKEN", "")
    return env_token or None


def _validate_verify_release_args(args: argparse.Namespace) -> str | None:
    """Return an error string if the option combination is invalid, else ``None``."""
    uri = str(getattr(args, "uri", "") or "")
    merkle_db = str(getattr(args, "merkle_db", "") or "")
    bind_log = bool(getattr(args, "bind_log", False))
    signing_key = str(getattr(args, "signing_key", "") or "")
    if uri and merkle_db:
        return "verify-release: --uri and --merkle-db cannot be used together"
    if bind_log and not merkle_db:
        return "verify-release: --bind-log needs --merkle-db"
    if signing_key and not (merkle_db or uri):
        return (
            "verify-release: --signing-key needs --merkle-db or --uri; "
            "there is no commitment to sign"
        )
    return None


def _load_optional_signing_key(args: argparse.Namespace) -> ReceiptSigningKey | None:
    key_path = str(getattr(args, "signing_key", "") or "")
    if not key_path:
        return None
    return load_receipt_signing_key(key_path)


def _attach_binding_and_signatures(
    receipt: VerifiedReleaseReceipt,
    args: argparse.Namespace,
    signing_key: ReceiptSigningKey | None,
) -> None:
    """Bind ``receipt`` into the hub or local store and attach optional signatures."""
    uri = str(getattr(args, "uri", "") or "")
    merkle_db = str(getattr(args, "merkle_db", "") or "")
    bind_log = bool(getattr(args, "bind_log", False))
    db_key_file = getattr(args, "db_key_file", None) or None
    verification = receipt["verification"]
    if uri:
        token = _resolve_hub_token(args)
        digest = receipt_content_digest(receipt)
        merkle_json, log_binding = asyncio.run(
            record_release_receipt_via_hub(
                uri=uri,
                name=args.name,
                receipt_digest=digest,
                task_id=str(receipt["task_id"]),
                owner=str(receipt["owner"]),
                git_head=str(verification.get("git_head", "")),
                git_tree=str(verification.get("git_tree", "")),
                token=token,
                ready_timeout=float(getattr(args, "ready_timeout", 5.0)),
                reply_timeout=float(getattr(args, "reply_timeout", 30.0)),
            )
        )
        verification["merkle"] = merkle_json
        verification["log_binding"] = log_binding
    elif merkle_db and bind_log:
        merkle_json, log_binding = bind_receipt_to_local_store(
            receipt, merkle_db, recorder=args.name, key_file=db_key_file
        )
        verification["merkle"] = merkle_json
        verification["log_binding"] = log_binding
    if signing_key is not None:
        merkle_obj = verification.get("merkle")
        if merkle_obj is not None and "merkle_signature" not in verification:
            verification["merkle_signature"] = sign_merkle_commitment(merkle_obj, key=signing_key)
        verification["body_signature"] = sign_receipt_body(receipt, key=signing_key)


def _build_receipt(
    args: argparse.Namespace, signing_key: ReceiptSigningKey | None
) -> VerifiedReleaseReceipt:
    """Execute checks and construct a verified receipt (with optional read-only Merkle)."""
    commands = [shlex.split(command) for command in args.run]
    git_state = collect_git_state(Path.cwd())
    uri = str(getattr(args, "uri", "") or "")
    merkle_db = str(getattr(args, "merkle_db", "") or "")
    bind_log = bool(getattr(args, "bind_log", False))
    db_key_file = getattr(args, "db_key_file", None) or None

    merkle: MerkleRoot | None = None
    merkle_signature: dict[str, Any] | None = None
    if merkle_db and not bind_log and not uri:
        merkle = run_root(merkle_db, key_file=db_key_file)
        if signing_key is not None:
            merkle_signature = sign_merkle_commitment(root_to_json(merkle), key=signing_key)

    receipt = build_verified_release_receipt(
        task_id=args.task_id,
        owner=args.name,
        commands=commands,
        artifacts=args.artifacts,
        changed_files=git_state.changed_files,
        git_head=git_state.head,
        git_tree=git_state.tree,
        signature=args.signature,
        cwd=Path.cwd(),
        merkle=merkle,
        merkle_signature=merkle_signature,
    )
    _attach_binding_and_signatures(receipt, args, signing_key)
    return receipt


def _cmd_verify_release(args: argparse.Namespace) -> int:
    """Run declared verification commands and write a receipt JSON document."""
    usage_error = _validate_verify_release_args(args)
    if usage_error is not None:
        print(usage_error, file=sys.stderr)
        return 2
    try:
        signing_key = _load_optional_signing_key(args)
        receipt = _build_receipt(args, signing_key)
    except (ReceiptSigningError, ReceiptLogBindingError, SecretFileError, ValueError) as exc:
        print(f"verify-release: {exc}", file=sys.stderr)
        return 2
    payload = json.dumps(receipt, sort_keys=True)
    if args.output:
        output = Path(args.output)
        _write_receipt_file(output, payload)
        print(f"verified release receipt: {output}")
    else:
        print(payload)
    return 1 if receipt["known_failures"] else 0


def _add_binding_arguments(parser: argparse.ArgumentParser) -> None:
    """Register hub-binding, local-store, and signing arguments for ``verify-release``."""
    parser.add_argument(
        "--uri",
        default="",
        metavar="WS_URI",
        help="Live durable hub WebSocket URI; journals the receipt digest on the hub and "
        "embeds the resulting Merkle commitment and RFC 6962 inclusion proof. Cannot be "
        "combined with --merkle-db.",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="Optional hub connect token for --uri (prefer --token-file or SYNAPSE_TOKEN).",
    )
    parser.add_argument(
        "--token-file",
        default=None,
        metavar="FILE",
        help="Owner-only secret file holding the hub connect token for --uri.",
    )
    parser.add_argument(
        "--ready-timeout",
        type=float,
        default=5.0,
        help="Seconds to await hub readiness when --uri is set.",
    )
    parser.add_argument(
        "--reply-timeout",
        type=float,
        default=30.0,
        help="Seconds to await hub release-receipt journaling reply when --uri is set.",
    )
    parser.add_argument(
        "--merkle-db",
        default="",
        metavar="FILE",
        help="Hub event store whose Merkle root is committed into the receipt, "
        "binding the release to the exact coordination history behind it; "
        "`synapse policy-check --merkle-db` re-verifies it later.",
    )
    parser.add_argument(
        "--bind-log",
        action="store_true",
        help="With --merkle-db on a stopped local store, journal the receipt content digest "
        "into the log and embed its RFC 6962 inclusion proof in verification.log_binding.",
    )
    parser.add_argument(
        "--db-key-file",
        default="",
        metavar="FILE",
        help="Optional owner-only SQLCipher key file for an encrypted --merkle-db store.",
    )
    parser.add_argument(
        "--signing-key",
        default="",
        metavar="FILE",
        help="Hub receipt-signing key (from `synapse merkle keygen`) that signs the "
        "Merkle commitment and receipt body; needs --merkle-db or --uri.",
    )


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``verify-release`` subcommand."""
    parser = subparsers.add_parser(
        "verify-release",
        help="Run verification commands and write an observed release receipt JSON.",
    )
    parser.add_argument("task_id", help="Claim id the receipt will release.")
    parser.add_argument("--name", default="USER", help="Releasing identity for the receipt.")
    parser.add_argument(
        "--run",
        action="append",
        default=[],
        metavar="COMMAND",
        help="Verification command to run; repeat for multiple commands.",
    )
    parser.add_argument(
        "--artifact",
        dest="artifacts",
        action="append",
        default=[],
        help="Artifact file whose SHA-256 digest should be recorded.",
    )
    parser.add_argument("--output", default="", help="Write receipt JSON to this path.")
    parser.add_argument(
        "--signature",
        default="",
        help="Optional signature or signature reference to carry in the receipt.",
    )
    _add_binding_arguments(parser)
    parser.set_defaults(func=_cmd_verify_release)
