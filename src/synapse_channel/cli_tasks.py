# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — shared task-plan write CLI commands (task declare/update/progress)
"""The shared task-plan write ``synapse task`` subcommands.

These commands mutate the hub's shared blackboard rather than reading it or
exchanging chat: ``task declare`` posts a task, ``task update`` changes its
status or suggested owner, and ``task progress`` appends a progress note. Each
connects, performs one write, prints the hub's confirmation, and exits. They
reuse :func:`synapse_channel.cli_queries._query_hub` — the same connect → request
→ poll → render flow the read-only queries use — since a write is just a request
whose reply is the hub's confirmation broadcast. They are grouped here, apart
from the read-only queries and the messaging commands, so each module stays one
responsibility; :func:`add_parsers` registers the ``task`` subparser and its
declare/update/progress subcommands on the top-level CLI.

The write helpers take an injectable agent factory so the dispatch and the client
flows are unit-testable without a live hub.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from synapse_channel.cli_json_object import read_json_object
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.cli_queries import _query_hub
from synapse_channel.client.agent import SynapseAgent, default_hub_uri
from synapse_channel.core.identity_namespace import project_of
from synapse_channel.core.ledger import progress_note_refusal
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.task_causality import (
    TaskCausalParent,
    TaskCausalParentInputError,
    parse_task_causal_parent_ref,
)

AgentFactory = Callable[..., SynapseAgent]


async def _task_action(
    *,
    uri: str,
    name: str,
    token: str | None,
    confirm_type: str,
    send: Callable[[SynapseAgent], Awaitable[None]],
    render: Callable[[dict[str, Any]], str],
    agent_factory: AgentFactory = SynapseAgent,
    attempts: int = 60,
    ready_timeout: float = 5.0,
) -> int:
    """Connect, run one blackboard write, print the hub's confirmation, and exit.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    name : str
        Display name of the author.
    token : str | None
        Shared-secret token for a secured hub.
    confirm_type : str
        Message type the hub broadcasts to confirm the write.
    send : Callable[[SynapseAgent], Awaitable[None]]
        Coroutine that performs the write on the connected agent.
    render : Callable[[dict[str, Any]], str]
        Formats the confirmation message into a line for stdout.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the client agent; injectable for testing.
    attempts : int, default=60
        Number of confirmation polling attempts.
    ready_timeout : float, default=5.0
        Seconds to wait for connection readiness.

    Returns
    -------
    int
        ``0`` once the confirmation is printed, ``1`` when the hub is
        unreachable, refuses the write, or does not confirm it before the
        response deadline. A missing confirmation does not prove the write
        failed; inspect the board before retrying. No write is retried here.
    """
    return await _query_hub(
        uri=uri,
        name=name,
        token=token,
        agent_factory=agent_factory,
        response_type=confirm_type,
        request=send,
        render=lambda data: print(render(data)),
        attempts=attempts,
        ready_timeout=ready_timeout,
        surface_error=True,
    )


def declare_scope(project: str | None, name: str) -> tuple[str, str]:
    """Return the explicit project and the create-only default.

    An explicit ``--project`` is the task's scope. An omitted project sends
    the namespace of a ``PROJECT/name`` identity as ``default_project``. A
    bare identity sends neither, so a new task stays unscoped. The hub
    applies the default only when it creates the task.
    """
    explicit = project.strip() if isinstance(project, str) else ""
    if explicit:
        return explicit, ""
    return "", project_of(name)


def _cmd_task_declare(
    args: argparse.Namespace, *, agent_factory: AgentFactory = SynapseAgent
) -> int:
    """Declare a task on the shared blackboard."""
    project, default_project = declare_scope(
        getattr(args, "project", None), getattr(args, "name", "") or ""
    )
    deps = tuple(args.depends_on) if args.depends_on else ()
    intake_file: Path | None = getattr(args, "intake_doc", None)
    try:
        intake = None if intake_file is None else read_json_object(intake_file, "document")
    except (OSError, ValueError) as exc:
        print(
            f"task declare refused: cannot read the intake document: {type(exc).__name__}",
            file=sys.stderr,
        )
        return 2

    async def send(agent: SynapseAgent) -> None:
        await agent.post_task(
            args.task_id,
            title=args.title,
            depends_on=deps,
            project=project,
            default_project=default_project,
            expected_version=getattr(args, "expected_version", None),
            causal_parent=getattr(args, "causal_parent", None),
            idem_key=getattr(args, "idem_key", None),
            plan_item=getattr(args, "plan_item", None) or "",
            intake_doc=intake,
        )

    def render(msg: dict[str, Any]) -> str:
        task = msg.get("task", {})
        deps_txt = ", ".join(task.get("depends_on", [])) or "none"
        return f"declared {task.get('task_id')} — {task.get('title')} (deps: {deps_txt})"

    return asyncio.run(
        _task_action(
            uri=args.uri,
            name=args.name,
            token=args.token,
            confirm_type=MessageType.LEDGER_TASK_POSTED,
            send=send,
            render=render,
            agent_factory=agent_factory,
        )
    )


def _cmd_task_update(
    args: argparse.Namespace, *, agent_factory: AgentFactory = SynapseAgent
) -> int:
    """Update a blackboard task's status or suggested owner."""

    async def send(agent: SynapseAgent) -> None:
        await agent.update_ledger_task(
            args.task_id,
            status=args.status,
            suggested_owner=args.suggested_owner,
            project=getattr(args, "project", None),
            expected_version=getattr(args, "expected_version", None),
            causal_parent=getattr(args, "causal_parent", None),
            idem_key=getattr(args, "idem_key", None),
        )

    def render(msg: dict[str, Any]) -> str:
        task = msg.get("task", {})
        return f"updated {task.get('task_id')} -> status={task.get('status')}"

    return asyncio.run(
        _task_action(
            uri=args.uri,
            name=args.name,
            token=args.token,
            confirm_type=MessageType.LEDGER_TASK_UPDATED,
            send=send,
            render=render,
            agent_factory=agent_factory,
        )
    )


