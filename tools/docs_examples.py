# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — every Python example in the documentation is run or statically checked
"""Collect the fenced Python examples of ``docs/`` and check each by its declared class.

Each ``python`` fence, at any indentation, is preceded on the line directly
above by an HTML comment, which the rendered page does not show:

``<!-- example: runs -->``
    The block runs on its own: a fresh interpreter in isolated mode, with the
    repository's ``src`` first on ``sys.path``, in an empty working directory,
    must exit 0.
``<!-- example: illustrates REASON -->``
    The block is not run. It must compile, top-level ``await`` allowed, and
    every ``synapse_channel`` module and name it imports must exist. ``REASON``
    is one of :data:`ILLUSTRATION_REASONS`.

A fence with no such comment, or with any other text, is refused, so no example
can be added unchecked. A ``runs`` block that names a hub URI with a literal
host (``ws://localhost:8876``, for example) is refused as well: run on a
developer's machine it could act on the live hub there. Nothing here reaches the
network or a hub that the block does not start itself.
"""

from __future__ import annotations

import ast
import importlib
import os
import re
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "ILLUSTRATION_REASONS",
    "Example",
    "ExampleError",
    "check_illustration",
    "collect_examples",
    "run_example",
]

ILLUSTRATION_REASONS = frozenset({"live-hub", "external-store", "fragment", "cli-subprocess"})
"""Why a block is not run: it needs a running hub, needs an existing store or
path, is a fragment that uses names bound elsewhere on the page, or starts the
installed ``synapse`` command against the host."""
RUN_TIMEOUT_SECONDS = 120.0
_OPENING = re.compile(r"^(?P<indent>[ ]*)```python\b")
_MARKER = re.compile(r"^\s*<!--\s*example:\s*(?P<body>.*?)\s*-->\s*$")
_HUB_ADDRESS = re.compile(r"wss?://(?!\{)", re.IGNORECASE)
"""A hub URI with a literal host, in any letter case; a ``runs`` block may not name one."""


class ExampleError(Exception):
    """A documentation example is unclassified, misclassified, or does not hold."""


@dataclass(frozen=True)
class Example:
    """One fenced Python block of a documentation page.

    Attributes
    ----------
    path : pathlib.Path
        The page.
    line : int
        The 1-based line of the opening fence.
    reason : str or None
        ``None`` for a block that runs, otherwise its illustration reason.
    code : str
        The block's source, dedented.
    """

    path: Path
    line: int
    reason: str | None
    code: str

    @property
    def label(self) -> str:
        """Return ``page:line``, the example's identity in messages and test ids."""
        return f"{self.path.as_posix()}:{self.line}"


def _classify(path: Path, line: int, marker: str) -> str | None:
    """Return the reason declared by ``marker``, ``None`` for ``runs``, or refuse it."""
    match = _MARKER.match(marker)
    if match is None:
        raise ExampleError(f"{path.as_posix()}:{line}: python fence has no example comment")
    body = match.group("body")
    if body == "runs":
        return None
    words = body.split()
    if len(words) == 2 and words[0] == "illustrates" and words[1] in ILLUSTRATION_REASONS:
        return words[1]
    raise ExampleError(f"{path.as_posix()}:{line}: unknown example comment {body!r}")


def _page_examples(path: Path) -> Iterator[Example]:
    """Yield the classified Python fences of one page."""
    lines = path.read_text(encoding="utf-8").splitlines()
    index = 0
    while index < len(lines):
        opening = _OPENING.match(lines[index])
        if opening is None:
            index += 1
            continue
        closing = opening.group("indent") + "```"
        end = index + 1
        while end < len(lines) and lines[end].rstrip() != closing:
            end += 1
        if end == len(lines):
            raise ExampleError(f"{path.as_posix()}:{index + 1}: python fence is not closed")
        marker = lines[index - 1] if index else ""
        reason = _classify(path, index + 1, marker)
        code = textwrap.dedent("\n".join(lines[index + 1 : end])) + "\n"
        if reason is None and _HUB_ADDRESS.search(code):
            # A runs block that names a hub could act on a live one on the machine running it.
            raise ExampleError(
                f"{path.as_posix()}:{index + 1}: a runs example names a hub URI; "
                "classify it as illustrates live-hub"
            )
        yield Example(path, index + 1, reason, code)
        index = end + 1


def collect_examples(docs: Path) -> list[Example]:
    """Return every Python example under ``docs``, in path and line order.

    Raises
    ------
    ExampleError
        When a fence is unclassified, carries an unknown comment, or is not closed.
    """
    examples: list[Example] = []
    for path in sorted(docs.rglob("*.md")):
        examples.extend(_page_examples(path))
    return examples


def run_example(example: Example, *, source: Path, workdir: Path) -> None:
    """Run a ``runs`` example in a fresh isolated interpreter and require exit 0.

    Raises
    ------
    ExampleError
        When the example is not a ``runs`` example, fails, or exceeds the time limit.
    """
    if example.reason is not None:
        raise ExampleError(f"{example.label}: only a runs example is executed")
    program = f"import sys\nsys.path.insert(0, {str(source)!r})\n" + example.code
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-c", program],
            cwd=workdir,
            env=_isolated_environment(workdir),
            capture_output=True,
            text=True,
            timeout=RUN_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ExampleError(f"{example.label}: did not finish in time") from error
    if done.returncode != 0:
        tail = done.stderr.strip().splitlines()[-1:] or [""]
        raise ExampleError(f"{example.label}: exited {done.returncode}: {tail[0]}")


def _isolated_environment(workdir: Path) -> dict[str, str]:
    """Return the environment of a run: home and XDG directories inside ``workdir``.

    Every ``SYN*`` and ``SYNAPSE*`` variable is dropped, so an example cannot
    pick up the identity, hub or project of the shell that runs the tests.
    """
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("SYN_", "SYNAPSE"))
    }
    environment["HOME"] = str(workdir)
    for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        environment[name] = str(workdir / name.lower())
    return environment


def check_illustration(example: Example) -> None:
    """Compile an illustrative example and resolve its ``synapse_channel`` imports.

    Raises
    ------
    ExampleError
        When the block does not compile, or a ``synapse_channel`` module or
        imported name does not exist.
    """
    try:
        tree = compile(
            example.code,
            example.label,
            "exec",
            flags=ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT,
        )
    except SyntaxError as error:
        raise ExampleError(f"{example.label}: does not compile: {error.msg}") from error
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "synapse_channel":
                    _require_module(example, alias.name)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module.split(".")[0] != "synapse_channel":
                continue
            module = _require_module(example, node.module)
            for alias in node.names:
                if not hasattr(module, alias.name):
                    _require_module(example, f"{node.module}.{alias.name}")


def _require_module(example: Example, name: str) -> object:
    """Import ``name`` or refuse the example that names it."""
    try:
        return importlib.import_module(name)
    except ImportError as error:
        raise ExampleError(f"{example.label}: imports a missing {name!r}") from error
