# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — threshold key-escrow CLI (Shamir split/recover)
"""Threshold escrow for at-rest and row-MAC keys: ``synapse encrypt-key escrow-split/recover``.

A 32-byte key file splits into integrity-protected Shamir v2 shares plus a
non-secret ``escrow-manifest.json`` so any ``threshold`` verified shares
recover the key while tampered or mismatched shares fail closed before any
output file is written.
"""

from __future__ import annotations

import argparse

from synapse_channel.core.at_rest_escrow import (
    ESCROW_KEY_KIND_AT_REST_DEK,
    ESCROW_KEY_KIND_ROW_MAC_KEY,
    escrow_manifest_path,
    load_escrow_manifest,
    recover_key_file,
    split_key_file,
)
from synapse_channel.core.error_boundaries import (
    CLI_OPERATIONAL_FAILURE,
    CLI_USAGE_ERROR,
    cli_exit_code_for_error,
)
from synapse_channel.core.errors import SynapseError


def _cmd_escrow_split(args: argparse.Namespace) -> int:
    """Split an at-rest or row-MAC key file into integrity-protected v2 shares and manifest."""
    key_kind = getattr(args, "key_kind", ESCROW_KEY_KIND_AT_REST_DEK)
    try:
        written = split_key_file(
            args.key,
            threshold=args.threshold,
            share_count=args.shares,
            out_dir=args.out_dir,
            key_kind=key_kind,
        )
    except SynapseError as exc:
        print(f"synapse encrypt-key escrow-split: {exc}")
        return cli_exit_code_for_error(exc, default=CLI_USAGE_ERROR)
    except (ValueError, OSError) as exc:
        print(f"synapse encrypt-key escrow-split: {exc}")
        return CLI_USAGE_ERROR
    manifest_file = escrow_manifest_path(args.out_dir)
    manifest = load_escrow_manifest(manifest_file)
    print(f"wrote {len(written)} escrow shares under {args.out_dir}")
    for path in written:
        print(f"  {path}")
    print(f"  manifest: {manifest_file}")
    print(f"  key_fingerprint_sha256: {manifest.key_fingerprint_sha256}")
    return 0


def _cmd_escrow_recover(args: argparse.Namespace) -> int:
    """Recover an at-rest or row-MAC key file after verifying share and key integrity."""
    manifest_path = getattr(args, "manifest", None)
    allow_v1 = bool(getattr(args, "allow_unverified_v1_escrow", False))
    expected_fp = getattr(args, "expected_key_fingerprint", None)
    try:
        written = recover_key_file(
            args.share,
            out_path=args.out,
            manifest_path=manifest_path,
            allow_unverified_v1=allow_v1,
            expected_key_fingerprint=expected_fp,
        )
    except FileExistsError as exc:
        print(str(exc))
        return CLI_OPERATIONAL_FAILURE
    except SynapseError as exc:
        print(f"synapse encrypt-key escrow-recover: {exc}")
        return cli_exit_code_for_error(exc, default=CLI_USAGE_ERROR)
    except (ValueError, OSError) as exc:
        print(f"synapse encrypt-key escrow-recover: {exc}")
        return CLI_USAGE_ERROR
    print(f"recovered at-rest key (owner-only, 32 bytes): {written}")
    return 0


def _add_recover_parser(nested: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``escrow-recover`` subcommand."""
    escrow_recover = nested.add_parser(
        "escrow-recover",
        help="Recover an at-rest or row-MAC key from integrity-verified threshold shares.",
    )
    escrow_recover.add_argument(
        "--share",
        action="append",
        required=True,
        help="Path to an escrow share file (repeat; supply at least threshold shares).",
    )
    escrow_recover.add_argument(
        "--manifest",
        help="Optional operator escrow-manifest.json to cross-check share digests and fingerprint.",
    )
    escrow_recover.add_argument(
        "--allow-unverified-v1-escrow",
        action="store_true",
        help="Explicitly allow recovering legacy v1 shares (requires --expected-key-fingerprint).",
    )
    escrow_recover.add_argument(
        "--expected-key-fingerprint",
        help=(
            "Out-of-band 64-hex fingerprint to verify recovery: for v2 shares pass the "
            "domain-separated key_fingerprint_sha256 printed by escrow-split; for legacy v1 "
            "shares (with --allow-unverified-v1-escrow) pass the raw SHA-256 of the key."
        ),
    )
    escrow_recover.add_argument(
        "--out",
        required=True,
        help="Destination key file (must not already exist).",
    )
    escrow_recover.set_defaults(func=_cmd_escrow_recover)


def add_escrow_parsers(nested: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``escrow-split`` and ``escrow-recover`` subcommands."""
    escrow_split = nested.add_parser(
        "escrow-split",
        help="Split an at-rest or row-MAC key into integrity-protected Shamir escrow shares.",
    )
    escrow_split.add_argument(
        "--key",
        required=True,
        help="Owner-only raw 32-byte key file (or <db>.rowmac.key with --key-kind row_mac_key).",
    )
    escrow_split.add_argument(
        "--key-kind",
        choices=(ESCROW_KEY_KIND_AT_REST_DEK, ESCROW_KEY_KIND_ROW_MAC_KEY),
        default=ESCROW_KEY_KIND_AT_REST_DEK,
        help="Kind of key file being escrowed (default: at_rest_dek).",
    )
    escrow_split.add_argument(
        "--threshold",
        type=int,
        required=True,
        help="Minimum number of shares required to recover the key (at least 2).",
    )
    escrow_split.add_argument(
        "--shares",
        type=int,
        required=True,
        help="Total number of shares to issue (>= threshold, <= 255).",
    )
    escrow_split.add_argument(
        "--out-dir",
        required=True,
        help="Directory for share-NN.json files and escrow-manifest.json (created if needed).",
    )
    escrow_split.set_defaults(func=_cmd_escrow_split)
    _add_recover_parser(nested)
