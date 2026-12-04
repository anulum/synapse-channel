# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner-local guardrail CLI commands
"""Run guardrail policies on local input and show digests or sanitized text."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import stat
import sys
from pathlib import Path
from time import time_ns
from uuid import uuid4

from synapse_channel.client.agent import default_hub_uri
from synapse_channel.core.guardrail_record import GuardrailRecordError, parse_guardrail_task
from synapse_channel.core.mcp_config_trust import discover_repository_root
from synapse_channel.core.secret_files import SecretFileError, read_secret_file
from synapse_channel.core.secure_path import SecurePathError, create_owner_only_file
from synapse_channel.guardrail_policy import MAX_POLICY_BYTES, Check, Policy, SecretRule
from synapse_channel.guardrail_record_client import record_guardrail
from synapse_channel.guardrail_rules import secret_thresholds
from synapse_channel.guardrail_text import GuardrailError, utf8
from synapse_channel.guardrails import Verdict, evaluate, read_policy, sanitize
from synapse_channel.hub_feed import FeedUnavailable


def _default_policy() -> Path:
    location = os.environ.get("XDG_CONFIG_HOME")
    directory = Path(location).expanduser() if location else Path.home() / ".config"
    return directory / "synapse-channel" / "guardrails.json"


def _read_input(path: str, limit: int) -> str:
    if path == "-":
        contents = sys.stdin.buffer.read(limit + 1)
    else:
        with Path(path).open("rb") as handle:
            contents = handle.read(limit + 1)
    if len(contents) > limit:
        raise GuardrailError("input exceeds max_bytes")
    return contents.decode("utf-8")


def _publish(path: Path, text: str) -> None:
    """Publish complete private output at a previously unused path."""
    staged = path.parent / f".guardrail-{uuid4().hex}"
    if not create_owner_only_file(staged):
        raise FileExistsError("guardrail output staging file exists")
    try:
        with staged.open("wb") as handle:
            handle.write(utf8(text))
            handle.flush()
            os.fsync(handle.fileno())
        os.link(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def _check_metadata(rule: Check) -> dict[str, object]:
    metadata: dict[str, object] = {"id": rule.id, "kind": rule.kind, "action": rule.action.value}
    if isinstance(rule, SecretRule):
        length, entropy = secret_thresholds(rule.strictness)
        metadata["threshold"] = {"minimum_length": length, "entropy_bits_per_character": entropy}
    return metadata


def _explain(policy: Policy) -> None:
    print(
        json.dumps(
            {
                "policy": policy.name,
                "policy_digest": policy.digest,
                "on_error": policy.on_error,
                "normalize": {
                    "unicode": policy.normalization.unicode,
                    "strip_zero_width": policy.normalization.strip_zero_width,
                    "max_bytes": policy.normalization.max_bytes,
                },
                "checks": [_check_metadata(rule) for rule in policy.checks],
            }
        )
    )


def load_guardrail_policy_file(path: Path) -> Policy:
    """Read an owner-only policy outside a repository."""
    candidate = path.expanduser().absolute()
    for entry in (*reversed(candidate.parents), candidate):
        info = entry.lstat()
        attributes = getattr(info, "st_file_attributes", 0)
        if stat.S_ISLNK(info.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise GuardrailError("guardrail policy path is unavailable")
    parent = Path(os.path.realpath(candidate, strict=True)).parent
    if discover_repository_root(parent) is not None:
        raise GuardrailError("guardrail policy must be outside Git repositories")
    return read_policy(
        read_secret_file(
            candidate,
            flag="guardrail policy",
            require_single_link=True,
            limit=MAX_POLICY_BYTES,
        )
    )


def _record(args: argparse.Namespace, verdict: Verdict) -> bool:
    identity = args.name or os.environ.get("SYN_IDENTITY", "")
    if not identity:
        raise GuardrailError("guardrail recording needs a Synapse identity")
    task = parse_guardrail_task(args.task)
    token = (
        read_secret_file(args.token_file, flag="--token-file")
        if args.token_file is not None
        else os.environ.get("SYNAPSE_TOKEN")
    )
    try:
        return asyncio.run(
            record_guardrail(
                verdict,
                uri=args.uri or default_hub_uri(),
                identity=identity,
                token=token,
                task_id=task,
            )
        )
    except (FeedUnavailable, OSError, TimeoutError):
        return False


def _run(args: argparse.Namespace) -> int:
    policy = load_guardrail_policy_file(args.policy or _default_policy())
    if args.guardrail_command == "explain":
        _explain(policy)
        return 0
    text = _read_input(args.input, policy.normalization.max_bytes)
    milliseconds = time_ns() // 1_000_000
    if args.guardrail_command == "sanitize":
        result = sanitize(policy, text, evaluated_at_ms=milliseconds)
        if result.text is None:
            print("guardrail sanitization could not complete", file=sys.stderr)
            return 3
        if args.output is None:
            sys.stdout.buffer.write(utf8(result.text))
        else:
            _publish(args.output, result.text)
        return 0
    verdict = evaluate(policy, text, evaluated_at_ms=milliseconds)
    if args.task is not None and not args.record:
        raise GuardrailError("--task requires --record")
    if args.record and not _record(args, verdict):
        print("synapse guardrail: hub did not confirm the verdict record", file=sys.stderr)
        return 3
    print(json.dumps(verdict.to_payload()) if args.json else verdict.outcome)
    if verdict.outcome == "error":
        return 3
    return 2 if verdict.outcome == "fail" else 0


def _command(args: argparse.Namespace) -> int:
    try:
        return _run(args)
    except (GuardrailError, GuardrailRecordError) as error:
        print(f"synapse guardrail: {error}", file=sys.stderr)
    except (OSError, SecretFileError, SecurePathError, UnicodeError):
        print("synapse guardrail: local policy, input or output is unavailable", file=sys.stderr)
    return 1


def add_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the three owner-local guardrail commands."""
    parent = subparsers.add_parser("guardrail", help="Check or sanitize local text with a policy.")
    commands = parent.add_subparsers(dest="guardrail_command", required=True)
    check = commands.add_parser("check", help="Return a local policy verdict.")
    clean = commands.add_parser("sanitize", help="Replace findings from sanitizing checks.")
    explain = commands.add_parser("explain", help="Show the policy digest and configured checks.")
    for command in (check, clean, explain):
        command.add_argument("--policy", type=Path, help="Path to the private JSON policy.")
        command.set_defaults(func=_command)
    for command in (check, clean):
        command.add_argument("--input", default="-", help="Read UTF-8 from FILE or '-' for stdin.")
    check.add_argument("--json", action="store_true", help="Print a structured verdict.")
    check.add_argument("--record", action="store_true", help="Record the verdict on the hub.")
    check.add_argument("--task", help="Exact task ID for a recorded verdict.")
    check.add_argument("--uri", help="Hub URI for recording.")
    check.add_argument("--name", help="Recording identity. Defaults to SYN_IDENTITY.")
    check.add_argument("--token-file", type=Path, help="Owner-only hub token file.")
    clean.add_argument("--output", type=Path, help="Write a new private file instead of stdout.")
