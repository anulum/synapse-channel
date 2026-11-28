# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — advisory policy-check CLI over a release receipt
"""``synapse policy-check`` — evaluate a release receipt against a policy file.

The command reads a release-receipt JSON (the evidence ``synapse release
--receipt-json`` produces) and a policy file, then prints a deterministic
decision report. A valid advisory evaluation exits ``0``. An enforcement-mode
policy with a ``fail`` decision exits ``1`` when ``--enforce`` opts into that gate.
Invalid or unavailable inputs and commitment/signature processing errors may exit ``2``
in either mode; those failures are not successful advisory reports.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from synapse_channel.cli_policy_signing import load_trust_bundle
from synapse_channel.core.policy_engine import (
    FAIL,
    NOT_APPLICABLE,
    PASS,
    WARN,
    PolicyConfig,
    PolicyDecision,
    PolicyError,
    gate_blocks,
    overall_status,
    policy_config_from_mapping,
    read_policy_mapping,
)
from synapse_channel.core.policy_rules import evaluate_policy
from synapse_channel.core.policy_signing import (
    PolicyProvenance,
    load_policy_document,
    policy_provenance,
)
from synapse_channel.core.receipt_body_signing import ReceiptBodyCheck, check_receipt_body_signature
from synapse_channel.core.receipt_signing import (
    MerkleSignatureCheck,
    ReceiptSigningError,
    check_receipt_merkle_signature,
    load_receipt_verification_key,
)
from synapse_channel.core.release_verification import check_receipt_merkle_commitment

_STATUS_GLYPH = {"pass": "✓", "warn": "!", "fail": "✗", "not_applicable": "·"}  # nosec B105 # status names, not secrets


def _load_receipt(path: str | Path) -> dict[str, Any]:
    """Load a release-receipt JSON file, raising PolicyError on any problem."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise PolicyError(f"receipt file does not exist: {path}") from exc
    try:
        data = json.loads(raw, object_pairs_hook=_unique_keys, parse_constant=_no_constant)
    except json.JSONDecodeError as exc:
        raise PolicyError(f"invalid receipt JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise PolicyError("receipt JSON must be an object")
    return data


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Refuse a JSON object that repeats a key.

    Python keeps the last value and another reader may keep the first, so a
    receipt with a repeated key could show one body and verify another.
    """
    data: dict[str, Any] = {}
    for key, value in pairs:
        if key in data:
            raise PolicyError(f"receipt JSON repeats the key {key!r}")
        data[key] = value
    return data


def _no_constant(name: str) -> Any:
    """Refuse NaN and Infinity, which a signed receipt body never holds."""
    raise PolicyError(f"receipt JSON holds the non-finite constant {name}")


def _print_text_report(report: dict[str, Any]) -> None:
    """Print a human-readable decision report."""
    print(f"policy-check {report['subject']} [{report['mode']}] -> {report['overall']}")
    for decision in report["decisions"]:
        glyph = _STATUS_GLYPH.get(decision["status"], "?")
        print(f"  {glyph} {decision['rule']}: {decision['reason']}")
        if decision["next_action"] and decision["status"] in ("warn", "fail"):
            print(f"      next: {decision['next_action']}")
    policy = report["policy"]
    origin = (
        f"verified, key {policy['key_id']}"
        if policy["verified"]
        else ("signed, not verified" if policy["signed"] else "unsigned")
    )
    print(f"  policy: {policy['digest'] or 'no canonical digest'} ({origin})")
    evidence_verdict = report.get("evidence_verdict")
    if isinstance(evidence_verdict, dict):
        print(f"  evidence_verdict: {evidence_verdict['verdict']}")
        print(f"  receipt_signature: {evidence_verdict['receipt_signature']}")
    if report["blocked"]:
        print("BLOCKED: enforcement policy has at least one failing rule.")


def _merkle_decision(receipt: dict[str, Any], db_path: str, subject: str) -> PolicyDecision:
    """Re-verify the receipt's coordination-log commitment as a policy decision."""
    check = check_receipt_merkle_commitment(receipt, db_path)
    evidence = tuple(
        f"{label}: {value}"
        for label, value in (
            ("recorded root", check.recorded_root),
            ("recomputed root", check.recomputed_root),
        )
        if value
    )
    next_action = ""
    if check.status == "fail":
        next_action = (
            "treat the coordination log (or the receipt) as tampered; audit it with "
            "`synapse merkle root` and `synapse event-query` before trusting the release"
        )
    elif check.status == "not_applicable":
        next_action = "create receipts with `synapse verify-release --merkle-db` to commit the log"
    return PolicyDecision(
        rule="merkle_commitment",
        status=check.status,
        subject=subject,
        reason=check.reason,
        evidence=evidence,
        next_action=next_action,
    )


def _signature_decision(
    receipt: dict[str, Any], key_paths: list[str], subject: str
) -> tuple[PolicyDecision, MerkleSignatureCheck]:
    """Verify the receipt's commitment signature as a policy decision.

    Raises
    ------
    ReceiptSigningError
        When a trusted-key file cannot be loaded — a misconfigured trust anchor
        is a configuration error, never a silently-empty trust set.
    """
    trusted: dict[str, bytes] = {}
    for key_path in key_paths:
        key = load_receipt_verification_key(key_path)
        trusted[key.key_id] = key.public_key
    check = check_receipt_merkle_signature(receipt, trusted_keys=trusted)
    next_action = ""
    if check.status == "fail":
        next_action = (
            "do not trust this receipt's provenance; confirm the signing hub's "
            "verification key (.pub) and re-create the receipt with "
            "`synapse verify-release --merkle-db --signing-key`"
        )
    elif check.status == "not_applicable":
        next_action = (
            "sign receipts with `synapse verify-release --merkle-db --signing-key` "
            "so verifiers can check which hub attested the commitment"
        )
    return (
        PolicyDecision(
            rule="merkle_signature",
            status=check.status,
            subject=subject,
            reason=check.reason,
            evidence=(f"key_id: {check.key_id}",) if check.key_id else (),
            next_action=next_action,
        ),
        check,
    )


def _body_signature_decision(
    receipt: dict[str, Any], trusted: dict[str, bytes], subject: str, *, enforce: bool
) -> tuple[PolicyDecision, ReceiptBodyCheck]:
    """Verify the receipt's body signature as the ``receipt_signature`` rule.

    It runs whenever trusted signing keys are given, whatever the policy names.
    A receipt signed over its commitment only is ``legacy``: a failure under
    ``--enforce`` and a warning otherwise.
    """
    check = check_receipt_body_signature(receipt, trusted_keys=trusted)
    status = {"pass": PASS, "fail": FAIL, "legacy": FAIL if enforce else WARN}.get(
        check.status, NOT_APPLICABLE
    )
    next_action = ""
    if status in (FAIL, WARN):
        next_action = (
            "re-create the receipt with `synapse verify-release --merkle-db --signing-key`, "
            "which signs its body as well as its commitment"
        )
    decision = PolicyDecision(
        rule="receipt_signature",
        status=status,
        subject=subject,
        reason=check.reason,
        evidence=(f"key_id: {check.key_id}",) if check.key_id else (),
        next_action=next_action,
    )
    return decision, check


def _checked_policy(args: argparse.Namespace) -> tuple[PolicyConfig, PolicyProvenance]:
    """Read the policy once and return its configuration and provenance.

    The file is read a single time: the mapping that is verified, and whose
    digest the report carries, is the mapping whose rules are evaluated, so a
    file swapped after verification cannot change the decision. With
    ``--policy-trust-bundle`` only a signed JSON policy from a trusted,
    unrevoked key at or above ``--min-policy-version`` passes; anything else
    raises before a rule is evaluated.
    """
    if args.policy_trust_bundle:
        document = load_policy_document(args.policy)
        provenance = policy_provenance(
            document,
            trust_document=load_trust_bundle(args.policy_trust_bundle),
            min_policy_version=args.min_policy_version,
        )
    else:
        document = read_policy_mapping(args.policy)
        provenance = policy_provenance(document, min_policy_version=args.min_policy_version)
    return policy_config_from_mapping(document), provenance


def _cmd_policy_check(args: argparse.Namespace) -> int:
    """Run ``synapse policy-check`` and return its exit code."""
    try:
        config, provenance = _checked_policy(args)
        receipt = _load_receipt(args.receipt_json)
    except PolicyError as exc:
        print(f"policy-check error: {exc}")
        return 2
    decisions = evaluate_policy(
        receipt,  # type: ignore[arg-type] # JSON is not a ReleaseReceipt
        config,
        subject=args.task,
    )
    signature_check: MerkleSignatureCheck | None = None
    body_check: ReceiptBodyCheck | None = None
    if args.merkle_db:
        try:
            decisions.append(_merkle_decision(receipt, args.merkle_db, args.task))
        except ValueError as exc:
            print(f"policy-check error: {exc}")
            return 2
    if args.trusted_signing_keys:
        try:
            decision, signature_check = _signature_decision(
                receipt, args.trusted_signing_keys, args.task
            )
            decisions.append(decision)
            trusted = {
                key.key_id: key.public_key
                for key in map(load_receipt_verification_key, args.trusted_signing_keys)
            }
            body_decision, body_check = _body_signature_decision(
                receipt, trusted, args.task, enforce=bool(args.enforce)
            )
            decisions.append(body_decision)
        except ReceiptSigningError as exc:
            print(f"policy-check error: {exc}")
            return 2
    blocked = bool(args.enforce) and gate_blocks(decisions, config)
    report = {
        "subject": args.task or str(receipt.get("task_id", "")) or "<unknown>",
        "mode": config.mode,
        "overall": overall_status(decisions),
        "blocked": blocked,
        "decisions": [decision.as_dict() for decision in decisions],
        "policy": provenance.as_dict(),
    }
    if signature_check is not None:
        report["evidence_verdict"] = {
            "verdict": signature_check.verdict.value,
            "receipt_id": str(receipt.get("receipt_id") or ""),
            "key_id": signature_check.key_id,
            "reasons": [signature_check.reason],
            "receipt_signature": body_check.status if body_check is not None else "not_applicable",
        }
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        _print_text_report(report)
    return 1 if blocked else 0


def add_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``policy-check`` subparser."""
    parser = subparsers.add_parser(
        "policy-check",
        help="Evaluate a release receipt against a policy file (advisory by default).",
    )
    parser.add_argument("task", help="Task id / subject label for the report.")
    parser.add_argument("--policy", required=True, help="Policy file (.json or .toml).")
    parser.add_argument(
        "--receipt-json",
        required=True,
        help="Release-receipt JSON file (from 'synapse release --receipt-json').",
    )
    parser.add_argument("--json", action="store_true", help="Emit the decision report as JSON.")
    parser.add_argument(
        "--enforce",
        action="store_true",
        help="Exit non-zero when an enforcement-mode policy has a failing rule.",
    )
    parser.add_argument(
        "--merkle-db",
        default="",
        metavar="FILE",
        help="Hub event store to recompute the receipt's coordination-log commitment "
        "against (written by `synapse verify-release --merkle-db`); adds a "
        "merkle_commitment decision that fails when the committed log prefix changed.",
    )
    parser.add_argument(
        "--trusted-signing-key",
        dest="trusted_signing_keys",
        action="append",
        default=[],
        metavar="FILE",
        help="Trusted hub verification key (.pub from `synapse merkle keygen`); adds a "
        "merkle_signature decision that fails unless a trusted key's signature "
        "verifies over the receipt's commitment. Repeat to trust several hubs.",
    )
    parser.add_argument(
        "--policy-trust-bundle",
        default="",
        metavar="FILE",
        help="Ed25519 trust bundle; the policy must then be a signed JSON policy from a "
        "trusted, unrevoked key, or the command exits 2 before evaluating any rule.",
    )
    parser.add_argument(
        "--min-policy-version",
        type=int,
        default=None,
        metavar="N",
        help="With --policy-trust-bundle, refuse a policy whose policy_version is below N.",
    )
    parser.set_defaults(func=_cmd_policy_check)
