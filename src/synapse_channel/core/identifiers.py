# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — strict ASCII identifier grammar for senders, channels, and roles
"""Strict ASCII identifier grammar shared across ingress, channels, roles, and federation.

Protocol identifiers cross trust, logging, ACL, identity-pin, and terminal boundaries.
Restricting live identifiers to a bounded ASCII segment grammar removes cross-script
homoglyphs, zero-width and bidirectional format controls, NFC/NFD split identities,
terminal control characters, whitespace, and routing metacharacters by construction.
Historical journal replay never applies this grammar retroactively so pre-existing
stores continue to boot cleanly.
"""

from __future__ import annotations

import re

MAX_SENDER_LENGTH = 256
"""Longest accepted local agent or seat identifier."""

MAX_CHANNEL_ID_LENGTH = 200
"""Longest accepted private channel identifier."""

MAX_ROLE_LENGTH = 256
"""Longest accepted ``<project>/<role>`` identifier."""

_SEGMENT = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_CHANNEL_SEGMENT = r"[A-Za-z0-9][A-Za-z0-9._:-]*"

_SENDER_RE = re.compile(rf"\A{_SEGMENT}(?:/{_SEGMENT})?\Z", re.ASCII)

OPERATOR_RELAY_PREFIX = "operator:"
"""Prefix of the dashboard's documented operator relay identity, ``operator:<sender>``."""
_CHANNEL_RE = re.compile(rf"\A{_CHANNEL_SEGMENT}(?:/{_CHANNEL_SEGMENT})*\Z", re.ASCII)
_ROLE_RE = re.compile(rf"\A{_SEGMENT}(?:/{_SEGMENT})+\Z", re.ASCII)
_NAMESPACE_GLOB_RE = re.compile(rf"\A{_SEGMENT}/\*\Z", re.ASCII)


def is_valid_sender(value: str) -> bool:
    """Return whether ``value`` is a well-formed local agent or seat identifier.

    A valid sender is 1–256 ASCII characters forming either one segment
    (``<seat>``) or a single project-scoped pair (``<project>/<seat>``), where each
    segment starts with an ASCII letter or digit and continues with ASCII letters,
    digits, ``.``, ``_``, or ``-``. The bare broadcast keyword ``all`` (any case) is
    refused; project-scoped addresses such as ``PROJ/all`` remain ordinary names.

    The dashboard's operator relay identity is also valid: the exact lowercase
    prefix ``operator:`` followed by a name that is itself a valid sender, such as
    ``operator:dashboard`` or ``operator:studio/ops-a``. The whole identity stays
    within the length limit, and the prefix appears once.

    Parameters
    ----------
    value : str
        Candidate sender or seat name.

    Returns
    -------
    bool
        ``True`` when ``value`` satisfies the sender grammar, ``False`` otherwise.
    """
    if not value or len(value) > MAX_SENDER_LENGTH:
        return False
    name = value.removeprefix(OPERATOR_RELAY_PREFIX)
    return name.casefold() != "all" and _SENDER_RE.fullmatch(name) is not None


def is_valid_channel_id(value: str) -> bool:
    """Return whether ``value`` is a well-formed private channel identifier.

    A valid channel identifier is 1–200 ASCII characters made of one or more
    ``/``-separated segments, where each segment starts with an ASCII letter or
    digit and continues with ASCII letters, digits, ``.``, ``_``, ``:``, or ``-``.

    Parameters
    ----------
    value : str
        Candidate private channel identifier.

    Returns
    -------
    bool
        ``True`` when ``value`` satisfies the channel grammar, ``False`` otherwise.
    """
    return (
        bool(value)
        and len(value) <= MAX_CHANNEL_ID_LENGTH
        and _CHANNEL_RE.fullmatch(value) is not None
    )


def is_valid_role(value: str) -> bool:
    """Return whether ``value`` is a well-formed namespaced role identifier.

    A valid role has two or more ``/``-separated segments (such as
    ``<project>/<role>`` or ``<project>/role/<name>``), each matching the ASCII
    sender segment grammar, with total length at most :data:`MAX_ROLE_LENGTH`.

    Parameters
    ----------
    value : str
        Candidate role address.

    Returns
    -------
    bool
        ``True`` when ``value`` satisfies the role grammar, ``False`` otherwise.
    """
    return bool(value) and len(value) <= MAX_ROLE_LENGTH and _ROLE_RE.fullmatch(value) is not None


def is_valid_subject_pattern(value: str) -> bool:
    """Return whether ``value`` is an accepted role-grant subject pattern.

    A subject pattern is either an exact valid sender (:func:`is_valid_sender`) or
    a single-namespace wildcard ``<segment>/*`` within :data:`MAX_SENDER_LENGTH`.

    Parameters
    ----------
    value : str
        Candidate role-grant subject entry.

    Returns
    -------
    bool
        ``True`` when ``value`` is an exact valid sender or ``<segment>/*``.
    """
    return is_valid_sender(value) or (
        len(value) <= MAX_SENDER_LENGTH and _NAMESPACE_GLOB_RE.fullmatch(value) is not None
    )


__all__ = [
    "MAX_CHANNEL_ID_LENGTH",
    "MAX_ROLE_LENGTH",
    "MAX_SENDER_LENGTH",
    "OPERATOR_RELAY_PREFIX",
    "is_valid_channel_id",
    "is_valid_role",
    "is_valid_sender",
    "is_valid_subject_pattern",
]
