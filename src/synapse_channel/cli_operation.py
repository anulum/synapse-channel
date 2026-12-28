# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — declare an operation and publish its evidence to the live hub
"""``synapse operation declare``, ``outcome``, ``verification``, ``attempt`` and the seal.

Each command connects to the hub as ``--name`` and sends one
``operation_record``. ``declare`` comes from the holder of the live claim,
before the effect, and names the effect's exact identifiers. With
``--intent FILE`` it also carries an authorisation intent statement; the hub
answers with the digest of the intent it kept, which an approval can name.
``outcome``
publishes a ``synapse.execution-outcome.v1`` report, for example the
``--outcome-file`` of ``synapse worker-session`` or the output of its
``--read-outcome``. ``verification`` publishes a
``synapse.result-verification.v1`` record printed by ``synapse verify-result``.
Both evidence commands need the ``operation-evidence`` grant on the hub.
``attempt`` asks the hub to open an attempt before the effect
(:mod:`synapse_channel.cli_operation_attempt`, with its own exit codes).
``state``, ``seal`` and ``unmark`` read an operation's attempts, seal an open
one and remove an applied marker (:mod:`synapse_channel.cli_operation_seal`,
with their own exit codes). ``intent`` writes the exact text of the declared intent
to a file, for the approver (:mod:`synapse_channel.cli_operation_intent`, with its own
exit codes). ``stop`` and ``resume`` stop and resume a scope of
operations (:mod:`synapse_channel.cli_operation_stop`, with its own exit codes).
``level`` sets a scope's autonomy level by hand
(:mod:`synapse_channel.cli_operation_level`, with its own exit codes).
``admit``, ``retain``, ``withdraw`` and ``settlement`` settle an attempt after its
effect was observed (:mod:`synapse_channel.cli_operation_settlement`, with their
own exit codes).

The command never changes the local file; publishing is separate from
producing the record. Exit codes: 0 accepted, 1 refused, 2 no verdict
(hub unreachable or silent), 4 the hub does not know operation records, or it
kept a declaration without the intent it was sent, 5 the local record or
intent could not be read.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import uuid
from pathlib import Path
from typing import Any

from synapse_channel.cli_hub_request import ask_hub
from synapse_channel.cli_messaging_types import AgentFactory
from synapse_channel.cli_operation_attempt import add_attempt_parser
from synapse_channel.cli_operation_intent import add_intent_parser
from synapse_channel.cli_operation_level import add_level_parser
from synapse_channel.cli_operation_report import add_report_parser
from synapse_channel.cli_operation_seal import add_seal_parsers
from synapse_channel.cli_operation_settlement import add_settlement_parsers
from synapse_channel.cli_operation_stop import add_stop_parsers
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.client.agent import SynapseAgent, default_hub_uri
from synapse_channel.core.aef_canonical import canonicalize_json
from synapse_channel.core.protocol import MessageType, loads_document
from synapse_channel.core.result_verification_record import (
    SCHEMA,
    SCHEMA_V2,
    is_valid_verification_attempt_id,
)
from synapse_channel.terminal_text import terminal_text
from synapse_channel.worker_outcome import OPERATION_ID_ENV

EXIT_ACCEPTED = 0
EXIT_REFUSED = 1
EXIT_NO_VERDICT = 2
EXIT_UNSUPPORTED = 4
EXIT_UNREADABLE = 5

_MAX_RECORD_BYTES = 64 * 1024
_UNKNOWN_TYPE_MARKERS = ("unknown message type", "unsupported message type")
_INTENT_NOT_KEPT = "intent_not_kept"


async def publish_operation_record(
    *,
    uri: str,
    actor: str,
    fields: dict[str, Any],
    token: str | None,
    ready_timeout: float,
    result_timeout: float,
    json_output: bool,
    agent_factory: AgentFactory = SynapseAgent,
) -> int:
    """Send one operation record as ``actor`` and print the hub's verdict.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    actor : str
        Identity to connect as.
    fields : dict[str, Any]
        The ``operation_record`` fields; a ``request_id`` is added.
    token : str | None
        Shared-secret token for a secured hub.
    ready_timeout : float
        Seconds to wait for the hub to become ready.
    result_timeout : float
        Seconds to wait for the verdict.
    json_output : bool
        Print the verdict as JSON.
    agent_factory : AgentFactory, default=SynapseAgent
        Client factory; injectable for testing.

    Returns
    -------
    int
        The command's exit code.
    """
    request_id = uuid.uuid4().hex
    outcome = await ask_hub(
        uri=uri,
        actor=actor,
        message_type=MessageType.OPERATION_RECORD,
        fields={**fields, "request_id": request_id},
        answers=lambda data: _is_verdict(data, request_id),
        token=token,
        ready_timeout=ready_timeout,
        result_timeout=result_timeout,
        agent_factory=agent_factory,
    )
    if outcome.reply is None:
        return _no_verdict(outcome.failure)
    return _report(outcome.reply, fields, json_output=json_output)


def _is_verdict(data: dict[str, Any], request_id: str) -> bool:
    """Return whether ``data`` is the hub's verdict on the record ``request_id`` names."""
    return (
        data.get("type") == MessageType.OPERATION_RECORD_RESULT
        and data.get("request_id") == request_id
    )


