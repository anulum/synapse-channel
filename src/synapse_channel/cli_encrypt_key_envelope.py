# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — CLI subcommands for anulum.aead-envelope.v2 key rings and envelopes
"""Manage ``anulum.aead-envelope.v2`` key rings and envelopes under ``synapse encrypt-key``.

Registers ``envelope-init``, ``envelope-rotate``, ``envelope-retire``,
``envelope-seal``, and ``envelope-unseal`` so operators and integration tests
can exercise the full key-ring lifecycle, durable per-``kid`` SQLite counters,
context-bound AAD, and ``needs_rewrap`` migration workflow from the CLI.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from synapse_channel.core.aead_envelope import (
    AEAD_V2_HARD_SEAL_LIMIT,
    AEAD_V2_SOFT_ALERT_LIMIT,
    AeadContext,
    init_key_ring_file,
    load_key_ring_file,
    retire_key_in_ring_file,
    rotate_key_ring_file,
    seal,
    unseal,
)
from synapse_channel.core.aead_envelope_counter import SqliteAeadUsageCounter
from synapse_channel.core.at_rest_keys import write_owner_only
from synapse_channel.core.error_boundaries import (
    CLI_OPERATIONAL_FAILURE,
    CLI_USAGE_ERROR,
    cli_exit_code_for_error,
)
from synapse_channel.core.errors import SynapseError


def _cmd_envelope_init(args: argparse.Namespace) -> int:
    """Create a fresh owner-only AEAD v2 key ring file."""
    try:
        ring = init_key_ring_file(
            args.ring,
            service=args.service,
            purpose=args.purpose,
            kid=args.kid,
        )
    except FileExistsError as exc:
        print(str(exc))
        return CLI_OPERATIONAL_FAILURE
    except SynapseError as exc:
        print(f"synapse encrypt-key envelope-init: {exc}")
        return cli_exit_code_for_error(exc)
    except OSError as exc:
        print(f"synapse encrypt-key envelope-init: {exc}")
        return CLI_OPERATIONAL_FAILURE
    print(f"wrote AEAD v2 key ring (owner-only, kid={ring.current_kid}): {args.ring}")
    return 0


def _cmd_envelope_rotate(args: argparse.Namespace) -> int:
    """Rotate an AEAD v2 key ring to a new active key id."""
    try:
        ring = rotate_key_ring_file(args.ring, new_kid=args.kid)
    except SynapseError as exc:
        print(f"synapse encrypt-key envelope-rotate: {exc}")
        return cli_exit_code_for_error(exc)
    except OSError as exc:
        print(f"synapse encrypt-key envelope-rotate: {exc}")
        return CLI_OPERATIONAL_FAILURE
    print(f"rotated AEAD v2 key ring to kid={ring.current_kid}: {args.ring}")
    return 0


def _cmd_envelope_retire(args: argparse.Namespace) -> int:
    """Retire a previous key id in an AEAD v2 key ring, scrubbing its key bytes."""
    try:
        retire_key_in_ring_file(args.ring, kid=args.kid)
    except SynapseError as exc:
        print(f"synapse encrypt-key envelope-retire: {exc}")
        return cli_exit_code_for_error(exc)
    except OSError as exc:
        print(f"synapse encrypt-key envelope-retire: {exc}")
        return CLI_OPERATIONAL_FAILURE
    print(f"retired AEAD v2 key kid={args.kid}: {args.ring}")
    return 0


def _read_seal_plaintext(args: argparse.Namespace) -> bytes:
    """Return plaintext bytes from ``--plaintext`` or ``--in``."""
    if args.plaintext is not None:
        return str(args.plaintext).encode("utf-8")
    return Path(args.input_file).read_bytes()


def _cmd_envelope_seal(args: argparse.Namespace) -> int:
    """Seal plaintext into a ``v2:<kid>:<b64>`` envelope under the ring's active key."""
    try:
        ring = load_key_ring_file(args.ring)
        context = AeadContext(
            service=ring.service,
            purpose=ring.purpose,
            tenant_id=args.tenant_id,
            entity_id=args.entity_id,
        )
        plaintext = _read_seal_plaintext(args)
        with SqliteAeadUsageCounter(args.counter_db) as counter:
            envelope = seal(
                plaintext,
                context=context,
                ring=ring,
                counter=counter,
                hard_limit=args.hard_limit,
                soft_limit=args.soft_limit,
            )
    except SynapseError as exc:
        print(f"synapse encrypt-key envelope-seal: {exc}")
        return cli_exit_code_for_error(exc)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"synapse encrypt-key envelope-seal: {exc}")
        return CLI_OPERATIONAL_FAILURE
    if args.out:
        write_owner_only(Path(args.out), (envelope + "\n").encode("ascii"))
    else:
        print(envelope)
    return 0


def _read_envelope_input(args: argparse.Namespace) -> str:
    """Return envelope text from ``--envelope`` or ``--in``."""
    if args.envelope is not None:
        return str(args.envelope)
    return Path(args.input_file).read_text(encoding="ascii").rstrip("\r\n")


