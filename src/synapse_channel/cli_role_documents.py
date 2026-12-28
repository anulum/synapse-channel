# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — commands that sign a document with a role key and check it
"""``synapse identity role-sign`` and ``synapse identity role-verify``.

Both work on files and talk to no hub. ``role-verify`` says who signed what. Whether the
root key certified the signer, whether its certificate is still valid and whether the key
was revoked is not checked, and the command says so.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from synapse_channel.cli_parser_types import SubParsers
from synapse_channel.cli_root_keys import run_key_command
from synapse_channel.core.hybrid_keys import read_document
from synapse_channel.core.owner_only_output import write_new_owner_only_text
from synapse_channel.core.role_documents import SignedDocument, check_document, sign_document


def _show(verb: str, signed: SignedDocument, *, trial: bool) -> None:
    if trial:
        print("rehearsal, no verifier will trust it")
    print(f"{verb} {signed.stem}")
    print(f"role {signed.role}")
    print(f"payload sha256:{signed.payload_sha256}")


def _sign(args: argparse.Namespace) -> None:
    document = read_document(Path(args.source))
    envelope, signed = sign_document(Path(args.key), args.payload_type, document)
    write_new_owner_only_text(args.out, json.dumps(envelope, indent=2) + "\n")
    _show("signed by", signed, trial=envelope.get("dry_run") is True)


def _verify(args: argparse.Namespace) -> None:
    envelope, bundle = read_document(Path(args.source)), read_document(Path(args.bundle))
    signed = check_document(envelope, bundle, args.payload_type, trial=args.trial)
    _show("good signature of", signed, trial=args.trial)
    print("not checked: whether the root key certified this key, whether the certificate")
    print("is valid today, and whether the key was revoked")


def add_role_document_parsers(nested: SubParsers) -> None:
    """Register ``synapse identity role-sign`` and ``synapse identity role-verify``.

    Parameters
    ----------
    nested : SubParsers
        The ``identity`` group's subparsers.
    """
    sign = nested.add_parser("role-sign", help="Sign a JSON document with the key of a role.")
    sign.add_argument("--key", required=True, metavar="DIR", help="Folder that role-key made.")
    sign.add_argument("--out", required=True, metavar="FILE", help="New file for the envelope.")
    sign.set_defaults(func=run_key_command, action=_sign)

    check = nested.add_parser("role-verify", help="Check a document that a role key signed.")
    check.add_argument(
        "--bundle", required=True, metavar="FILE", help="Public bundle.json of the signer."
    )
    check.add_argument("--trial", action="store_true", help="Expect a document of a rehearsal.")
    check.set_defaults(func=run_key_command, action=_verify)

    for command, meaning in ((sign, "JSON document to sign."), (check, "The signed envelope.")):
        command.add_argument("--in", dest="source", required=True, metavar="FILE", help=meaning)
        command.add_argument(
            "--payload-type", required=True, metavar="TYPE", help="application/vnd.<name>+json"
        )
