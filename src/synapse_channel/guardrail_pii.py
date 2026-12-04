# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — guardrail contact and identifier checks
"""Recognize contact information and checksum-backed identifiers offline."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterator
from functools import lru_cache
from heapq import merge

from synapse_channel.guardrail_text import Finding, GuardrailError, canonical_host

# Country and total length facts from the SWIFT ISO 13616 IBAN Registry, release 101.
_IBAN_LENGTH = {
    "AD": 24,
    "AE": 23,
    "AL": 28,
    "AT": 20,
    "AZ": 28,
    "BA": 20,
    "BE": 16,
    "BG": 22,
    "BH": 22,
    "BI": 27,
    "BR": 29,
    "BY": 28,
    "CH": 21,
    "CR": 22,
    "CY": 28,
    "CZ": 24,
    "DE": 22,
    "DJ": 27,
    "DK": 18,
    "DO": 28,
    "EE": 20,
    "EG": 29,
    "ES": 24,
    "FI": 18,
    "FK": 18,
    "FO": 18,
    "FR": 27,
    "GB": 22,
    "GE": 22,
    "GI": 23,
    "GL": 18,
    "GR": 27,
    "GT": 28,
    "HN": 28,
    "HR": 21,
    "HU": 28,
    "IE": 22,
    "IL": 23,
    "IQ": 23,
    "IS": 26,
    "IT": 27,
    "JO": 30,
    "KW": 30,
    "KZ": 20,
    "LB": 28,
    "LC": 32,
    "LI": 21,
    "LT": 20,
    "LU": 20,
    "LV": 21,
    "LY": 25,
    "MC": 27,
    "MD": 24,
    "ME": 22,
    "MK": 19,
    "MN": 20,
    "MR": 27,
    "MT": 31,
    "MU": 30,
    "NI": 28,
    "NL": 18,
    "NO": 15,
    "OM": 23,
    "PK": 24,
    "PL": 28,
    "PS": 29,
    "PT": 25,
    "QA": 29,
    "RO": 24,
    "RS": 22,
    "RU": 33,
    "SA": 24,
    "SC": 31,
    "SD": 18,
    "SE": 24,
    "SI": 19,
    "SK": 24,
    "SM": 27,
    "SO": 23,
    "ST": 25,
    "SV": 28,
    "TL": 23,
    "TN": 24,
    "TR": 26,
    "UA": 29,
    "VA": 22,
    "VG": 24,
    "XK": 20,
    "YE": 30,
}

_EMAIL = re.compile(
    r"(?<![\w.!#$%&*+/=?^_~+-])([A-Za-z0-9.!#$%&*+/=?^_~+-]{1,64})"
    r"@((?:[\w-]{1,63}\.)+[\w-]{1,63})(?![\w-])",
)
_PHONE = re.compile(
    r"(?<!\w)(?:\+[1-9][0-9]{0,2}[- ]?)?(?:\([0-9]{2,5}\)|[0-9]{2,5})"
    r"(?:[- ]?[0-9]{2,5}){1,4}(?!\w)",
)
_CARD = re.compile(r"(?<![0-9])(?<![0-9][ -])(?:[0-9][ -]?){12,18}[0-9](?![ -]?[0-9])")
_IBAN_PREFIX = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}[0-9]{2}", re.ASCII | re.IGNORECASE)
_IPV4 = re.compile(r"(?<![\w.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?!\w|\.[\w.])")
_IPV6 = re.compile(
    r"(?<![\w:.])[a-fA-F0-9:.]{3,54}(?:%[a-zA-Z0-9_.-]+)?(?![\w:.])",
)


def _emails(text: str) -> Iterator[Finding]:
    for match in _EMAIL.finditer(text):
        local, host = match.groups()
        if local.startswith(".") or local.endswith(".") or ".." in local:
            continue
        try:
            canonical_host(host)
        except GuardrailError:
            continue
        yield Finding(match.start(), match.end(), "email")


def _phones(text: str) -> Iterator[Finding]:
    for match in _PHONE.finditer(text):
        size = sum(char.isdecimal() for char in match[0])
        if 7 <= size <= 15:
            yield Finding(match.start(), match.end(), "phone")


def _cards(text: str) -> Iterator[Finding]:
    for match in _CARD.finditer(text):
        digits = tuple(int(char) for char in match[0] if char.isdecimal())
        if len(set(digits)) == 1:
            continue
        total = sum(
            (digit * 2 - 9 if digit > 4 else digit * 2) if index % 2 else digit
            for index, digit in enumerate(reversed(digits))
        )
        if total % 10 == 0:
            yield Finding(match.start(), match.end(), "card")


@lru_cache(maxsize=20)
def _iban_pattern(size: int) -> re.Pattern[str]:
    groups, tail = divmod(size - 4, 4)
    expression = "[A-Z]{2}[0-9]{2}" + r"(?: ?[A-Z0-9]{4})" + f"{{{groups}}}"
    if tail:
        expression += f" ?[A-Z0-9]{{{tail}}}"
    return re.compile(expression + "(?![A-Z0-9])", re.IGNORECASE | re.ASCII)


def _iban_checksum(compact: str) -> bool:
    rotated = compact[4:] + compact[:4]
    digits = "".join(char if char.isdigit() else str(ord(char) - 55) for char in rotated)
    return int(digits) % 97 == 1


def _ibans(text: str) -> Iterator[Finding]:
    for prefix in _IBAN_PREFIX.finditer(text):
        size = _IBAN_LENGTH.get(prefix[0][:2].upper())
        if size is None:
            continue
        match = _iban_pattern(size).match(text, prefix.start())
        if match is not None and _iban_checksum(match[0].replace(" ", "").upper()):
            yield Finding(match.start(), match.end(), "iban")


def _ipv4s(text: str) -> Iterator[Finding]:
    for match in _IPV4.finditer(text):
        try:
            ipaddress.IPv4Address(match[0])
        except ValueError:
            continue
        yield Finding(match.start(), match.end(), "ip")


def _ipv6s(text: str) -> Iterator[Finding]:
    for match in _IPV6.finditer(text):
        candidate = match[0].rstrip(".")
        if ":" not in candidate:
            continue
        try:
            ipaddress.IPv6Address(candidate)
        except ValueError:
            continue
        yield Finding(match.start(), match.start() + len(candidate), "ip")


def _ips(text: str) -> Iterator[Finding]:
    previous_end = 0
    for finding in merge(_ipv6s(text), _ipv4s(text)):
        if finding.start >= previous_end:
            previous_end = finding.end
            yield finding


_DETECTORS = {"email": _emails, "phone": _phones, "card": _cards, "iban": _ibans, "ip": _ips}


def pii_findings(text: str, entities: frozenset[str]) -> Iterator[Finding]:
    """Run only the declared PII validators and return typed spans."""
    for entity in sorted(entities):
        yield from _DETECTORS[entity](text)