def _cmd_envelope_unseal(args: argparse.Namespace) -> int:
    """Authenticate and unseal a ``v2:<kid>:<b64>`` envelope."""
    try:
        ring = load_key_ring_file(args.ring)
        context = AeadContext(
            service=ring.service,
            purpose=ring.purpose,
            tenant_id=args.tenant_id,
            entity_id=args.entity_id,
        )
        envelope = _read_envelope_input(args)
        result = unseal(envelope, context=context, ring=ring)
    except SynapseError as exc:
        print(f"synapse encrypt-key envelope-unseal: {exc}")
        return cli_exit_code_for_error(exc)
    except (UnicodeDecodeError, RuntimeError, OSError) as exc:
        print(f"synapse encrypt-key envelope-unseal: {exc}")
        return CLI_USAGE_ERROR if isinstance(exc, UnicodeDecodeError) else CLI_OPERATIONAL_FAILURE
    if args.out:
        write_owner_only(Path(args.out), result.plaintext)
        return 0
    try:
        text = result.plaintext.decode("utf-8")
    except UnicodeDecodeError as exc:
        print(f"synapse encrypt-key envelope-unseal: binary plaintext requires --out ({exc})")
        return CLI_USAGE_ERROR
    if args.json:
        print(
            json.dumps(
                {"kid": result.kid, "needs_rewrap": result.needs_rewrap, "plaintext": text},
                ensure_ascii=True,
                sort_keys=True,
            )
        )
    else:
        print(text)
    return 0


def _add_seal_parser(nested: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``envelope-seal`` subcommand."""
    seal_cmd = nested.add_parser(
        "envelope-seal",
        help="Seal plaintext into a context-bound v2:<kid>:<b64> AEAD envelope.",
    )
    seal_cmd.add_argument("--ring", required=True, help="Owner-only AEAD v2 key ring JSON file.")
    seal_cmd.add_argument(
        "--counter-db",
        required=True,
        help="SQLite path holding durable per-kid AES-GCM seal counts.",
    )
    seal_cmd.add_argument(
        "--tenant-id",
        required=True,
        help="Non-empty tenant scope bound in AAD.",
    )
    seal_cmd.add_argument(
        "--entity-id",
        required=True,
        help="Non-empty entity or row id bound in AAD.",
    )
    src = seal_cmd.add_mutually_exclusive_group(required=True)
    src.add_argument("--plaintext", help="UTF-8 plaintext string to seal.")
    src.add_argument("--in", dest="input_file", help="Path to plaintext file to seal.")
    seal_cmd.add_argument("--out", help="Write the ASCII envelope to this owner-only file.")
    seal_cmd.add_argument(
        "--hard-limit",
        type=int,
        default=AEAD_V2_HARD_SEAL_LIMIT,
        help=f"Hard per-kid seal ceiling (default {AEAD_V2_HARD_SEAL_LIMIT}).",
    )
    seal_cmd.add_argument(
        "--soft-limit",
        type=int,
        default=AEAD_V2_SOFT_ALERT_LIMIT,
        help=f"Soft per-kid rotation warning threshold (default {AEAD_V2_SOFT_ALERT_LIMIT}).",
    )
    seal_cmd.set_defaults(func=_cmd_envelope_seal)


def _add_unseal_parser(nested: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``envelope-unseal`` subcommand."""
    unseal_cmd = nested.add_parser(
        "envelope-unseal",
        help="Authenticate and unseal a v2:<kid>:<b64> AEAD envelope.",
    )
    unseal_cmd.add_argument("--ring", required=True, help="Owner-only AEAD v2 key ring JSON file.")
    unseal_cmd.add_argument(
        "--tenant-id",
        required=True,
        help="Expected tenant scope bound in AAD.",
    )
    unseal_cmd.add_argument(
        "--entity-id",
        required=True,
        help="Expected entity or row id bound in AAD.",
    )
    src = unseal_cmd.add_mutually_exclusive_group(required=True)
    src.add_argument("--envelope", help="Envelope string v2:<kid>:<b64>.")
    src.add_argument("--in", dest="input_file", help="Path to file holding the ASCII envelope.")
    unseal_cmd.add_argument("--out", help="Write raw decrypted bytes to this owner-only file.")
    unseal_cmd.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON with kid, needs_rewrap, and UTF-8 plaintext.",
    )
    unseal_cmd.set_defaults(func=_cmd_envelope_unseal)


def add_envelope_parsers(nested: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``envelope-*`` subcommand family under ``synapse encrypt-key``."""
    init_cmd = nested.add_parser(
        "envelope-init",
        help="Create a new owner-only AEAD v2 key ring file.",
    )
    init_cmd.add_argument(
        "--ring",
        required=True,
        help="Destination key ring path (must not exist).",
    )
    init_cmd.add_argument("--service", required=True, help="Service name bound into AAD.")
    init_cmd.add_argument("--purpose", required=True, help="Purpose name bound into AAD.")
    init_cmd.add_argument("--kid", required=True, help="Initial active key identifier.")
    init_cmd.set_defaults(func=_cmd_envelope_init)

    rotate_cmd = nested.add_parser(
        "envelope-rotate",
        help="Rotate an AEAD v2 key ring to a fresh active key identifier.",
    )
    rotate_cmd.add_argument("--ring", required=True, help="Existing owner-only AEAD v2 key ring.")
    rotate_cmd.add_argument("--kid", required=True, help="Fresh active key identifier.")
    rotate_cmd.set_defaults(func=_cmd_envelope_rotate)

    retire_cmd = nested.add_parser(
        "envelope-retire",
        help="Retire a previous key identifier and scrub its key material from the ring.",
    )
    retire_cmd.add_argument("--ring", required=True, help="Existing owner-only AEAD v2 key ring.")
    retire_cmd.add_argument("--kid", required=True, help="Previous key identifier to retire.")
    retire_cmd.set_defaults(func=_cmd_envelope_retire)

    _add_seal_parser(nested)
    _add_unseal_parser(nested)
