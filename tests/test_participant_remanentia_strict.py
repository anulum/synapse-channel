# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — strict and dialect behaviour of the REMANENTIA recall client

from __future__ import annotations

import hashlib
import json
import socket
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.participants.remanentia_custody import (
    OriginalSourceRef,
    SourceMapping,
)
from synapse_channel.participants.remanentia_http import RemanentiaHttpRecall

EVENT_ID = "recall-12345678-1234-4abc-8def-123456789abc"
ORIGINAL = "Preamble.\nZürich: the hub keeps one claim per path.\nRepeated line.\nRepeated line.\n"
ORIGINAL_BYTES = ORIGINAL.encode("utf-8")
VERSION = "sha256:" + hashlib.sha256(ORIGINAL_BYTES).hexdigest()
PIN = OriginalSourceRef("docs", VERSION)
BOUND = "the hub keeps one claim per path."


@dataclass
class _Server:
    """Routes of one real loopback HTTP server, mutable between requests."""

    url: str = ""
    recall: tuple[int, bytes] = (200, b"{}")
    events: dict[str, tuple[int, bytes]] = field(default_factory=dict)
    sources: dict[tuple[str, str], tuple[int, bytes, dict[str, str]]] = field(default_factory=dict)
    paths: list[str] = field(default_factory=list)


@pytest.fixture
def server() -> Iterator[_Server]:
    state = _Server()

    class _Handler(BaseHTTPRequestHandler):
        def _reply(self, status: int, body: bytes, headers: dict[str, str]) -> None:
            if status == 0:
                # Drop the connection without any response.
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            state.paths.append(self.path)
            status, body = state.recall
            self._reply(status, body, {"Content-Type": "application/json"})

        def do_GET(self) -> None:
            state.paths.append(self.path)
            parts = urlsplit(self.path)
            if parts.path.startswith("/recall/events/"):
                event = parts.path.removeprefix("/recall/events/")
                status, body = state.events.get(event, (404, b'{"error":"unknown"}'))
                self._reply(status, body, {"Content-Type": "application/json"})
                return
            query = parse_qs(parts.query)
            key = (query["source_id"][0], query["source_version"][0])
            status, body, headers = state.sources.get(key, (404, b"", {}))
            self._reply(status, body, headers)

        def log_message(self, format: str, *args: object) -> None:
            return

    http = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    state.url = f"http://127.0.0.1:{http.server_port}"
    try:
        yield state
    finally:
        http.shutdown()
        http.server_close()
        thread.join(timeout=HANG_GUARD_SECONDS)


def _binding(**changes: object) -> dict[str, object]:
    binding: dict[str, object] = {
        "recall_event_id": EVENT_ID,
        "original_query": "q",
        "querying_by": "agent-a",
        "found": True,
        "source_snapshot_status": "unqualified",
    }
    binding.update(changes)
    return binding


def _stdlib_selected(*snippets: str) -> dict[str, object]:
    results = [
        {"name": "memory/semantic/a.md", "type": "semantic", "score": 0.5, "snippet": snippet}
        for snippet in snippets
    ]
    return {"results": results, "query": "q", "entities": [], "novelty": 0.5}


def _fastapi_selected(trace_snippet: str, key_point: str) -> dict[str, object]:
    return {
        "query": "q",
        "trace": "reasoning_traces/t.md",
        "score": 0.9,
        "snippet": trace_snippet,
        "semantic_memories": [{"path": "memory/semantic/a.md", "key_point": key_point}],
        "entities": [],
        "related": [],
        "before": [],
        "after": [],
        "cross_project": [],
        "novelty": 0.5,
        "elapsed_ms": 3.0,
    }


