# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — admit an attempt, keep its result and read its settlement on the live hub
"""``synapse operation admit``, ``retain``, ``withdraw`` and ``settlement``.

An attempt whose effect was observed is settled in two steps, by two parties that
took no part in the operation. ``admit`` records that the evidence of the attempt
was judged: ``admitted``, or ``refused`` with a reason in one word. ``retain``
records that the result of an admitted attempt is kept, and where. ``withdraw``
takes that back. ``settlement`` reads what the hub's journal says about the
attempt and changes nothing.

``admit`` names the evidence bundle and the statement of the judge by their
digests. The hub opens neither document; it keeps the two digests under the
authenticated name of the caller.

The three writing commands need a credential that proves the name of the caller (a
``--token`` that names the seat, or an enrolled key) and the grant
``operation-admit`` or ``operation-custody`` on the task. Each carries a request
key. Without ``--idem-key`` the command makes a new one and prints it, so
that a request whose answer was lost can be asked again with the same key. The
hub then returns the stored answer. A refusal is not stored.

Exit codes: 0 the row is recorded, now or earlier, or the attempt that
``settlement`` read is eligible; 1 any other answer; 2 no verdict (hub
unreachable or silent); 4 the hub does not know the request.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from collections.abc import Callable
from typing import Any

from synapse_channel.cli_hub_request import (
    UNSUPPORTED_BY_HUB,
    answer_word,
    ask_hub,
    live_part,
)
from synapse_channel.cli_messaging_types import AgentFactory
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.settlement_requests import VERDICT_ADMITTED, VERDICT_REFUSED
from synapse_channel.terminal_text import terminal_text

EXIT_RECORDED = 0
EXIT_REFUSED = 1
EXIT_NO_VERDICT = 2
EXIT_UNSUPPORTED = 4

_RECORDED = ("recorded", "already_recorded")
_ENVELOPE = frozenset({"type", "sender", "target", "payload", "timestamp", "live", "hub_id"})
"""What a frame carries for its delivery; the command prints the rest of an answer."""


async def request_settlement(
    *,
    uri: str,
    actor: str,
    message_type: str,
    fields: dict[str, Any],
    token: str | None,
    ready_timeout: float,
    result_timeout: float,
    json_output: bool,
    agent_factory: AgentFactory = SynapseAgent,
) -> int:
    """Send one settlement request as ``actor`` and print the hub's answer.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    actor : str
        Identity to connect as.
    message_type : str
        ``operation_admission``, ``operation_custody``,
        ``operation_custody_withdrawal`` or ``operation_settlement``.
    fields : dict[str, Any]
        The request fields; a writing request includes its ``idem_key``.
    token : str | None
        Credential of the hub, which every writing request needs.
    ready_timeout : float
        Seconds to wait for the hub to become ready.
    result_timeout : float
        Seconds to wait for the answer.
    json_output : bool
        Print the answer as JSON.
    agent_factory : AgentFactory, default=SynapseAgent
        Client factory; injectable for testing.

    Returns
    -------
    int
        The command's exit code.
    """
    key = str(fields.get("idem_key") or "")
    outcome = await ask_hub(
        uri=uri,
        actor=actor,
        message_type=message_type,
        fields=fields,
        answers=lambda data: (
            data.get("type") == MessageType.OPERATION_SETTLEMENT_RESULT
            and data.get("request") == message_type
            and data.get("request_key") == key
        ),
        token=token,
        ready_timeout=ready_timeout,
        result_timeout=result_timeout,
        agent_factory=agent_factory,
    )
    if outcome.reply is None:
        print(terminal_text(outcome.failure) if outcome.failure else _silence(message_type, key))
        _print_key(key)
        return EXIT_NO_VERDICT
    return _report(outcome.reply, message_type, fields, json_output=json_output)


def _silence(message_type: str, key: str) -> str:
    """Return what is known when the hub gave no answer in time."""
    recorded = " and may have recorded it" if key else ""
    return f"{_named(message_type)} unconfirmed: the hub returned no answer{recorded}"


def _named(message_type: str) -> str:
    return message_type.replace("_", " ")


def _print_key(key: str) -> None:
    if key:
        print(f"request key: {key}")


def _rendered(result: dict[str, Any], message_type: str, fields: dict[str, Any]) -> dict[str, Any]:
    """Return the answer as the command prints it."""
    named = {name: value for name, value in result.items() if name not in _ENVELOPE}
    return {
        **(named if result.get("type") != MessageType.ERROR else {}),
        "request": message_type,
        "answer": answer_word(result),
        "detail": str(result.get("payload") or ""),
        "operation_id": fields["operation_id"],
        "attempt_id": fields["attempt_id"],
        "request_key": str(fields.get("idem_key") or ""),
        "replayed": bool(live_part(result).get("replayed", False)),
    }


def _status_lines(rendered: dict[str, Any]) -> list[str]:
    """Return what the journal says about the attempt, one fact in each line."""
    admission = str(rendered.get("admission_sha256") or "none")
    observed = rendered.get("observation_disposition") or "none"
    return [
        f"attempt state: {rendered.get('attempt_state')}",
        f"latest observation: {observed} at journal seq {rendered.get('observation_seq')}",
        f"admission rows: {rendered.get('admission_index')}, latest {admission}",
        f"custody: {rendered.get('custody_disposition') or 'none'}",
    ]


def _report(
    result: dict[str, Any], message_type: str, fields: dict[str, Any], *, json_output: bool
) -> int:
    """Print one answer and return the exit code."""
    rendered = _rendered(result, message_type, fields)
    answer = rendered["answer"]
    if json_output:
        print(json.dumps(rendered, indent=2, sort_keys=True))
    else:
        replay = " (repeated request)" if rendered["replayed"] else ""
        print(
            f"{_named(message_type)} {terminal_text(answer)} for attempt "
            f"{terminal_text(rendered['attempt_id'])} of "
            f"{terminal_text(rendered['operation_id'])}{replay}: "
            f"{terminal_text(rendered['detail'])}"
        )
        if answer in _RECORDED:
            print(f"journal seq: {rendered.get('seq')}")
            print(f"admission digest: {terminal_text(str(rendered.get('admission_sha256')))}")
        if answer == "status":
            print("\n".join(terminal_text(line) for line in _status_lines(rendered)))
        _print_key(rendered["request_key"])
    if answer == UNSUPPORTED_BY_HUB:
        return EXIT_UNSUPPORTED
    settled = answer == "status" and rendered.get("eligible") is True
    return EXIT_RECORDED if settled or answer in _RECORDED else EXIT_REFUSED


def _run(args: argparse.Namespace, message_type: str, fields: dict[str, Any]) -> int:
    named = {"operation_id": args.operation_id, "attempt_id": args.attempt_id}
    return asyncio.run(
        request_settlement(
            uri=args.uri,
            actor=args.name,
            message_type=message_type,
            fields={**named, **fields},
            token=args.token,
            ready_timeout=args.ready_timeout,
            result_timeout=args.timeout,
            json_output=args.json,
        )
    )


def _writing(args: argparse.Namespace, **fields: Any) -> dict[str, Any]:
    """Return the fields every writing request has, together with ``fields``."""
    return {"task_id": args.task, "idem_key": args.idem_key or uuid.uuid4().hex, **fields}


def cmd_admit(args: argparse.Namespace) -> int:
    """Dispatch ``synapse operation admit``."""
    fields = _writing(
        args,
        verdict=args.verdict,
        reason=args.reason,
        observation_seq=args.observation_seq,
        admission_index=args.admission_index,
        parent_generation=args.parent_generation,
        evidence_bundle_sha256=args.evidence_bundle_sha256,
        statement_sha256=args.statement_sha256,
    )
    return _run(args, MessageType.OPERATION_ADMISSION, fields)


def cmd_retain(args: argparse.Namespace) -> int:
    """Dispatch ``synapse operation retain``."""
    fields = _writing(
        args,
        admission_sha256=args.admission_sha256,
        candidate_id=args.candidate_id,
        custody_id=args.custody_id,
        manifest_sha256=args.manifest_sha256,
        request_sha256=args.request_sha256,
    )
    return _run(args, MessageType.OPERATION_CUSTODY, fields)


def cmd_withdraw(args: argparse.Namespace) -> int:
    """Dispatch ``synapse operation withdraw``."""
    fields = _writing(args, admission_sha256=args.admission_sha256, reason=args.reason)
    return _run(args, MessageType.OPERATION_CUSTODY_WITHDRAWAL, fields)


def cmd_settlement(args: argparse.Namespace) -> int:
    """Dispatch ``synapse operation settlement``."""
    return _run(args, MessageType.OPERATION_SETTLEMENT, {})


def _add_attempt(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--operation-id", required=True, help="The declared operation.")
    parser.add_argument(
        "--attempt-id", required=True, help="The attempt, as the hub named it when it opened it."
    )


def _add_key(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--idem-key",
        default=None,
        help="Repeat a request whose answer was lost; by default a new key is made and printed.",
    )


def _add_admit_parser(
    actions: _SubParsers, add_common: Callable[[argparse.ArgumentParser], None]
) -> None:
    parser = actions.add_parser(
        "admit", help="Record the judgement of an attempt's evidence; needs operation-admit."
    )
    add_common(parser)
    _add_attempt(parser)
    parser.add_argument(
        "--verdict", required=True, choices=(VERDICT_ADMITTED, VERDICT_REFUSED), help="The verdict."
    )
    parser.add_argument(
        "--reason",
        default="",
        help="With refused: why, in one lower-case word such as evidence_incomplete.",
    )
    parser.add_argument(
        "--observation-seq",
        required=True,
        type=int,
        help="The journal seq of the latest verification that names the attempt.",
    )
    parser.add_argument(
        "--admission-index",
        type=int,
        default=0,
        help="0 for the first verdict, 1 for the one correction.",
    )
    parser.add_argument(
        "--parent-generation",
        type=int,
        default=0,
        help="The rule generation of the hub; 0 while no compiled rules govern it.",
    )
    parser.add_argument(
        "--evidence-bundle-sha256",
        required=True,
        help="The bundle_digest of the judged evidence bundle, not the digest of its file.",
    )
    parser.add_argument(
        "--statement-sha256", required=True, help="The digest of the judge's signed envelope."
    )
    _add_key(parser)
    parser.set_defaults(func=cmd_admit)


def _add_custody_parsers(
    actions: _SubParsers, add_common: Callable[[argparse.ArgumentParser], None]
) -> None:
    retain = actions.add_parser(
        "retain",
        help="Record that the result of an admitted attempt is kept; needs operation-custody.",
    )
    withdraw = actions.add_parser(
        "withdraw", help="Take back the custody of an attempt; needs operation-custody."
    )
    for parser in (retain, withdraw):
        add_common(parser)
        _add_attempt(parser)
        parser.add_argument(
            "--admission-sha256",
            required=True,
            help="The digest of the admission that the custody belongs to.",
        )
    retain.add_argument(
        "--candidate-id", required=True, help="The kept result: commit: and its 40 digits."
    )
    retain.add_argument(
        "--custody-id", required=True, help="The keeper's own name: result- and 32 digits."
    )
    retain.add_argument(
        "--manifest-sha256", required=True, help="The digest of the keeper's manifest."
    )
    retain.add_argument(
        "--request-sha256", required=True, help="The digest of the request to the keeper."
    )
    withdraw.add_argument("--reason", required=True, help="Why, in 1 to 512 characters.")
    for parser in (retain, withdraw):
        _add_key(parser)
    retain.set_defaults(func=cmd_retain)
    withdraw.set_defaults(func=cmd_withdraw)


def add_settlement_parsers(
    actions: _SubParsers,
    add_common: Callable[[argparse.ArgumentParser], None],
    add_connection: Callable[[argparse.ArgumentParser], None],
) -> None:
    """Register ``synapse operation admit``, ``retain``, ``withdraw`` and ``settlement``.

    Parameters
    ----------
    actions : _SubParsers
        The ``synapse operation`` action group.
    add_common : Callable[[argparse.ArgumentParser], None]
        Adds the task, identity and connection arguments of an action on one task.
    add_connection : Callable[[argparse.ArgumentParser], None]
        Adds the identity and connection arguments alone.
    """
    _add_admit_parser(actions, add_common)
    _add_custody_parsers(actions, add_common)
    settlement = actions.add_parser(
        "settlement", help="Read whether an attempt is eligible for settlement, and why not."
    )
    add_connection(settlement)
    _add_attempt(settlement)
    settlement.set_defaults(func=cmd_settlement)