def _no_verdict(failure: str) -> int:
    """Print why no verdict came and return the exit code."""
    print(
        terminal_text(failure)
        if failure
        else "operation record failed: the hub returned no verdict"
    )
    return EXIT_NO_VERDICT


def _report(result: dict[str, Any], fields: dict[str, Any], *, json_output: bool) -> int:
    """Print one verdict and return the exit code."""
    detail = str(result.get("payload") or "")
    if result.get("type") == MessageType.ERROR:
        unsupported = any(marker in detail.lower() for marker in _UNKNOWN_TYPE_MARKERS)
        rendered: dict[str, Any] = {
            "status": "refused",
            "reason": "unsupported_by_hub" if unsupported else "hub_error",
            "detail": detail or "the hub refused the request",
        }
    else:
        rendered = {
            "status": str(result.get("status") or "refused"),
            "reason": str(result.get("reason") or ""),
            "seq": result.get("seq"),
            "detail": detail,
        }
    rendered.update(
        record=fields["record"], task_id=fields["task_id"], operation_id=fields["operation_id"]
    )
    _check_intent_kept(result, fields, rendered)
    if json_output:
        print(json.dumps(rendered, indent=2, sort_keys=True))
    elif rendered["reason"] == _INTENT_NOT_KEPT:
        print(f"operation declared but {terminal_text(rendered['detail'])}")
    elif rendered["status"] == "accepted":
        kept = f"; intent sha256:{rendered['intent_sha256']}" if "intent_sha256" in rendered else ""
        print(
            f"{rendered['record']} recorded for {rendered['operation_id']} "
            f"at seq {rendered['seq']}{kept}"
        )
    else:
        print(
            f"operation record refused ({rendered['reason']}): {terminal_text(rendered['detail'])}"
        )
    if rendered["reason"] in ("unsupported_by_hub", _INTENT_NOT_KEPT):
        return EXIT_UNSUPPORTED
    return EXIT_ACCEPTED if rendered["status"] == "accepted" else EXIT_REFUSED


def _check_intent_kept(
    result: dict[str, Any], fields: dict[str, Any], rendered: dict[str, Any]
) -> None:
    """Name the kept intent's digest, or mark a declaration kept without its intent.

    A hub that predates authorisation intents ignores the field and accepts the
    declaration alone. The operation id is then used, so the command says so
    instead of reporting a plain success.
    """
    if "intent" not in fields or rendered["status"] != "accepted":
        return
    digest = result.get("intent_sha256")
    if isinstance(digest, str) and len(digest) == 64:
        rendered["intent_sha256"] = digest
        return
    rendered["reason"] = _INTENT_NOT_KEPT
    rendered["detail"] = (
        "the hub kept the declaration without its intent; "
        f"the operation id {fields['operation_id']} is used"
    )


def _read_record(path: Path) -> dict[str, Any]:
    """Read one JSON record file (or ``-`` is not supported) without changing it."""
    with path.open("rb") as handle:
        data = handle.read(_MAX_RECORD_BYTES + 1)
    if len(data) > _MAX_RECORD_BYTES:
        raise ValueError(f"the record is larger than {_MAX_RECORD_BYTES} bytes")
    document = loads_document(data.decode("utf-8"))
    if not isinstance(document, dict):
        raise ValueError("the record is not a JSON object")
    return document


def _read_intent(path: Path) -> dict[str, Any]:
    """Read one intent statement strictly: one JSON object, integers only, no repeated key."""
    with path.open("rb") as handle:
        data = handle.read(_MAX_RECORD_BYTES + 1)
    if len(data) > _MAX_RECORD_BYTES:
        raise ValueError(f"the intent is larger than {_MAX_RECORD_BYTES} bytes")
    document = loads_document(canonicalize_json(data))
    if not isinstance(document, dict):
        raise ValueError("the intent is not a JSON object")
    return document


_CHAINED_DEPLOYMENT_FIELDS = (
    "chain",
    "start_record",
    "base_generation",
    "base_artefact_sha256",
    "artefact_sha256",
    "revision",
)