def _served(selected: dict[str, object], recording: str = "recorded", **binding: object) -> bytes:
    payload = dict(selected)
    payload["recall_contract"] = "source-bound-recall-v3"
    payload["recall_recording"] = recording
    payload["recall_binding"] = _binding(**binding) if recording == "recorded" else None
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _event(selected: dict[str, object], **changes: object) -> bytes:
    event: dict[str, Any] = {
        "kind": "served_recall_v3",
        "contract_version": "source-bound-recall-v3",
        **_binding(),
        "principal": {"querying_by": "agent-a", "source_ids": ["docs"]},
        "served_response": selected,
        "recorded_at": "2026-12-20T00:00:00+00:00",
    }
    event.update(changes)
    return json.dumps(event, ensure_ascii=False).encode("utf-8")


def _original(
    body: bytes = ORIGINAL_BYTES, digest: str | None = None
) -> tuple[int, bytes, dict[str, str]]:
    headers = {
        "Content-Type": "application/octet-stream",
        "X-Content-SHA256": digest or hashlib.sha256(body).hexdigest(),
    }
    return 200, body, headers


def _strict(server: _Server, *mappings: str, **changes: Any) -> RemanentiaHttpRecall:
    sources = tuple(SourceMapping.parse(text) for text in mappings) or (
        SourceMapping("semantic", "memory/semantic/a.md", PIN),
    )
    return RemanentiaHttpRecall(server.url, sources=sources, **changes)


def _arm(server: _Server, selected: dict[str, object]) -> None:
    server.recall = (200, _served(selected))
    server.events[EVENT_ID] = (200, _event(selected))
    server.sources[("docs", VERSION)] = _original()


@pytest.mark.asyncio
async def test_strict_stdlib_recall_admits_a_hit_bound_to_one_byte_range(server: _Server) -> None:
    _arm(server, _stdlib_selected(BOUND))

    result = await _strict(server).recall("q", top_k=3)

    assert result.abstained is False
    (hit,) = result.hits
    start = ORIGINAL_BYTES.find(BOUND.encode("utf-8"))
    assert start == ORIGINAL.find(BOUND) + 1  # "ü" is two UTF-8 bytes
    assert (hit.source, hit.kind, hit.snippet, hit.presentation) == (
        "memory/semantic/a.md",
        "semantic",
        BOUND,
        "boundary",
    )
    assert f"event {EVENT_ID}" in hit.provenance
    assert f"docs@{VERSION} bytes {start}-{start + len(BOUND)}" in hit.provenance
    assert "grant no permission" in result.note
    assert server.paths == [
        "/recall",
        f"/recall/events/{EVENT_ID}",
        f"/recall/sources?source_id=docs&source_version=sha256%3A{VERSION[7:]}",
    ]


@pytest.mark.asyncio
async def test_strict_fastapi_recall_reads_the_trace_and_the_key_points(server: _Server) -> None:
    selected = _fastapi_selected(BOUND, "Preamble.")
    _arm(server, selected)
    recall = _strict(
        server,
        f"trace:reasoning_traces/t.md=docs@{VERSION}",
        f"semantic:memory/semantic/a.md=docs@{VERSION}",
        dialect="fastapi",
    )

    result = await recall.recall("q", top_k=3)

    assert [(hit.kind, hit.snippet, hit.score) for hit in result.hits] == [
        ("trace", BOUND, 0.9),
        ("semantic", "Preamble.", None),
    ]
    assert result.source == "REMANENTIA fastapi HTTP"


