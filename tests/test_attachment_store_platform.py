# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the attachment store on a platform it cannot protect
"""The store refuses, by name, an operating system without its file primitives."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from _platform_caps import ATTACHMENT_STORE_AVAILABLE
from synapse_channel.core.attachment_store import AttachmentError, AttachmentStore


def test_this_platform_opens_the_store_or_refuses_it_by_name(tmp_path: Path) -> None:
    """The real operating system either serves the store or gets the typed refusal."""
    root = tmp_path / "uploads"
    if ATTACHMENT_STORE_AVAILABLE:
        AttachmentStore(root).close()
        assert root.is_dir()
        return
    with pytest.raises(AttachmentError, match="unavailable on this platform"):
        AttachmentStore(root)
    assert not root.exists()


@pytest.mark.parametrize("name", ["O_NOFOLLOW", "O_DIRECTORY", "getuid"])
def test_a_missing_primitive_refuses_before_anything_is_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Each primitive is required on its own, and the refusal leaves no directory."""
    monkeypatch.delattr(os, name, raising=False)
    root = tmp_path / "uploads"
    with pytest.raises(AttachmentError, match="unavailable on this platform"):
        AttachmentStore(root)
    assert not root.exists()
