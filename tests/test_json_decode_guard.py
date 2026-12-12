# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — every JSON decode in Core goes through a depth-bounded reader
"""Keep JSON decoding in ``src/`` at :mod:`synapse_channel.core.protocol`.

Core decodes JSON only through ``loads_bounded`` (wire frames) or ``loads_document``
(every other document), both refusing a nesting depth past their bound before the
decoder runs. The scan below counts every other way to decode: ``json.loads`` and
``json.load`` under any import name, ``from json import loads`` and its aliases,
``json.JSONDecoder`` (and so its ``decode`` and ``raw_decode``), and an import of a
third-party decoder. Only the isolated regex worker is exempt. Its parent
constructs the request and tests pin its maximum nesting depth.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from synapse_channel import guardrail_regex
from synapse_channel.core.protocol import exceeds_json_depth
from synapse_channel.guardrail_regex import MAX_PATTERN, worker_request

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "synapse_channel"
BOUNDED_READERS = "src/synapse_channel/core/protocol.py"
_THIRD_PARTY = frozenset({"orjson", "ujson", "simplejson", "msgspec"})
_DECODE_NAMES = frozenset({"loads", "load", "JSONDecoder"})


def decode_sites(tree: ast.AST) -> int:
    """Return how many unbounded JSON decode references a module's syntax tree holds.

    References are counted, not only calls, so ``map(json.loads, ...)``,
    ``partial(json.loads)`` and ``parse = json.loads`` count as well.

    Parameters
    ----------
    tree : ast.AST
        The parsed module.

    Returns
    -------
    int
        Every reference to ``loads``, ``load`` or ``JSONDecoder`` of ``json`` or
        ``json.decoder`` under any name the module binds to them (``import json as j``,
        ``import json.decoder``, ``from json import decoder``, ``from json import loads
        as parse``), every ``from json import *``, and every import of a third-party
        JSON decoder. A name built at run time (``getattr(json, "loads")``) is out of
        scope: the scan reads the syntax, not values.
    """
    json_names = {"json"}
    decoder_modules: set[str] = set()
    imported: set[str] = set()
    sites = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "json":
                    json_names.add(alias.asname or "json")
                elif alias.name == "json.decoder" and alias.asname:
                    decoder_modules.add(alias.asname)
                sites += alias.name.split(".")[0] in _THIRD_PARTY
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            sites += node.module.split(".")[0] in _THIRD_PARTY
            if node.module not in {"json", "json.decoder"}:
                continue
            for alias in node.names:
                if alias.name == "*":
                    sites += 1
                elif alias.name in _DECODE_NAMES:
                    imported.add(alias.asname or alias.name)
                elif node.module == "json" and alias.name == "decoder":
                    decoder_modules.add(alias.asname or "decoder")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in _DECODE_NAMES:
            sites += _names_json_module(node.value, json_names, decoder_modules)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            sites += node.id in imported
    return sites


def _names_json_module(value: ast.expr, json_names: set[str], decoder_modules: set[str]) -> bool:
    """Return whether ``value`` is ``json``, ``json.decoder``, or a name bound to either."""
    if isinstance(value, ast.Name):
        return value.id in json_names or value.id in decoder_modules
    return (
        isinstance(value, ast.Attribute)
        and value.attr == "decoder"
        and isinstance(value.value, ast.Name)
        and value.value.id in json_names
    )


def _observed() -> dict[str, int]:
    observed: dict[str, int] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if relative == BOUNDED_READERS:
            continue
        count = decode_sites(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        if count:
            observed[relative] = count
    return observed


#: Modules that decode without the bounded readers by design, each with why it is safe.
EXEMPT = {
    # The isolated regex worker runs as ``python -I`` and imports only the standard
    # library, so it cannot reach ``loads_document``. It reads only the request its parent
    # serialises (``guardrail_regex.worker_request``), which nests three levels by
    # construction; the test below pins that.
    "src/synapse_channel/guardrail_scan.py": 1,
}


def test_core_decodes_json_only_through_the_bounded_readers() -> None:
    """Only the isolated worker may decode outside the shared protocol module."""
    assert _observed() == EXEMPT


def test_the_regex_worker_request_nests_three_levels_whatever_it_carries() -> None:
    """The exempt worker's only input stays three levels deep for hostile text and patterns."""
    hostile = '[{"\\' * 4096
    markers = tuple((index, index + 1) for index in range(10_000))
    request = worker_request(hostile[:MAX_PATTERN], hostile, markers, preserve_markers=True).decode(
        "utf-8"
    )
    assert request.count("[") + request.count("{") > 3
    assert exceeds_json_depth(request, 3) is False
    assert exceeds_json_depth(request, 2) is True
    decoded = json.loads(request)
    assert decoded[:2] == [hostile[:MAX_PATTERN], hostile]
    assert decoded[2][0] == [0, 1]


def test_the_regex_worker_receives_exactly_the_pinned_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``regex_spans`` sends the worker what ``worker_request`` builds, never its own request."""
    sent: list[bytes] = []

    def record(request: bytes) -> bytes:
        sent.append(request)
        return b"[[0, 1]]"

    monkeypatch.setattr(guardrail_regex, "_worker_output", record)
    markers = ((0, 1), (2, 3))
    spans = list(guardrail_regex.regex_spans("a", "abc", markers, preserve_markers=True))
    assert spans == [(0, 1)]
    assert sent == [worker_request("a", "abc", markers, preserve_markers=True)]


@pytest.mark.parametrize(
    ("source", "sites"),
    [
        ("import json\njson.loads(text)\njson.load(handle)\n", 2),
        ("import json as j\nj.loads(text)\n", 1),
        ("from json import loads\nloads(text)\n", 1),
        ("from json import loads as parse\nparse(text)\n", 1),
        ("from json import JSONDecoder\nJSONDecoder().raw_decode(text)\n", 1),
        ("import json\njson.JSONDecoder().decode(text)\n", 1),
        ("from json.decoder import JSONDecoder as D\nD().decode(text)\n", 1),
        ("import orjson\n", 1),
        ("from msgspec import json as mj\n", 1),
        ("import simplejson as sj\nimport ujson\n", 2),
        ("import json\njson.dumps(value)\nloads(text)\n", 0),
        ("from .json import loads\nloads(text)\n", 0),
        ("import json\nrows = list(map(json.loads, lines))\n", 1),
        ("import json\nfrom functools import partial\nparse = partial(json.loads)\n", 1),
        ("import json\nparse = json.loads\nparse(text)\n", 1),
        ("import json.decoder\njson.decoder.JSONDecoder().decode(text)\n", 1),
        ("import json.decoder as jd\njd.JSONDecoder().decode(text)\n", 1),
        ("from json import decoder\ndecoder.JSONDecoder().decode(text)\n", 1),
        ("from json import *\n", 1),
        ("import json\nraise json.JSONDecodeError('x', '', 0)\n", 0),
        ("import json\ngetattr(json, 'loads')(text)\n", 0),
    ],
    ids=[
        "loads-and-load",
        "module-alias",
        "from-import",
        "from-import-alias",
        "decoder-raw-decode",
        "decoder-decode",
        "decoder-module-alias",
        "orjson",
        "msgspec",
        "simplejson-ujson",
        "encoding-only",
        "relative-import",
        "map-reference",
        "partial-reference",
        "assigned-reference",
        "decoder-submodule",
        "decoder-submodule-alias",
        "decoder-from-json",
        "star-import",
        "error-type-only",
        "getattr-out-of-scope",
    ],
)
def test_every_way_to_decode_is_counted(source: str, sites: int) -> None:
    assert decode_sites(ast.parse(source)) == sites
