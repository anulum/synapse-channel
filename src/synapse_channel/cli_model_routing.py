# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — offline task-class model guidance
"""Recommend and journal explicit choices for tasks that have yet to start."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import NoReturn

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.allowance_ledger import routing_allowances
from synapse_channel.core.entitlement_store import default_entitlement_store
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.secure_path import SecurePathError, read_owner_only_file_bytes
from synapse_channel.participants.model_catalogue import read_model_catalogue
from synapse_channel.participants.model_catalogue_store import default_model_catalogue_path
from synapse_channel.participants.routing_journal import record_escalation
from synapse_channel.participants.routing_policy import (
    RoutingError,
    read_model_bars,
    read_task_classes,
)
from synapse_channel.participants.routing_recommend import (
    Recommendation,
    RoutingAccount,
    recommend,
    validate_request,
)

_MAX_POLICY_BYTES = 1024 * 1024


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(items)
    if len(data) != len(items):
        raise RoutingError("a routing document repeats a field")
    return data


def _reject_constant(_value: str) -> NoReturn:
    raise RoutingError("routing documents require finite JSON numbers")


def _read(path: Path, purpose: str, *, decimals: bool = False) -> object:
    try:
        contents = read_owner_only_file_bytes(
            path, purpose=purpose, max_bytes=_MAX_POLICY_BYTES, require_single_link=True
        )
        return loads_document(
            contents,
            object_pairs_hook=_unique,
            parse_constant=_reject_constant,
            parse_float=Decimal if decimals else float,
        )
    except (
        OSError,
        SecurePathError,
        UnicodeError,
        json.JSONDecodeError,
        InvalidOperation,
        RecursionError,
    ):
        raise RoutingError(f"could not read a private {purpose} document") from None


def routing_decision_inputs(
    args: argparse.Namespace, *, now: datetime
) -> tuple[Recommendation, dict[str, RoutingAccount]]:
    """Read one current recommendation and its exact allowance projection."""
    directory = default_model_catalogue_path().parent
    config = read_task_classes(
        _read(args.classes or directory / "task-classes.json", "task classes", decimals=True)
    )
    cls = config.classes.get(args.class_id)
    if cls is None:
        raise RoutingError("the requested task class is unregistered")
    validate_request(cls, args.author_vendor, args.risk)
    if cls.runner is not None:
        return recommend(cls, args.author_vendor, {}, None, {}, now, risk=args.risk), {}
    catalogue = read_model_catalogue(
        _read(args.catalogue or default_model_catalogue_path(), "model catalogue")
    )
    bars = read_model_bars(_read(args.bars or directory / "model-bars.json", "model bars"))
    evidence = routing_allowances(
        args.store or default_entitlement_store(), frozenset(config.account_kinds), as_of=now
    )
    accounts = {
        ident: RoutingAccount(config.account_kinds[ident], allowance)
        for ident, allowance in evidence.items()
    }
    return recommend(
        cls, args.author_vendor, accounts, catalogue, bars, now, risk=args.risk
    ), accounts


def _decision(args: argparse.Namespace, *, now: datetime) -> Recommendation:
    return routing_decision_inputs(args, now=now)[0]


def _guard(action: Callable[[argparse.Namespace], int], args: argparse.Namespace) -> int:
    try:
        return action(args)
    except RoutingError as exc:
        print(f"synapse models {args.models_command}: {exc}", file=sys.stderr)
    except (OSError, ValueError):
        print(
            f"synapse models {args.models_command}: invalid or unavailable routing data",
            file=sys.stderr,
        )
    return 2


def _recommend(args: argparse.Namespace) -> int:
    decision = _decision(args, now=datetime.now(UTC))
    if args.json:
        print(json.dumps(decision.to_payload()))
    else:
        _print_decision(decision)
    return 0 if decision.chosen is not None or decision.runner is not None else 3


def _print_decision(decision: Recommendation) -> None:
    if decision.runner is not None:
        print(f"Runner {decision.runner}")
    elif decision.chosen is not None:
        chosen = decision.chosen
        print(
            f"{chosen.provider}/{chosen.model} {chosen.effort} "
            f"({chosen.band} pace) on account {chosen.account_id}"
        )
    else:
        print("No eligible model")
        for row in decision.rejected:
            print(f"{row.provider}/{row.model} {', '.join(row.reasons)}")


def _escalate(args: argparse.Namespace) -> int:
    now = datetime.now(UTC)
    decision = _decision(args, now=now)
    directory = default_entitlement_store().parent.parent / "model-escalations"
    event_id = record_escalation(directory, decision, args.to, args.reason, now=now)
    print(f"Recorded model escalation {event_id}")
    return 0


def add_request_arguments(parser: argparse.ArgumentParser) -> None:
    """Register recommendation inputs shared by the three model commands."""
    parser.add_argument("--class", dest="class_id", required=True, help="Exact task class ID.")
    parser.add_argument("--author-vendor", help="Author vendor for cross-vendor review.")
    parser.add_argument("--risk", choices=("low", "medium", "high"))
    parser.add_argument("--classes", type=Path, help="Private task classes configuration.")
    parser.add_argument("--bars", type=Path, help="Private reviewed model bars.")
    parser.add_argument("--catalogue", type=Path, help="Private sourced model catalogue.")
    parser.add_argument("--store", type=Path, help="Owner-local allowance ledger.")


def add_parsers(commands: _SubParsers) -> None:
    """Register the advisory recommendation and separate escalation journal paths."""
    choose = commands.add_parser("recommend", help="Recommend a model for a new task class.")
    escalate = commands.add_parser("escalate", help="Record an explicit model escalation.")
    for parser in (choose, escalate):
        add_request_arguments(parser)
    choose.add_argument("--json", action="store_true", help="Print the recommendation as JSON.")
    choose.set_defaults(func=lambda args: _guard(_recommend, args))
    escalate.add_argument("--to", required=True, help="Exact provider/model for the escalation.")
    escalate.add_argument("--reason", required=True, help="Reason for the escalation.")
    escalate.set_defaults(func=lambda args: _guard(_escalate, args))