@pytest.mark.parametrize("stage", ["acl", "scope", "identity", "changed"])
@pytest.mark.asyncio
async def test_each_revocation_of_the_live_replay_abstains(server: _Server, stage: str) -> None:
    selected = _stdlib_selected(BOUND)
    _arm(server, selected)
    if stage == "acl":
        server.sources[("docs", VERSION)] = (503, b"", {})
    elif stage == "scope":
        server.events[EVENT_ID] = (503, b'{"error":"scope"}')
    elif stage == "identity":
        server.recall = (200, _served(selected, recording="failed"))
    else:
        server.sources[("docs", VERSION)] = _original(ORIGINAL_BYTES + b"edit")

    result = await _strict(server).recall("q", top_k=3)

    assert result.abstained is True
    expected = {
        "acl": "no longer cover",
        "scope": "no longer cover",
        "identity": "did not record",
        "changed": "pinned digest",
    }
    assert expected[stage] in result.note

    _arm(server, selected)
    assert (await _strict(server).recall("q", top_k=3)).hits


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "served_recall_v2"},
        {"contract_version": "source-bound-recall-v2"},
        {"recall_event_id": "recall-00000000-0000-4000-8000-000000000000"},
        {"original_query": "other"},
        {"querying_by": "agent-b"},
        {"found": False},
        {"found": 1},
        {"found": 1.0},
        {"source_snapshot_status": "qualified"},
        {"principal": {"querying_by": "agent-b", "source_ids": ["docs"]}},
        {"principal": {"querying_by": "agent-a", "source_ids": ["other"]}},
        {"principal": {"querying_by": "agent-a", "source_ids": "docs"}},
        {"principal": {"querying_by": "agent-a", "source_ids": {"docs": True}}},
        {"principal": {"querying_by": "agent-a", "source_ids": None}},
        {"principal": None},
        {"served_response": _stdlib_selected("another snippet")},
    ],
)
@pytest.mark.asyncio
async def test_an_event_that_differs_from_the_served_recall_abstains(
    server: _Server, changes: dict[str, object]
) -> None:
    selected = _stdlib_selected(BOUND)
    _arm(server, selected)
    server.events[EVENT_ID] = (200, _event(selected, **changes))

    result = await _strict(server).recall("q", top_k=3)

    assert result.abstained is True
    assert "does not match" in result.note


@pytest.mark.asyncio
async def test_a_numeric_type_change_in_the_event_is_a_mismatch(server: _Server) -> None:
    selected = _stdlib_selected(BOUND)
    _arm(server, selected)
    stored = _stdlib_selected(BOUND)
    stored["novelty"] = 1
    server.recall = (200, _served({**selected, "novelty": 1.0}))
    server.events[EVENT_ID] = (200, _event(stored))

    result = await _strict(server).recall("q", top_k=3)

    assert "does not match" in result.note


@pytest.mark.asyncio
async def test_an_event_body_that_is_not_an_object_abstains(server: _Server) -> None:
    _arm(server, _stdlib_selected(BOUND))
    server.events[EVENT_ID] = (200, b"[]")

    assert "does not match" in (await _strict(server).recall("q", top_k=3)).note


@pytest.mark.parametrize(
    ("recording", "binding"),
    [
        ("disabled", {}),
        ("recorded", {"recall_event_id": "../escape"}),
        ("recorded", {"original_query": "other"}),
        ("recorded", {"found": False}),
        ("recorded", {"querying_by": " "}),
        ("recorded", {"source_snapshot_status": 1}),
        ("recorded", {"extra": "field"}),
    ],
)
@pytest.mark.asyncio
async def test_an_untrusted_binding_abstains_before_any_custody_read(
    server: _Server, recording: str, binding: dict[str, object]
) -> None:
    selected = _stdlib_selected(BOUND)
    _arm(server, selected)
    server.recall = (200, _served(selected, recording=recording, **binding))

    result = await _strict(server).recall("q", top_k=3)

    assert "did not record" in result.note
    assert server.paths == ["/recall"]


@pytest.mark.asyncio
async def test_another_contract_version_abstains(server: _Server) -> None:
    selected = _stdlib_selected(BOUND)
    _arm(server, selected)
    payload = json.loads(_served(selected))
    payload["recall_contract"] = "source-bound-recall-v2"
    server.recall = (200, json.dumps(payload).encode("utf-8"))

    assert "did not record" in (await _strict(server).recall("q", top_k=3)).note


@pytest.mark.asyncio
async def test_a_header_digest_that_disagrees_with_the_bytes_abstains(server: _Server) -> None:
    _arm(server, _stdlib_selected(BOUND))
    server.sources[("docs", VERSION)] = _original(digest="0" * 64)

    assert "pinned digest" in (await _strict(server).recall("q", top_k=3)).note