def _cmd_task_progress(
    args: argparse.Namespace, *, agent_factory: AgentFactory = SynapseAgent
) -> int:
    """Post a progress note against a task on the blackboard.

    A note longer than the hub accepts is refused here, before connecting, with
    exit status 2.
    """
    too_long = progress_note_refusal(args.text)
    if too_long is not None:
        print(too_long, file=sys.stderr)
        return 2

    async def send(agent: SynapseAgent) -> None:
        await agent.post_progress(
            args.task_id,
            args.text,
            kind=args.kind,
            idem_key=getattr(args, "idem_key", None),
        )

    def render(msg: dict[str, Any]) -> str:
        note = msg.get("note", {})
        task_id = note.get("task_id") or args.task_id
        return f"posted {note.get('kind', args.kind)} on {task_id}: {note.get('text', args.text)}"

    return asyncio.run(
        _task_action(
            uri=args.uri,
            name=args.name,
            token=args.token,
            confirm_type=MessageType.LEDGER_PROGRESS_POSTED,
            send=send,
            render=render,
            agent_factory=agent_factory,
        )
    )


def _cmd_task_help(args: argparse.Namespace) -> int:
    """Print usage when ``synapse task`` is run without an action."""
    del args
    print("Usage: synapse task {declare|update|progress} <task_id> ... (see synapse task -h)")
    return 1


def _parse_causal_parent(value: str) -> TaskCausalParent:
    """Parse a reference while keeping unexpected diagnostics out of stderr."""
    try:
        return parse_task_causal_parent_ref(value)
    except TaskCausalParentInputError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    except Exception as exc:
        raise argparse.ArgumentTypeError("causal parent validation failed") from exc


def _add_causal_parent(parser_: argparse.ArgumentParser) -> None:
    """Register a parent reference with authored refusals and fixed fault text."""
    parser_.add_argument(
        "--causal-parent",
        type=_parse_causal_parent,
        default=None,
        metavar="HUB_ID:SEQ:SHA256",
        help="Content-bound observed task event this write follows.",
    )


def _add_task_common(parser_: argparse.ArgumentParser) -> None:
    """Register where the hub is, who asks, and the retry key."""
    parser_.add_argument("--uri", default=default_hub_uri())
    parser_.add_argument("--name", default="USER")
    parser_.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    parser_.add_argument(
        "--idem-key",
        default=None,
        help="Stable retry key; changed-payload reuse is refused on a durable hub.",
    )


def _add_declare_parser(task_sub: _SubParsers) -> None:
    """Register ``task declare``."""
    declare = task_sub.add_parser("declare", help="Declare a task on the blackboard.")
    declare.add_argument("task_id")
    declare.add_argument("--title", default="")
    declare.add_argument(
        "--depends-on",
        action="append",
        default=None,
        help="Task id this one depends on (repeatable).",
    )
    declare.add_argument(
        "--project",
        default=None,
        help=(
            "Defaults to the project of a PROJECT/name identity when the task "
            "is created; on a re-declare an omitted project keeps the task's "
            "scope."
        ),
    )
    declare.add_argument(
        "--expected-version",
        type=int,
        default=None,
        help="Compare-and-set guard: refuse unless the board version matches.",
    )
    declare.add_argument(
        "--plan-item", default=None, help="Item of a plan that the task carries out (set once)."
    )
    declare.add_argument(
        "--intake-doc",
        type=Path,
        default=None,
        metavar="FILE",
        help=(
            "JSON document that registered the work; the hub keeps its digest with "
            "--plan-item, and nothing changes the pair afterwards."
        ),
    )
    _add_causal_parent(declare)
    _add_task_common(declare)
    declare.set_defaults(func=_cmd_task_declare)


def _add_update_parser(task_sub: _SubParsers) -> None:
    """Register ``task update``."""
    update = task_sub.add_parser("update", help="Update a task's status or suggested owner.")
    update.add_argument("task_id")
    update.add_argument("--status", default=None, help="New status, e.g. done.")
    update.add_argument("--suggested-owner", default=None)
    update.add_argument("--project", default=None, help="Initial project scope (set once).")
    update.add_argument(
        "--expected-version",
        type=int,
        default=None,
        help="Compare-and-set guard: refuse unless the board version matches.",
    )
    _add_causal_parent(update)
    _add_task_common(update)
    update.set_defaults(func=_cmd_task_update)


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``task`` subparser and its declare/update/progress subcommands."""
    task = subparsers.add_parser("task", help="Declare and update the shared task plan.")
    task.set_defaults(func=_cmd_task_help)
    task_sub = task.add_subparsers(dest="task_command")
    _add_declare_parser(task_sub)
    _add_update_parser(task_sub)

    progress = task_sub.add_parser("progress", help="Post a progress note on a task.")
    progress.add_argument("task_id")
    progress.add_argument("text")
    progress.add_argument("--kind", default="note")
    _add_task_common(progress)
    progress.set_defaults(func=_cmd_task_progress)