def _target_field_names(args: argparse.Namespace) -> tuple[str, ...]:
    """Return the exact target option names required by ``args``."""
    if args.effect == "deployment":
        chained = any(getattr(args, name) is not None for name in _CHAINED_DEPLOYMENT_FIELDS[:-1])
        if chained and args.report is not None:
            raise ValueError("a deployment declaration names either --report or --chain, not both")
        return _CHAINED_DEPLOYMENT_FIELDS if chained else ("report", "revision")
    if args.effect == "migration" and args.base_schema_sha256 is not None:
        return ("database", "migration", "base_schema_sha256", "schema_sha256")
    return {
        "file": ("path", "sha256"),
        "git_publication": ("repository", "branch", "revision"),
        "migration": ("database", "migration", "schema_sha256"),
    }[args.effect]


def _effect_target(args: argparse.Namespace) -> dict[str, str]:
    """Return the declared effect's identifiers from the parsed arguments."""
    names = _target_field_names(args)
    missing = [name for name in names if getattr(args, name) is None]
    if missing:
        flags = ", ".join("--" + name.replace("_", "-") for name in missing)
        raise ValueError(f"a {args.effect} declaration needs {flags}")
    return {name: str(getattr(args, name)) for name in names}


def _run(args: argparse.Namespace, fields: dict[str, Any]) -> int:
    """Run one request with the shared connection options."""
    return asyncio.run(
        publish_operation_record(
            uri=args.uri,
            actor=args.name,
            fields=fields,
            token=args.token,
            ready_timeout=args.ready_timeout,
            result_timeout=args.timeout,
            json_output=args.json,
        )
    )


def _cmd_declare(args: argparse.Namespace) -> int:
    """Dispatch ``synapse operation declare``."""
    try:
        target = _effect_target(args)
    except ValueError as exc:
        print(f"operation declare refused: {exc}")
        return EXIT_UNREADABLE
    operation_id = args.operation_id or os.environ.get(OPERATION_ID_ENV, "")
    if not operation_id:
        print(f"operation declare refused: name --operation-id or set {OPERATION_ID_ENV}")
        return EXIT_UNREADABLE
    fields: dict[str, Any] = {
        "record": "declare",
        "task_id": args.task,
        "operation_id": operation_id,
        "epoch": args.epoch,
        "effect": args.effect,
        "effect_target": target,
    }
    if args.budget is not None:
        fields["budget_remaining"] = args.budget
    if args.intent is not None:
        try:
            fields["intent"] = _read_intent(args.intent)
        except (OSError, ValueError) as exc:
            print(f"operation declare refused: cannot read the intent: {type(exc).__name__}")
            return EXIT_UNREADABLE
    return _run(args, fields)


def _cmd_evidence(
    args: argparse.Namespace, record: str, key: str, *, attempt_id: str | None = None
) -> int:
    """Publish one outcome report or verification record file."""
    try:
        document = _read_record(args.file)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"operation {record} refused: cannot read {args.file}: {type(exc).__name__}")
        return EXIT_UNREADABLE
    if attempt_id is not None:
        if not is_valid_verification_attempt_id(attempt_id):
            print("operation verification refused: --attempt-id must be 32 lower-case hex digits")
            return EXIT_UNREADABLE
        existing = document.get("attempt_id")
        if existing is not None and existing != attempt_id:
            print("operation verification refused: --attempt-id differs from the record")
            return EXIT_UNREADABLE
        if document.get("schema") in (SCHEMA, SCHEMA_V2):
            document = {**document, "schema": SCHEMA_V2, "attempt_id": attempt_id}
    operation_id = args.operation_id or document.get("operation_id")
    if not isinstance(operation_id, str) or not operation_id:
        print(f"operation {record} refused: the record names no operation_id")
        return EXIT_UNREADABLE
    fields = {"record": record, "task_id": args.task, "operation_id": operation_id, key: document}
    return _run(args, fields)


def _cmd_outcome(args: argparse.Namespace) -> int:
    """Dispatch ``synapse operation outcome``."""
    return _cmd_evidence(args, "outcome", "report")


def _cmd_verification(args: argparse.Namespace) -> int:
    """Dispatch ``synapse operation verification`` (v1, or v2 when ``--attempt-id`` is given)."""
    return _cmd_evidence(
        args, "verification", "verification", attempt_id=getattr(args, "attempt_id", None)
    )


def _non_negative(text: str) -> int:
    """Parse a non-negative integer."""
    try:
        value = int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{text!r} is not an integer") from exc
    if value < 0:
        raise argparse.ArgumentTypeError("the value must not be negative")
    return value


def _add_common(parser: argparse.ArgumentParser) -> None:
    """Add the arguments every action on one task shares."""
    parser.add_argument("--task", required=True, help="The claimed task the operation belongs to.")
    _add_connection(parser)


