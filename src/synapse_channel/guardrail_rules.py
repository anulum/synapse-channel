# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — offline guardrail rule detectors
"""Detect prohibited terms, URL destinations and suspected credentials offline."""

from __future__ import annotations

import ipaddress
import math
import re
from array import array
from collections import Counter
from collections.abc import Iterator
from urllib.parse import urlsplit

from synapse_channel.guardrail_policy import UrlRule
from synapse_channel.guardrail_text import Finding, canonical_host

_URL = re.compile(
    r"(?<![\w/])(?:[a-z][a-z0-9+.-]{0,31}://|//|www\.|(?:mailto|data|javascript|file):)"
    r"[^\s<>\x22\x27,]*",
    re.IGNORECASE,
)
_PRIVATE_MARKER = re.compile(
    r"-----(BEGIN|END) ([A-Z0-9 ]{0,32}PRIVATE KEY|PGP (?:PRIVATE|SECRET) KEY BLOCK)-----"
)
_PROVIDER_PATTERNS = (
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"(?<![\w-])(?:ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{82})(?![\w-])"),
    re.compile(r"(?<![\w-])xox[abprs]-[A-Za-z0-9-]{12,128}(?![\w-])"),
    re.compile(r"(?<![\w-])npm_[A-Za-z0-9]{36}(?![\w-])"),
    re.compile(r"(?<![\w-])AIza[A-Za-z0-9_-]{35}(?![\w-])"),
    re.compile(
        r"(?<![\w.-])eyJ[A-Za-z0-9_-]{4,256}\.[A-Za-z0-9_-]{4,4096}\."
        r"[A-Za-z0-9_-]{8,1024}(?![\w.-])",
    ),
)
_CONTEXT = re.compile(
    r"(?<!\w)(?:[A-Za-z0-9]{1,64}_){0,8}?"
    r"(api[_ -]?key|access[_ -]?token|key|secret|token|password|credential)[\x22\x27]?"
    r"\s*[:=]\s*[\x22\x27]?"
    r"([A-Za-z0-9_+.=/~-]{12,512})(?![A-Za-z0-9_+.=/~-])",
    re.IGNORECASE,
)
_SECRET_LIMITS = {"relaxed": (24, 4.0), "balanced": (16, 3.5), "strict": (12, 3.5)}
_STRICT_CONTEXTS = frozenset({"credential", "password"})


def keyword_findings(text: str, terms: tuple[str, ...]) -> Iterator[Finding]:
    """Match complete case-folded words and translate back to input spans."""
    alternatives = "|".join(map(re.escape, sorted(set(terms), key=lambda term: (-len(term), term))))
    pattern = re.compile(r"(?<!\w)(?:" + alternatives + r")(?!\w)")
    folded = text.casefold()
    if len(folded) == len(text):
        for match in pattern.finditer(folded):
            yield Finding(match.start(), match.end(), "keyword")
        return
    offsets = array("I")
    for index, char in enumerate(text):
        offsets.extend([index] * len(char.casefold()))
    for match in pattern.finditer(folded):
        yield Finding(offsets[match.start()], offsets[match.end() - 1] + 1, "keyword")


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _allowed_url(token: str, rule: UrlRule) -> bool:
    if "\\" in token or any(ord(char) < 32 for char in token):
        return False
    try:
        candidate = "//" + token if token.lower().startswith("www.") else token
        url = urlsplit(candidate)
        host = canonical_host(url.hostname or "")
        _port = url.port
    except ValueError:
        return False
    if url.scheme.lower() not in rule.schemes:
        return False
    if url.username is not None and rule.userinfo == "deny":
        return False
    return host in rule.hosts or (
        rule.subdomains
        and any(not _is_ip(allowed) and host.endswith("." + allowed) for allowed in rule.hosts)
    )


def url_findings(text: str, rule: UrlRule) -> Iterator[Finding]:
    """Report failed scheme, host, subdomain or userinfo checks without network I/O."""
    for match in _URL.finditer(text):
        token = match[0].rstrip(").!?;")
        if not _allowed_url(token, rule):
            yield Finding(match.start(), match.start() + len(token), "url")


def _private_keys(text: str) -> Iterator[Finding]:
    opened: tuple[str, int] | None = None
    for match in _PRIVATE_MARKER.finditer(text):
        mode, label = match.groups()
        if mode == "BEGIN" and opened is None:
            opened = (label, match.start())
        elif mode == "END" and opened is not None and label == opened[0]:
            yield Finding(opened[1], match.end(), "secret")
            opened = None
    if opened is not None:
        yield Finding(opened[1], len(text), "secret")


def _entropy(token: str) -> float:
    total = len(token)
    return -sum((count / total) * math.log2(count / total) for count in Counter(token).values())


def secret_thresholds(strictness: str) -> tuple[int, float]:
    """Return the minimum length and entropy for contextual values."""
    return _SECRET_LIMITS[strictness]


def secret_findings(text: str, strictness: str) -> Iterator[Finding]:
    """Report credential forms or high-entropy values named by a credential key."""
    yield from _private_keys(text)
    for pattern in _PROVIDER_PATTERNS:
        for match in pattern.finditer(text):
            yield Finding(match.start(), match.end(), "secret")
    minimum, entropy_limit = secret_thresholds(strictness)
    for match in _CONTEXT.finditer(text):
        context, token = match.groups()
        key = context.casefold()
        if (strictness != "strict" and key in _STRICT_CONTEXTS) or (
            strictness == "relaxed" and key == "key"
        ):
            continue
        if len(token) >= minimum and _entropy(token) >= entropy_limit:
            left, right = match.span(2)
            yield Finding(left, right, "secret")
