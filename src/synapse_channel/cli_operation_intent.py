# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — write the intent of a declared operation to a file
"""``synapse operation intent``: fetch the exact text that an approval will name.

An approval of an operation names the SHA-256 of its intent. The command asks the
hub for the canonical text of that intent, computes the digest itself, and writes
the text to a new file only when the two agree. The file holds those bytes and
nothing else, so ``sha256sum`` prints the digest that ``synapse approval decide
--subject sha256:<digest>`` takes. An existing file is never replaced.

A hub refuses an intent with characters that a terminal acts on or does not show. An
older hub kept them, so the command names each one it finds: on a screen such a file
can read as another text than the one the digest covers.

The hub answers a holder of ``operation-read``, ``operation-evidence`` or
``operation-seal`` on the task.

Exit codes: 0 the file is written; 1 the hub gives no intent, or its text has
another digest; 2 no verdict (the hub is unreachable or silent); 4 the hub does
not know the request or cannot send an intent; 5 the file could not be written.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from synapse_channel.cli_hub_request import UNSUPPORTED_BY_HUB, answer_word, ask_hub
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.owner_only_output import write_new_owner_only_text
from synapse_channel.core.protocol import MessageType
from synapse_channel.terminal_text import terminal_text, unshown_characters

EXIT_WRITTEN = 0
EXIT_REFUSED = 1
EXIT_NO_VERDICT = 2
EXIT_UNSUPPORTED = 4
EXIT_UNWRITABLE = 5


def _refused(why: str, code: int = EXIT_REFUSED) -> int:
    """Print why no file was written and return ``code``."""
    print(f"no intent written: {terminal_text(why)}")
    return code


def report_intent(answer: dict[str, Any], out: Path, *, json_output: bool = False) -> int:
    """Write the intent that an answer of the hub carries, or say why there is none.

    Parameters
    ----------
    answer : dict[str, Any]
        The hub's ``operation_state_result``, or its error.
    out : Path
        New file for the canonical text.
    json_output : bool, default=False
        Print the digest, the file, the characters that a terminal does not show and
        the latest approval as JSON.

    Returns
    -------
    int
        The command's exit code; ``0`` only when the file is written.
    """
    if answer_word(answer) == UNSUPPORTED_BY_HUB:
        return _refused("this hub does not know operation_state", EXIT_UNSUPPORTED)
    if answer.get("status") != "accepted":
        return _refused(str(answer.get("payload") or "the hub refused"))
    if "intent_json" not in answer:
        return _refused("this hub is too old to send an intent", EXIT_UNSUPPORTED)
    if answer.get("intent_refusal"):
        return _refused(f"the hub gives none ({answer['intent_refusal']})")
    text, digest = str(answer["intent_json"]), str(answer.get("intent_sha256") or "")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != digest:
        return _refused(f"the text does not have the declared digest {digest}")
    try:
        write_new_owner_only_text(out, text)
    except OSError as failed:
        return _refused(f"{failed.filename or out}: {failed.strerror}", EXIT_UNWRITABLE)
    unshown = unshown_characters(text)
    if json_output:
        document = {
            "intent_sha256": digest,
            "file": str(out),
            "unshown_characters": list(unshown),
            "approval": answer.get("approval"),
        }
        print(json.dumps(document, indent=2, sort_keys=True))
        return EXIT_WRITTEN
    print(f"intent sha256:{digest} written to {terminal_text(str(out))}")
    if unshown:
        print(f"it holds characters a terminal does not show: {', '.join(unshown)}")
    return EXIT_WRITTEN


async def _fetch(args: argparse.Namespace) -> int:
    """Ask the hub for the operation with its intent and write what it gives."""
    request_id = uuid.uuid4().hex
    outcome = await ask_hub(
        uri=args.uri,
        actor=args.name,
        message_type=MessageType.OPERATION_STATE,
        fields={
            "task_id": args.task,
            "operation_id": args.operation_id,
            "with_intent": True,
            "request_id": request_id,
        },
        answers=lambda data: (
            data.get("type") == MessageType.OPERATION_STATE_RESULT
            and data.get("request_id") == request_id
        ),
        token=args.token,
        ready_timeout=args.ready_timeout,
        result_timeout=args.timeout,
    )
    if outcome.reply is None:
        return _refused(outcome.failure or "the hub returned no answer", EXIT_NO_VERDICT)
    return report_intent(outcome.reply, Path(args.out).expanduser(), json_output=args.json)


def cmd_intent(args: argparse.Namespace) -> int:
    """Dispatch ``synapse operation intent``."""
    return asyncio.run(_fetch(args))


def add_intent_parser(
    actions: _SubParsers, add_common: Callable[[argparse.ArgumentParser], None]
) -> None:
    """Register ``synapse operation intent``.

    Parameters
    ----------
    actions : _SubParsers
        The ``synapse operation`` action group.
    add_common : Callable[[argparse.ArgumentParser], None]
        Adds the arguments every action on one task shares.
    """
    parser = actions.add_parser(
        "intent", help="Write the exact intent of an operation to a file, to read before approving."
    )
    add_common(parser)
    parser.add_argument("--operation-id", required=True, help="The declared operation.")
    parser.add_argument("--out", required=True, help="New file for the canonical text.")
    parser.set_defaults(func=cmd_intent)