def _add_connection(parser: argparse.ArgumentParser) -> None:
    """Add the identity and connection arguments every action shares."""
    parser.add_argument("--name", required=True, help="Identity to act as.")
    parser.add_argument("--uri", default=default_hub_uri())
    parser.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    parser.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    parser.add_argument(
        "--timeout", type=float, default=10.0, help="Seconds to await the hub's verdict."
    )
    parser.add_argument("--json", action="store_true", help="Print the verdict as JSON.")


def add_parsers(subparsers: _SubParsers) -> None:
    """Register every ``synapse operation`` subcommand.

    The subcommands are ``declare``, ``outcome``, ``verification``, ``attempt``, ``state``,
    ``seal``, ``unmark``, ``intent``, ``report``, ``stop``, ``resume``, ``level``,
    ``admit``, ``retain``, ``withdraw`` and ``settlement``.

    Parameters
    ----------
    subparsers : _SubParsers
        The top-level ``synapse`` subcommand group.
    """
    group = subparsers.add_parser(
        "operation",
        help="Declare an operation on a claimed task and publish its outcome and verification.",
    )
    actions = group.add_subparsers(dest="operation_command", required=True)

    _add_declare_parser(actions)
    _add_evidence_parsers(actions)
    add_attempt_parser(actions, _add_common)
    add_seal_parsers(actions, _add_common)
    add_intent_parser(actions, _add_common)
    add_report_parser(actions)
    add_stop_parsers(actions, _add_connection)
    add_level_parser(actions, _add_connection)
    add_settlement_parsers(actions, _add_common, _add_connection)


def _add_declare_parser(actions: _SubParsers) -> None:
    """Register ``declare``: the operation, its epoch, its effect and that effect's identifiers."""
    declare = actions.add_parser("declare", help="Declare an operation before its effect.")
    _add_common(declare)
    declare.add_argument(
        "--operation-id",
        default=None,
        help=f"Unique operation identity; defaults to ${OPERATION_ID_ENV}, which "
        "worker-session sets to the id its outcome report carries.",
    )
    declare.add_argument(
        "--epoch", required=True, type=int, help="The claim's epoch or ownership epoch."
    )
    declare.add_argument(
        "--effect",
        required=True,
        choices=("file", "git_publication", "deployment", "migration"),
        help="The effect the operation will have.",
    )
    for flag, help_text in (
        ("--path", "file: the file the work produces"),
        ("--sha256", "file: the requested content SHA-256"),
        ("--repository", "git_publication: remote name or URL, without credentials"),
        ("--branch", "git_publication: the branch on the remote"),
        ("--revision", "git_publication: full commit; deployment: the deployed revision"),
        ("--report", "deployment: the health report the service writes"),
        ("--chain", "deployment: the generation-chain directory"),
        (
            "--start-record",
            "deployment: the start record the service writes after loading the artefact",
        ),
        ("--base-generation", "deployment: the head generation before the change"),
        (
            "--base-artefact-sha256",
            "deployment: SHA-256 of the base generation's artefact (64 zeros at generation 0)",
        ),
        ("--artefact-sha256", "deployment: SHA-256 of the deployed artefact"),
        ("--database", "migration: the database"),
        ("--migration", "migration: the migration identity"),
        ("--base-schema-sha256", "migration: SHA-256 of the starting schema text"),
        ("--schema-sha256", "migration: SHA-256 of the requested schema text"),
    ):
        declare.add_argument(flag, default=None, help=help_text)
    declare.add_argument(
        "--budget", type=_non_negative, default=None, help="Remaining budget, if one applies."
    )
    declare.add_argument(
        "--intent",
        type=Path,
        default=None,
        help="Authorisation intent statement (JSON); the hub answers with the digest it kept.",
    )
    declare.set_defaults(func=_cmd_declare)


def _add_evidence_parsers(actions: _SubParsers) -> None:
    """Register ``outcome`` and ``verification``, which publish a record file unchanged."""
    for name, help_text, func in (
        ("outcome", "Publish an execution-outcome report file.", _cmd_outcome),
        ("verification", "Publish a result-verification record file.", _cmd_verification),
    ):
        evidence = actions.add_parser(name, help=help_text)
        _add_common(evidence)
        evidence.add_argument("file", type=Path, help="The JSON record; it is not changed.")
        evidence.add_argument(
            "--operation-id", default=None, help="Defaults to the record's own operation_id."
        )
        if name == "verification":
            evidence.add_argument(
                "--attempt-id",
                default=None,
                help="Send a v2 attempt-scoped verification bound to this 32-hex attempt id.",
            )
        evidence.set_defaults(func=func)