@pytest.mark.asyncio
async def test_only_snippets_that_occur_exactly_once_are_admitted(server: _Server) -> None:
    _arm(server, _stdlib_selected("Repeated line.", BOUND, "not in the original"))

    result = await _strict(server).recall("q", top_k=3)

    assert [hit.snippet for hit in result.hits] == [BOUND]


@pytest.mark.asyncio
async def test_no_unique_snippet_abstains(server: _Server) -> None:
    _arm(server, _stdlib_selected("Repeated line.", "not in the original"))

    assert "exactly once" in (await _strict(server).recall("q", top_k=3)).note


@pytest.mark.asyncio
async def test_unmapped_entries_are_never_read_or_admitted(server: _Server) -> None:
    _arm(server, _stdlib_selected(BOUND))
    recall = _strict(server, f"semantic:memory/semantic/other.md=docs@{VERSION}")

    result = await recall.recall("q", top_k=3)

    assert "maps to a pinned original" in result.note
    assert server.paths == ["/recall"]


@pytest.mark.asyncio
async def test_admitted_hits_are_capped_at_top_k(server: _Server) -> None:
    _arm(server, _fastapi_selected(BOUND, "Preamble."))
    recall = _strict(
        server,
        f"trace:reasoning_traces/t.md=docs@{VERSION}",
        f"semantic:memory/semantic/a.md=docs@{VERSION}",
        dialect="fastapi",
    )

    assert [hit.kind for hit in (await recall.recall("q", top_k=1)).hits] == ["trace"]


@pytest.mark.asyncio
async def test_advisory_fastapi_recall_is_labelled_and_unverified(server: _Server) -> None:
    server.recall = (200, _served(_fastapi_selected(BOUND, "Preamble.")))
    recall = RemanentiaHttpRecall(server.url, dialect="fastapi", mode="advisory")

    result = await recall.recall("q", top_k=3)

    assert [hit.snippet for hit in result.hits] == [BOUND, "Preamble."]
    assert all("advisory, not rights-verified" in hit.provenance for hit in result.hits)
    assert server.paths == ["/recall"]


@pytest.mark.parametrize(
    ("dialect", "selected", "message"),
    [
        ("stdlib", _fastapi_selected(BOUND, "x"), "malformed results list"),
        ("fastapi", _stdlib_selected(BOUND), "malformed semantic memory list"),
        ("fastapi", {"query": "q", "context": "text", "elapsed_ms": 1.0}, "context format"),
        ("fastapi", {**_fastapi_selected(BOUND, "x"), "trace": 7}, "malformed trace"),
        ("fastapi", {**_fastapi_selected(BOUND, "x"), "snippet": None}, "malformed trace"),
        ("fastapi", {**_fastapi_selected(BOUND, "x"), "semantic_memories": [1]}, "semantic memory"),
        (
            "fastapi",
            {**_fastapi_selected(BOUND, "x"), "semantic_memories": [{"path": "a"}]},
            "semantic memory",
        ),
        (
            "fastapi",
            {**_fastapi_selected(BOUND, "x"), "semantic_memories": [{"key_point": "a"}]},
            "malformed result",
        ),
        ("fastapi", {**_fastapi_selected(BOUND, "x"), "score": True}, "malformed score"),
    ],
)
@pytest.mark.asyncio
async def test_a_response_outside_the_named_dialect_is_refused(
    server: _Server,
    dialect: Literal["stdlib", "fastapi"],
    selected: dict[str, object],
    message: str,
) -> None:
    server.recall = (200, _served(selected))
    recall = RemanentiaHttpRecall(server.url, dialect=dialect, mode="advisory")

    with pytest.raises(ValueError, match=message):
        await recall.recall("q", top_k=3)


