# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — bounded local guardrail regex evaluation
"""Lint regex rules and evaluate them under a hard local process budget."""

from __future__ import annotations

import asyncio
import importlib
import json
import re
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import Any

from synapse_channel.core.protocol import loads_document
from synapse_channel.guardrail_scan import Span
from synapse_channel.guardrail_text import MAX_FINDINGS, CheckError, GuardrailError

MAX_PATTERN = 512
_TIMEOUT_SECONDS = 2.0
_WORKER = Path(__file__).resolve().with_name("guardrail_scan.py")
_REPEATS = {"MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"}


def _reject_nested_repeats(nodes: Any, repeated: bool = False) -> None:
    """Refuse a variable repeat nested inside a repeat before running it."""
    for opcode, value in nodes:
        operation = str(opcode)
        if operation in _REPEATS:
            minimum, maximum, body = value
            if repeated and minimum != maximum:
                raise GuardrailError("nested variable regex repeat")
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


async def _run_worker(request: bytes) -> bytes:
    """Run an isolated script under a deadline and reap it even on failure."""
    process: asyncio.subprocess.Process | None = None
    try:
        async with asyncio.timeout(_TIMEOUT_SECONDS):
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                str(_WORKER),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            output, _ = await process.communicate(request)
    except TimeoutError:
        raise CheckError("regex time limit exceeded") from None
    except (OSError, RuntimeError):
        raise CheckError("regex worker is unavailable") from None
    finally:
        if process is not None and process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.communicate()
    if process is None or process.returncode != 0:
        raise CheckError("regex worker produced no complete result")
    return output


def _worker_output(request: bytes) -> bytes:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_run_worker(request))
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(lambda: asyncio.run(_run_worker(request))).result()


def worker_request(
    pattern: str, text: str, markers: tuple[Span, ...], *, preserve_markers: bool
) -> bytes:
    """Serialise the isolated worker's request: two strings, integer pairs, a flag and a limit.

    The worker runs as ``python -I`` and decodes this with the standard library alone, so
    the request's shape is its depth bound: whatever the pattern and the text hold, they
    are JSON strings, and the request nests at most three levels.
    """
    return json.dumps((pattern, text, markers, preserve_markers, MAX_FINDINGS)).encode()


def regex_spans(
    pattern: str, text: str, markers: tuple[Span, ...], *, preserve_markers: bool
) -> Iterator[Span]:
    """Evaluate a pattern over the input views without invoking the caller's main module."""
    request = worker_request(pattern, text, markers, preserve_markers=preserve_markers)
    output = _worker_output(request)
    try:
        spans = loads_document(output)
    except ValueError:
        raise CheckError("regex worker produced no complete result") from None
    if spans is None:
        raise CheckError("regex finding limit exceeded")
    if not isinstance(spans, list) or len(spans) > MAX_FINDINGS:
        raise CheckError("regex worker produced no complete result")
    for span in spans:
        if (
            not isinstance(span, list)
            or len(span) != 2
            or any(type(bound) is not int for bound in span)
            or not 0 <= span[0] <= span[1] <= len(text)
        ):
            raise CheckError("regex worker produced no complete result")
        yield span[0], span[1]
