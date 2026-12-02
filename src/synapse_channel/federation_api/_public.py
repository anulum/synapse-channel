# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — lazy public federation exports
"""Resolve names from public federation capability modules."""

from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module


def resolve_export(module: str, sources: Mapping[str, str], name: str) -> object:
    """Load a declared export from its owner.

    Parameters
    ----------
    module : str
        Public module requesting the export.
    sources : Mapping[str, str]
        Export names and their absolute or package-relative owner modules.
    name : str
        Requested attribute.

    Returns
    -------
    object
        The original object from its owning module.

    Raises
    ------
    AttributeError
        If the requested attribute is outside the public export list.
    """
    source = sources.get(name)
    if source is None:
        raise AttributeError(f"module {module!r} has no attribute {name!r}")
    return getattr(import_module(source, module.rpartition(".")[0]), name)
