# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — relay confidentiality marker
"""The lite relay log names who may share a mirrored envelope."""

from __future__ import annotations

import json
from pathlib import Path

from synapse_channel.cli import build_parser
from synapse_channel.core.hub_relay import RelayMirror, confidentiality_of
from synapse_channel.core.relay_codec import decode_lite, encode_lite


def _message(**fields: object) -> dict[str, object]:
    message: dict[str, object] = {"type": "chat", "sender": "ada", "payload": "hello"}
    message.update(fields)
    return message


def test_a_private_directed_mirror_is_not_labelled_public(tmp_path: Path) -> None:
    """A named recipient stays private on the relay log."""
    original = _message(target="seat-alpha")
    log = tmp_path / "relay.ndjson"
    RelayMirror(log, max_lines=4).mirror(original)
    stored = json.loads(log.read_text(encoding="utf-8"))
    restored = decode_lite(stored)
    assert restored["confidentiality"] == "directed_private"
    assert "confidentiality" not in original
    assert stored["cf"] == "directed_private"


def test_channel_and_audience_markers() -> None:
    """A channel is private, and a broadcast or glob stays public."""
    assert confidentiality_of(_message(channel="room", target="seat-alpha")) == "channel_private"
    assert confidentiality_of(_message(target="all")) == "public"
    assert confidentiality_of(_message(target="project/*")) == "public"
    assert confidentiality_of(_message()) == "public"
    assert confidentiality_of(_message(channel="  ")) == "public"
    assert "confidentiality" not in decode_lite({"v": 2, "cf": ""})
    assert "confidentiality" not in decode_lite({"v": 2, "cf": 1})


def test_the_codec_keeps_confidentiality_through_a_round_trip() -> None:
    """Encode and decode preserve a marker, and an old line without one stays bare."""
    original = _message(target="seat-alpha", confidentiality="directed_private", timestamp=1.5)
    restored = decode_lite(encode_lite(original))
    assert restored["confidentiality"] == "directed_private"
    bare = decode_lite({"v": 2, "s": "ada", "to": "seat-alpha", "p": "hello", "t": 1500, "i": 0})
    assert "confidentiality" not in bare
    ignored = encode_lite(_message(confidentiality="", timestamp=1.0))
    assert "cf" not in ignored
    ignored_number = encode_lite(_message(confidentiality=3, timestamp=1.0))
    assert "cf" not in ignored_number


def test_private_directed_help_names_its_limit() -> None:
    """The flag narrows live fan-out and does not claim tenant isolation."""
    parser = build_parser()
    assert parser._subparsers is not None
    choices = parser._subparsers._group_actions[0].choices
    assert isinstance(choices, dict)
    help_text = str(choices["hub"].format_help())
    assert "narrows live fan-out" in help_text or "Narrow live fan-out" in help_text
    assert "does not isolate tenants" in help_text
    assert "separate hubs are required" in help_text
