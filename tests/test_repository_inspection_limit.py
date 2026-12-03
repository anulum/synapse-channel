# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — repository inspection read limit
"""Exercise the byte limit on data returned by the repository inspection reader."""

from __future__ import annotations

import io
import os
import re
from pathlib import Path

import pytest

from cli_e2e_helpers import git_repo
from synapse_channel import mutation_governance


def test_inspection_rejects_an_extra_byte_after_the_size_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inspect a synthetic oversized stream with stable on-disk metadata."""
    project = git_repo(tmp_path / "repository")
    config = project / ".pre-commit-config.yaml"
    config.write_bytes(b"repos: []\n")
    identity = config.stat()
    real_read = os.read
    limit = mutation_governance._READ_LIMIT
    stream = io.BytesIO(b" " * limit + b"X")

    def read_test_stream(descriptor: int, count: int) -> bytes:
        """Read synthetic bytes only for the fixture configuration's descriptor."""
        if os.path.samestat(os.fstat(descriptor), identity):
            return stream.read(count)
        return real_read(descriptor, count)

    home = tmp_path / "home"
    home.mkdir()
    with monkeypatch.context() as patch:
        patch.setattr(os, "read", read_test_stream)
        message = f"repository inspection path exceeds {limit} bytes: {config}"
        with pytest.raises(ValueError, match=re.escape(message)):
            mutation_governance._read_repository_text(config)
        assert stream.tell() == limit + 1
        stream.seek(0)
        result = mutation_governance.inspect_mutation_governance(home=home, project=project)
        assert stream.tell() == limit + 1
        assert result.staged_gate.configuration_state == "invalid"
        assert result.staged_gate.gate_status == "incomplete"
    assert config.read_bytes() == b"repos: []\n"
