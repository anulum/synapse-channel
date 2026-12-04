# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — guardrail text bounds and finding spans
"""Common text boundaries for offline guardrail checks."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from synapse_channel.core.errors import SynapseError

MAX_INPUT_BYTES = 1_048_576
MAX_FINDINGS = 4096
UnicodeForm = Literal["NFKC", "NFC", "none"]
_IGNORABLE_MARKS = re.compile(r"[\u034f\ufe00-\ufe0f\U000e0100-\U000e01ef]")


class GuardrailError(SynapseError, ValueError):
    """A policy or local input is invalid."""

    code = "guardrail_input"


class CheckError(SynapseError, ValueError):
    """An individual detector cannot produce a complete verdict."""

    code = "guardrail_check"


@dataclass(frozen=True, order=True)
class Finding:
    """A typed half-open span of normalised text."""

    start: int
    end: int
    entity: str

    def to_payload(self) -> dict[str, str | int]:
        """Return offsets and an entity type without the matched text."""
        return {"entity": self.entity, "start": self.start, "end": self.end}


def utf8(text: str) -> bytes:
    """Encode Unicode scalar text without exposing invalid input."""
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        raise GuardrailError("input must be Unicode scalar text") from None


def digest(data: bytes) -> str:
    """Name the exact bytes using the guardrail digest format."""
    return "sha256:" + hashlib.sha256(data).hexdigest()


def normalize(text: str, unicode: UnicodeForm, strip_zero_width: bool) -> str:
    """Apply the policy's Unicode and newline transformations in order."""
    normalized = text if unicode == "none" else unicodedata.normalize(unicode, text)
    if strip_zero_width:
        normalized = "".join(char for char in normalized if unicodedata.category(char) != "Cf")
        normalized = _IGNORABLE_MARKS.sub("", normalized)
    return normalized.replace("\r\n", "\n").replace("\r", "\n")


_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def canonical_host(value: str) -> str:
    """Canonicalize an IP literal or DNS name without resolving it."""
    hostname = value.removesuffix(".")
    try:
        return str(ipaddress.ip_address(hostname))
    except ValueError:
        pass
    try:
        host = hostname.encode("idna").decode("ascii").lower()
        labels = host.split(".")
        if len(host) <= 253 and all(_HOST_LABEL.fullmatch(label) for label in labels):
            # Decode A-labels as well so malformed explicit punycode is refused.
            decoded = host.encode("ascii").decode("idna")
            if (
                hostname.isascii()
                or decoded.lower() == unicodedata.normalize("NFC", hostname).lower()
            ):
                return host
    except UnicodeError:
        pass
    raise GuardrailError("invalid DNS host or IP address")
