# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — static evidence for command registration and runtime imports
"""Find literal CLI registrations and imports without importing the package."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from functools import cached_property
from pathlib import Path


def module_name(path: str) -> str:
    """Convert a package path below src to its dotted import name."""
    parts = Path(path).with_suffix("").parts[1:]
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _is_type_checking(test: ast.expr) -> bool:
    """Recognize direct and qualified type-checking guards."""
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _runtime_nodes(source: Path) -> Iterator[ast.AST]:
    """Walk the runtime side of type guards and both sides of ordinary conditions."""
    pending: list[ast.AST] = [ast.parse(source.read_text(encoding="utf-8"))]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.If):
            test = node.test
            if _is_type_checking(test):
                pending.extend(node.orelse)
                continue
            if (
                isinstance(test, ast.UnaryOp)
                and isinstance(test.op, ast.Not)
                and _is_type_checking(test.operand)
            ):
                pending.extend(node.body)
                continue
        yield node
        pending.extend(ast.iter_child_nodes(node))


def _commands(source: Path) -> Iterator[str]:
    """Yield literal subcommand names from runtime parser calls in one module."""
    for node in _runtime_nodes(source):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_parser"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            yield node.args[0].value


class RegistrationIndex:
    """Collect registering modules lazily for one register validation."""

    def __init__(self, root: Path) -> None:
        """Bind the index to the source tree under the given repository root."""
        self.root = root

    @cached_property
    def _modules_by_command(self) -> dict[str, tuple[str, ...]]:
        """Scan the package once and retain only sorted module names."""
        found: dict[str, set[str]] = {}
        for path in sorted((self.root / "src/synapse_channel").rglob("*.py")):
            for name in _commands(path):
                found.setdefault(name, set()).add(
                    module_name(path.relative_to(self.root).as_posix())
                )
        return {name: tuple(sorted(modules)) for name, modules in found.items()}

    def lookup(self, name: str) -> tuple[str, ...]:
        """Return all registering modules for a command, or an empty tuple."""
        return self._modules_by_command.get(name, ())


def imported_modules(source: Path, module: str) -> frozenset[str]:
    """Return every module an import statement in ``source`` names at run time.

    Imports under ``if TYPE_CHECKING:`` are left out: they never run. Imports
    inside functions are included, because calling the function runs them.

    Parameters
    ----------
    source : Path
        Python file to read.
    module : str
        Dotted name of ``source``, used to resolve relative imports.

    Returns
    -------
    frozenset[str]
        Imported modules, and ``module.name`` for each ``from`` import.
    """
    package = module if source.name == "__init__.py" else module.rpartition(".")[0]
    found: set[str] = set()
    for node in _runtime_nodes(source):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            parts = package.split(".")
            base = parts[: len(parts) - node.level + 1] if node.level else []
            stem = ".".join([*base, node.module] if node.module else base)
            found.add(stem)
            found.update(f"{stem}.{alias.name}" for alias in node.names)
    return frozenset(found)
