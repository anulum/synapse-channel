# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — every outbound HTTP caller closes a refused response at once
"""Pin that each outbound HTTP caller closes a refused response before moving on.

A refused ``urllib`` request raises :class:`~urllib.error.HTTPError`, which still
holds the response and its socket. Callers that swallow it in a broad ``OSError``
or ``Exception`` handler, or let it propagate, must close it first; otherwise the
socket stays open until garbage collection (Python 3.14 warns about each one).
"""

from __future__ import annotations

import importlib.util
import io
import sys
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from synapse_channel import a2a_push, restore_grace, safe_webhook_transport, update_check
from synapse_channel.client import launcher
from synapse_channel.participants import api_ollama

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def _refusal(code: int = 503) -> urllib.error.HTTPError:
    """Return a refused response that still holds an open body."""
    return urllib.error.HTTPError(
        "https://example.invalid/", code, "refused", Message(), io.BytesIO(b"body")
    )


def _raising(refusal: urllib.error.HTTPError) -> Any:
    """Return an ``urlopen``-compatible callable that raises ``refusal``."""

    def opener(*_args: object, **_kwargs: object) -> object:
        raise refusal

    return opener


def _tool(name: str) -> ModuleType:
    """Load one standalone tool script under a private module name."""
    spec = importlib.util.spec_from_file_location(f"refusal_probe_{name}", TOOLS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_restore_grace_health_reading_closes_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = _refusal(403)
    monkeypatch.setattr(urllib.request, "urlopen", _raising(refusal))
    assert restore_grace.health_reading("ws://127.0.0.1:9") is None
    assert refusal.fp.closed


def test_the_update_check_closes_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = _refusal(404)
    monkeypatch.setattr(urllib.request, "urlopen", _raising(refusal))
    assert update_check._fetch_latest(url="https://pypi.org/pypi/synapse-channel/json") is None
    assert refusal.fp.closed


def test_the_launcher_model_detection_closes_a_refusal() -> None:
    refusal = _refusal(500)
    assert launcher.detect_model(["llama"], opener=_raising(refusal)) is None
    assert refusal.fp.closed


def test_the_ollama_poster_closes_a_refusal_it_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = _refusal(502)
    monkeypatch.setattr(urllib.request, "urlopen", _raising(refusal))
    with pytest.raises(urllib.error.HTTPError) as raised:
        api_ollama._default_poster("http://127.0.0.1:9/api/generate", b"{}", timeout=1.0)
    assert raised.value is refusal
    assert refusal.fp.closed


def test_an_a2a_push_closes_a_refusal_it_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = _refusal(410)
    opener = SimpleNamespace(open=_raising(refusal))
    monkeypatch.setattr(safe_webhook_transport, "build_safe_opener", lambda **_options: opener)
    client = a2a_push.WebhookDeliveryClient(allow_local_targets=True, allow_insecure_http=True)
    delivery = {"url": "http://127.0.0.1:9/hook", "headers": {}, "payload": {"id": "task-1"}}
    with pytest.raises(urllib.error.HTTPError) as raised:
        client.deliver(delivery)
    assert raised.value is refusal
    assert refusal.fp.closed


def test_the_vendor_watch_fetch_closes_a_refusal_it_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    watch = _tool("vendor_watch")
    refusal = _refusal(403)
    monkeypatch.setattr(watch, "urlopen", _raising(refusal))
    url = next(iter(watch.SOURCES.values()))[1]
    with pytest.raises(urllib.error.HTTPError):
        watch.fetch_source(url)
    assert refusal.fp.closed


def test_the_vendor_discovery_fetch_closes_a_refusal_it_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    discovery = _tool("vendor_discovery")
    refusal = _refusal(429)
    monkeypatch.setattr(discovery, "urlopen", _raising(refusal))
    with pytest.raises(urllib.error.HTTPError):
        discovery.fetch_json(discovery.MODEL_URL)
    assert refusal.fp.closed


def test_the_pi_pin_download_closes_a_refusal_it_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    pins = _tool("sync_pi_dependency_pins")
    refusal = _refusal(404)
    monkeypatch.setattr(pins.urllib.request, "urlopen", _raising(refusal))
    pin = SimpleNamespace(tarball="https://registry.npmjs.org/example/-/example-1.0.0.tgz")
    with pytest.raises(urllib.error.HTTPError):
        pins._read_pinned_archive(pin, None, b"")
    assert refusal.fp.closed