@pytest.mark.asyncio
async def test_fastapi_items_without_text_are_left_out(server: _Server) -> None:
    selected = _fastapi_selected("", "")
    selected["semantic_memories"] = [
        {"path": "memory/semantic/empty.md", "key_point": " "},
        {"path": "memory/semantic/a.md", "key_point": "Preamble."},
    ]
    server.recall = (200, _served({**selected, "trace": None}))
    recall = RemanentiaHttpRecall(server.url, dialect="fastapi", mode="advisory")

    assert [hit.snippet for hit in (await recall.recall("q", top_k=3)).hits] == ["Preamble."]

    server.recall = (200, _served({**selected, "trace": " ", "snippet": BOUND}))
    assert [hit.kind for hit in (await recall.recall("q", top_k=3)).hits] == ["semantic"]


@pytest.mark.asyncio
async def test_duplicate_json_members_are_refused(server: _Server) -> None:
    server.recall = (200, b'{"query":"q","query":"q","results":[]}')
    recall = RemanentiaHttpRecall(server.url, mode="advisory")

    with pytest.raises(ValueError, match="invalid JSON"):
        await recall.recall("q", top_k=3)


@pytest.mark.asyncio
async def test_an_original_served_as_another_media_type_is_refused(server: _Server) -> None:
    _arm(server, _stdlib_selected(BOUND))
    server.sources[("docs", VERSION)] = (200, ORIGINAL_BYTES, {"Content-Type": "text/plain"})

    with pytest.raises(ValueError, match="non-binary original"):
        await _strict(server).recall("q", top_k=3)


@pytest.mark.asyncio
async def test_a_dropped_custody_connection_is_a_request_failure(server: _Server) -> None:
    _arm(server, _stdlib_selected(BOUND))
    server.events[EVENT_ID] = (0, b"")

    with pytest.raises(RuntimeError, match="memory service request failed"):
        await _strict(server).recall("q", top_k=3)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"dialect": "graphql"}, "dialect must be stdlib or fastapi"),
        ({"mode": "trusting"}, "mode must be strict or advisory"),
        ({"sources": [SourceMapping("semantic", "a", PIN)]}, "tuple of SourceMapping"),
        ({"sources": ("semantic:a=docs@" + VERSION,)}, "tuple of SourceMapping"),
        (
            {"sources": tuple(SourceMapping("semantic", f"a{i}", PIN) for i in range(17))},
            "at most 16",
        ),
        ({"sources": ()}, "needs at least one pinned memory source"),
        ({"mode": "advisory", "sources": (SourceMapping("semantic", "a", PIN),)}, "only to strict"),
        (
            {"sources": (SourceMapping("semantic", "a", PIN), SourceMapping("semantic", "a", PIN))},
            "mapped only once",
        ),
    ],
)
def test_recall_policy_is_validated_at_construction(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        RemanentiaHttpRecall("http://127.0.0.1:8001", **changes)


def test_a_source_mapping_reads_names_with_colons_and_equals_signs() -> None:
    mapping = SourceMapping.parse(f"trace:notes/a=b:c.md=docs@{VERSION}")
    assert (mapping.kind, mapping.name, mapping.source) == ("trace", "notes/a=b:c.md", PIN)
    assert PIN.digest == VERSION.removeprefix("sha256:")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("semantic", "KIND:NAME=SOURCE_ID@sha256:HEX"),
        ("semantic:a.md", "KIND:NAME=SOURCE_ID@sha256:HEX"),
        ("semantic:a.md=docs", "KIND:NAME=SOURCE_ID@sha256:HEX"),
        (f"Semantic:a.md=docs@{VERSION}", "lowercase word"),
        (f"semantic: =docs@{VERSION}", "non-empty text"),
        (f"semantic:a\x01.md=docs@{VERSION}", "without controls"),
        (f"semantic:a.md=do/cs@{VERSION}", "source id"),
        ("semantic:a.md=docs@sha256:ABC", "source version"),
        ("semantic:a.md=docs@md5:" + "a" * 32, "source version"),
    ],
)
def test_malformed_source_mappings_are_refused(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        SourceMapping.parse(text)
