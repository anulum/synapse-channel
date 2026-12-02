# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — public identity example documentation policy
"""Keep migrated identity documentation free of opaque vendor and seat examples."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MIGRATED_IDENTITY_DOCUMENTS = (
    "docs/cli.md",
    "src/synapse_channel/studio_snapshot.py",
    "src/synapse_channel/core/identity_namespace.py",
    "src/synapse_channel/core/protocol.py",
    "src/synapse_channel/core/role_grants.py",
)
OPAQUE_SEAT_ADDRESS = re.compile(
    r"[A-Za-z0-9_.-]+/(?:claude|codex|gemini|kimi|grok)-[0-9a-f]{2,}"
    r"(?:-[A-Za-z0-9]+)*\b",
    re.IGNORECASE,
)


@pytest.mark.docs_contract
@pytest.mark.parametrize("relative_path", MIGRATED_IDENTITY_DOCUMENTS)
def test_public_identity_examples_use_descriptive_roles(relative_path: str) -> None:
    """Read the migrated public text and refuse vendor-specific seat suffixes."""
    source = (ROOT / relative_path).read_text(encoding="utf-8")
    if relative_path == "src/synapse_channel/studio_snapshot.py":
        # The published frozen sample includes data literals as well as docstrings.
        texts = [source]
    elif relative_path.endswith(".py"):
        tree = ast.parse(source, filename=relative_path)
        texts = [
            text
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and not getattr(node, "name", "").startswith("_")
            and (text := ast.get_docstring(node, clean=False)) is not None
        ]
    else:
        texts = [source]
    forbidden = sorted({match for text in texts for match in OPAQUE_SEAT_ADDRESS.findall(text)})
    assert forbidden == [], f"{relative_path} uses opaque seat examples: {forbidden}"
