# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — JSON documents are bounded in depth before decoding
"""Pin the document depth bound and that no decode relies on ``RecursionError``.

From Python 3.14 the JSON decoder's recursion limit follows the C stack and
differs between platforms, so a decoder ``RecursionError`` cannot be the depth
bound: one host refuses a document another accepts.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.core.protocol import (
    MAX_DOCUMENT_DEPTH,
    JSONDepthError,
    exceeds_json_depth,
    loads_document,
)

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "synapse_channel"


def _nested(depth: int) -> str:
    return "[" * depth + "]" * depth


def test_a_document_past_the_bound_is_refused_and_one_at_it_decodes() -> None:
    assert MAX_DOCUMENT_DEPTH == 512
    assert loads_document(_nested(512)) == json.loads(_nested(512))
    with pytest.raises(JSONDepthError, match="nested deeper than 512 levels") as refused:
        loads_document(_nested(513))
    assert isinstance(refused.value, json.JSONDecodeError)


@pytest.mark.parametrize(
    "encode",
    [
        lambda text: text.encode("utf-8"),
        lambda text: text.encode("utf-8-sig"),
        lambda text: text.encode("utf-16"),
        lambda text: bytearray(text.encode("utf-32")),
    ],
)
def test_bytes_are_scanned_as_the_decoder_reads_them(encode: object) -> None:
    assert callable(encode)
    assert loads_document(encode('{"k": ["[[[[", 1]}')) == {"k": ["[[[[", 1]}
    with pytest.raises(json.JSONDecodeError, match="nested deeper"):
        loads_document(encode(_nested(513)))


def test_options_reach_the_decoder_and_a_custom_bound_applies() -> None:
    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        return {f"seen:{key}": value for key, value in items}

    assert loads_document('{"a": 1}', object_pairs_hook=pairs) == {"seen:a": 1}
    with pytest.raises(json.JSONDecodeError, match="nested deeper than 2 levels"):
        loads_document("[[[1]]]", max_depth=2)
    with pytest.raises(json.JSONDecodeError):
        loads_document('{"a": }')


@pytest.mark.parametrize("raw", [123, [123, 125], None, memoryview(b"{}")])
def test_only_text_and_byte_strings_are_decoded_like_json_loads(raw: Any) -> None:
    """No other value is coerced to bytes: ``[123, 125]`` is not read as ``{}``."""
    with pytest.raises(TypeError, match="must be str, bytes or bytearray") as refused:
        loads_document(raw)
    with pytest.raises(TypeError) as builtin:
        json.loads(raw)
    assert str(refused.value) == str(builtin.value)


@pytest.mark.parametrize(
    ("text", "bound", "deeper"),
    [
        ("[[]]", 2, False),
        ('{"a": [1, {"b": 2}]}', 3, False),
        ("[[[]]]", 2, True),
        ('["[[[[", {"k": "{{{{"}]', 2, False),
        ('["]]]]", [[[]]]]', 3, True),
    ],
    ids=["count-at-bound", "object-at-bound", "one-past", "brackets-in-strings", "close-in-string"],
)
def test_the_bracket_count_and_the_scan_agree(text: str, bound: int, deeper: bool) -> None:
    """Few opening brackets decide at C speed; more of them, or ones in strings, get the scan."""
    assert exceeds_json_depth(text, bound) is deeper


def test_a_decoder_recursion_error_becomes_the_typed_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No interpreter or host can turn a bounded decode into a bare traceback."""

    def shallow_decoder(text: str, **options: object) -> object:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(json, "loads", shallow_decoder)
    with pytest.raises(JSONDepthError, match="too deep to decode here") as refused:
        loads_document("[[1]]")
    assert isinstance(refused.value, json.JSONDecodeError)
    assert refused.value.__cause__ is None


def _calls(node: ast.AST) -> list[ast.Call]:
    return [child for child in ast.walk(node) if isinstance(child, ast.Call)]


def _name(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Attribute):
        owner = func.value.id if isinstance(func.value, ast.Name) else ""
        return f"{owner}.{func.attr}"
    return func.id if isinstance(func, ast.Name) else ""


def _names_recursion_error(handler: ast.ExceptHandler) -> bool:
    kinds = handler.type
    members = kinds.elts if isinstance(kinds, ast.Tuple) else [kinds] if kinds else []
    return any(isinstance(kind, ast.Name) and kind.id == "RecursionError" for kind in members)


def test_no_decode_relies_on_recursion_error_as_its_depth_bound() -> None:
    """A decode guarded by ``except RecursionError`` checks depth explicitly first."""
    offenders: list[str] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            depth_checks = [
                call.lineno for call in _calls(function) if "depth" in _name(call).lower()
            ]
            for node in ast.walk(function):
                if not isinstance(node, ast.Try) or not any(
                    _names_recursion_error(handler) for handler in node.handlers
                ):
                    continue
                for statement in node.body:
                    for call in _calls(statement):
                        if _name(call) in {"json.loads", "json.load"} and not any(
                            line <= call.lineno for line in depth_checks
                        ):
                            offenders.append(f"{path.relative_to(PACKAGE)}:{call.lineno}")
    assert offenders == []


#: ``except RecursionError`` handlers whose own ``try`` body decodes no JSON,
#: mapped to the decoders the guarded calls reach. An empty tuple means the
#: handler guards pure-Python recursion (an encoder or a regex parser), which
#: ``sys.getrecursionlimit`` bounds the same way on every interpreter.
INDIRECT_HANDLERS: dict[str, tuple[str, ...]] = {
    "cli_compliance.py::_cmd_compliance": (
        "core/record_keeping_source.py::_decode",
        "core/event_row_mac_ring.py::parse_row_mac_ring",
    ),
    "cli_reputation.py::_cmd_reputation": (
        "core/record_keeping_source.py::_decode",
        "core/event_row_mac_ring.py::parse_row_mac_ring",
    ),
    "core/aef_canonical.py::canonical_json": (),
    "core/frame_canonical.py::frame_canonical_json": (),
    "core/multihub_equivocation.py::event_fingerprint": (),
    "guardrail_regex.py::lint_regex": (),
    "operations/seat_model_policy.py::_private_escalation": (
        "operations/seat_model_policy.py::_owner_document",
    ),
    "operations/seat_model_policy.py::enforce_pins": (
        "operations/seat_model_policy.py::_owner_document",
    ),
}

_DECODES = {"json.loads", "json.load", "loads_document"}


def _function_index() -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    index: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        module = path.relative_to(PACKAGE).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        index.extend(
            (f"{module}::{node.name}", node)
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        )
    return index


def test_every_indirect_recursion_error_handler_reaches_only_bounded_decoders() -> None:
    """A handler that decodes through a callee is listed, and that callee is bounded."""
    index = _function_index()
    indirect: set[str] = set()
    for key, function in index:
        for node in ast.walk(function):
            if not isinstance(node, ast.Try) or not any(
                _names_recursion_error(handler) for handler in node.handlers
            ):
                continue
            called = {_name(call) for statement in node.body for call in _calls(statement)}
            if not called & _DECODES:
                indirect.add(key)
    assert indirect == set(INDIRECT_HANDLERS)
    for decoder in sorted({name for names in INDIRECT_HANDLERS.values() for name in names}):
        bodies = [function for key, function in index if key == decoder]
        assert len(bodies) == 1, decoder
        called = {_name(call) for call in _calls(bodies[0])}
        assert "loads_document" in called, decoder
        assert not called & {"json.loads", "json.load"}, decoder
