# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — qualify verify command
"""Verify a qualification receipt offline against an artefact and a test report."""

from __future__ import annotations

import argparse
import json
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.qualification_receipt import verify_receipt
from synapse_channel.core.signature_suite import SignatureSuiteError, unb64
from synapse_channel.git.git_runtime import GitError, run_git


@dataclass
class _GitOutput:
    """Text captured from git, or a refusal to start it."""

    returncode: int
    stdout: str


def _qualify_git(
    argv: Sequence[str],
    *,
    check: bool,
    capture_output: bool,
    text: bool,
) -> _GitOutput:
    """Run the receipt's read-only Git command with the shared Git deadline."""
    del check, capture_output, text  # The receipt always requests captured text without check.
    resolved = shutil.which("git")
    if resolved is None:
        return _GitOutput(127, "")
    completed = run_git(resolved, Path(argv[2]), list(argv[3:]))
    output = completed.stdout or ""
    return _GitOutput(completed.returncode, output)


def _public_key(path: Path) -> bytes:
    """Read a raw 32-byte key or canonical base64 text."""
    data = path.read_bytes()
    if len(data) == 32:
        return data
    try:
        return unb64(data.decode("ascii").strip(), "public key")
    except (UnicodeDecodeError, SignatureSuiteError) as exc:
        raise ValueError("the public key is not a signature-suite key") from exc


def verify_command(args: argparse.Namespace) -> int:
    """Run ``qualify verify`` and return the process status."""
    try:
        document = loads_document(Path(args.receipt).read_text(encoding="utf-8"))
        report = Path(args.junit).read_bytes()
        public_key = _public_key(Path(args.public_key))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"qualification receipt: {exc}")
        return 2
    try:
        verdict = verify_receipt(
            document,
            artefact=Path(args.artefact),
            report=report,
            public_key=public_key,
            target_platform=args.platform,
            git_runner=_qualify_git,
        )
    except (GitError, OSError) as exc:
        print(f"qualification receipt: {exc}")
        return 1
    if verdict.verified:
        print("qualification receipt: verified")
        return 0
    print(f"qualification receipt: {verdict.reason}")
    return 1


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``qualify`` command."""
    parser = subparsers.add_parser(
        "qualify",
        help="Verify an execution-witnessed qualification receipt.",
    )
    nested = parser.add_subparsers(dest="qualify_command", required=True)
    verify = nested.add_parser("verify", help="Recompute the artefact and the test report.")
    verify.add_argument("receipt", help="Qualification receipt JSON file.")
    verify.add_argument("--artefact", required=True, help="Wheel file or clean git directory.")
    verify.add_argument("--junit", required=True, help="JUnit XML file named by the receipt.")
    verify.add_argument("--public-key", required=True, help="Signature-suite public key file.")
    verify.add_argument("--platform", required=True, help="Operating system being qualified.")
    verify.set_defaults(func=verify_command)
