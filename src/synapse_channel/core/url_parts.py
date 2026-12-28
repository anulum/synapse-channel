# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — split a URL without passing on the library's own refusal
"""Split a URL, or say that its host or port cannot be read.

``urllib.parse.urlsplit`` raises ``ValueError`` for a host such as ``[x``. It leaves
an invalid port to the first read of ``.port`` up to CPython 3.15 and raises for it
at once since 3.16. A caller that forgets either case passes the library's text on,
or loses the error type its own caller handles.

Invariant: :func:`split_url` never raises for text, and gives the same answer for the
same text on every supported CPython.
"""

from __future__ import annotations

from collections.abc import Collection
from urllib.parse import SplitResult, urlsplit


def split_url(value: str) -> SplitResult | None:
    """Return the parts of ``value``, or ``None`` when its host or port cannot be read.

    Parameters
    ----------
    value : str
        A URL, a request target or any other text.

    Returns
    -------
    SplitResult | None
        The parts, whose ``port`` can be read without an error. ``None`` stands for
        an address the library refuses; the caller says so in its own words.
    """
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        return None
    return parts


def names_a_host(value: str, schemes: Collection[str]) -> bool:
    """Return whether ``value`` is a URL with one of ``schemes`` and a host."""
    parts = split_url(value)
    return parts is not None and parts.scheme in schemes and bool(parts.hostname)


def names_only_an_endpoint(value: str, schemes: Collection[str]) -> bool:
    """Return whether ``value`` names a host and carries nothing that could be a secret.

    Parameters
    ----------
    value : str
        The URL to check.
    schemes : Collection[str]
        The schemes that are accepted, in lower case.

    Returns
    -------
    bool
        ``True`` for one of ``schemes`` with a host and without a user name, a
        password, a query or a fragment.
    """
    parts = split_url(value)
    return (
        parts is not None
        and parts.scheme in schemes
        and bool(parts.hostname)
        and parts.username is None
        and parts.password is None
        and not parts.query
        and not parts.fragment
    )
