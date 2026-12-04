# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — bounded local guardrail regex evaluation
"""Lint regex rules and evaluate them under a hard local process budget."""

from __future__ import annotations

import importlib
import re
from collections.abc import Iterator
from multiprocessing import get_context
from multiprocessing.connection import Connection
from time import monotonic
from typing import Any

from synapse_channel.guardrail_text import MAX_FINDINGS, CheckError, GuardrailError

MAX_PATTERN = 512
_TIMEOUT_SECONDS = 2.0
_REPEATS = {"MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"}


def _reject_nested_repeats(nodes: Any, repeated: bool = False) -> None:
    """Refuse an unbounded repeat nested inside a repeat before running it."""
    for opcode, value in nodes:
        operation = str(opcode)
        if operation in _REPEATS:
            _minimum, maximum, body = value
            if repeated and str(maximum) == "MAXREPEAT":
                raise GuardrailError("nested unbounded regex repeat")
            _reject_nested_repeats(body, True)
        elif operation == "BRANCH":
            for alternative in value[1]:
                _reject_nested_repeats(alternative, repeated)
        elif operation in {"ASSERT", "ASSERT_NOT", "SUBPATTERN"}:
            _reject_nested_repeats(value[-1], repeated)
        elif operation == "ATOMIC_GROUP":
            _reject_nested_repeats(value, repeated)
        elif operation == "GROUPREF_EXISTS":
            for alternative in value[1:]:
                if alternative is not None:
                    _reject_nested_repeats(alternative, repeated)


def lint_regex(pattern: str, *, sanitize: bool) -> None:
    """Accept compilable patterns and require a nonempty sanitizing match."""
    if not pattern or len(pattern) > MAX_PATTERN:
        raise GuardrailError("regex pattern length is outside the policy limit")
    try:
        re.compile(pattern)
        parser = importlib.import_module("re._parser")
        parsed = parser.parse(pattern)
    except (re.error, OverflowError, RecursionError):
        raise GuardrailError("invalid regex pattern") from None
    _reject_nested_repeats(parsed)
    if sanitize and parsed.getwidth()[0] == 0:
        raise GuardrailError("a sanitizing regex must consume text")


def _worker(sender: Connection, pattern: str, regions: tuple[tuple[int, str], ...]) -> None:
    """Return only bounded integer spans over a private multiprocessing pipe."""
    with sender:
        compiled = re.compile(pattern)
        spans: list[tuple[int, int]] = []
        for start, text in regions:
            for match in compiled.finditer(text):
                if len(spans) >= MAX_FINDINGS:
                    sender.send(None)
                    return
                left, right = match.span()
                spans.append((left + start, right + start))
        sender.send(spans)


def regex_spans(pattern: str, regions: tuple[tuple[int, str], ...]) -> Iterator[tuple[int, int]]:
    """Evaluate one pattern in a spawned worker with a fixed deadline."""
    context = get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_worker, args=(sender, pattern, regions), daemon=True)
    deadline = monotonic() + _TIMEOUT_SECONDS
    with receiver, sender:
        try:
            process.start()
        except (AssertionError, OSError, RuntimeError):
            raise CheckError("regex worker is unavailable") from None
        sender.close()
        try:
            if not receiver.poll(max(0.0, deadline - monotonic())):
                raise CheckError("regex time limit exceeded")
            spans = receiver.recv()
        except (EOFError, OSError):
            raise CheckError("regex worker produced no complete result") from None
        else:
            process.join(timeout=0.25)
        finally:
            if process.is_alive():
                process.kill()
            process.join()
            process.close()
    if spans is None:
        raise CheckError("regex finding limit exceeded")
    yield from spans
