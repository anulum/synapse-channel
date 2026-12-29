# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — an address the URL library refuses is refused in our own words
"""What the program says to an address whose host or port cannot be read.

``urlsplit`` raises for ``http://[x`` on every CPython and, since 3.16, also for a port
that is no number from 0 to 65535. Its text used to reach the caller, and the A2A bridge
closed the connection without an answer.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.error import URLError

import pytest

from a2a_server_helpers import HandlerHarness
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.a2a_bind_exposure import a2a_endpoint_scheme_warnings
from synapse_channel.a2a_client import A2AOutboundClient
from synapse_channel.a2a_errors import A2AValidationError
from synapse_channel.a2a_interop_trace import parse_endpoint
from synapse_channel.a2a_push import http_push_deliverer
from synapse_channel.a2a_validation import validate_webhook_url
from synapse_channel.claude_plugin_install import ClaudePluginInstallError, render_plugin
from synapse_channel.cli import main
from synapse_channel.client.chat_backends import OpenAIChatClient
from synapse_channel.client.diagnostics import check_exposure
from synapse_channel.client.local_endpoints import LocalEndpointError, normalise_endpoint
from synapse_channel.core.http_response import fetch_http_bounded
from synapse_channel.core.operation_records import OperationRecordError, decode_operation_record
from synapse_channel.core.url_parts import names_a_host, names_only_an_endpoint, split_url
from synapse_channel.hub_inbox_cursor import hub_inbox_cursor_path
from synapse_channel.restore_grace import health_reading

UNREADABLE = ["//[x/y", "//host.example:99999/y", "//host.example:name/y"]
"""An invalid host and two invalid ports, each without its scheme."""


def _repository(address: str) -> object:
    return decode_operation_record(
        {
            "record": "declare",
            "task_id": "T",
            "operation_id": "op-1",
            "epoch": 3,
            "effect": "git_publication",
            "effect_target": {"repository": address, "branch": "main", "revision": "b" * 40},
        }
    ).target


@pytest.mark.parametrize("address", UNREADABLE)
def test_an_unreadable_address_has_no_parts_and_never_raises(address: str) -> None:
    """The three checks agree on every CPython, whichever read the library refuses."""
    assert split_url(f"https:{address}") is None
    assert not names_a_host(f"https:{address}", {"https"})
    assert not names_only_an_endpoint(f"https:{address}", {"https"})


@pytest.mark.parametrize(
    ("address", "host", "endpoint"),
    [
        ("wss://hub.example:8876/path", True, True),
        ("wss://[::1]:0", True, True),
        ("ws://hub.example", False, False),
        ("wss:///path", False, False),
        ("wss://user@hub.example", True, False),
        ("wss://:secret@hub.example", True, False),
        ("wss://hub.example?token=x", True, False),
        ("wss://hub.example#part", True, False),
    ],
)
def test_the_checks_tell_a_host_from_a_plain_endpoint(
    address: str, host: bool, endpoint: bool
) -> None:
    """An endpoint has a host and nothing in which a secret could travel."""
    assert names_a_host(address, {"wss"}) is host
    assert names_only_an_endpoint(address, {"wss"}) is endpoint


_CALLS: dict[str, tuple[type[Exception], str, Callable[[str], Any]]] = {
    "a2a client": (ValueError, "a2a client endpoint has an", lambda a: A2AOutboundClient(a)),
    "interop trace": (ValueError, "a2a interop trace endpoint has an", parse_endpoint),
    "push target": (
        URLError,
        "webhookUrl has an",
        lambda a: http_push_deliverer({"url": a, "headers": {}, "payload": {}}),
    ),
    "webhook": (A2AValidationError, "webhookUrl has an", validate_webhook_url),
    "chat backend": (
        ValueError,
        "chat backend URL has an",
        lambda a: OpenAIChatClient(
            api_key="", model="m", base_url=a, timeout_seconds=HANG_GUARD_SECONDS
        ),
    ),
    "model endpoint": (LocalEndpointError, "a model endpoint has an", normalise_endpoint),
}


@pytest.mark.parametrize("address", UNREADABLE)
@pytest.mark.parametrize("place", sorted(_CALLS))
def test_every_place_refuses_an_unreadable_address_in_its_own_words(
    place: str, address: str
) -> None:
    """The error keeps its type and names the host or port, not the library's reason."""
    expected, words, call = _CALLS[place]
    with pytest.raises(expected, match=f"{words} invalid host or port"):
        call(f"http:{address}")


@pytest.mark.parametrize("address", UNREADABLE)
def test_checks_with_one_refusal_give_it_to_an_unreadable_address(
    address: str, tmp_path: Path
) -> None:
    """The refusal that covers every wrong address covers this one too."""
    with pytest.raises(ValueError, match="WebSocket endpoint without inline credentials"):
        hub_inbox_cursor_path(tmp_path, f"ws:{address}", "P/a")
    with pytest.raises(ClaudePluginInstallError, match="hub URI needs a host"):
        render_plugin(identity="P/a", uri=f"ws:{address}", token_file=None, synapse_bin=None)
    with pytest.raises(ValueError, match="expected a URL with a host"):
        fetch_http_bounded(f"https:{address}", timeout=HANG_GUARD_SECONDS, limit=10, purpose="test")
    assert health_reading(f"ws:{address}") is None


@pytest.mark.parametrize("address", UNREADABLE)
def test_the_reports_name_an_unreadable_address(address: str) -> None:
    """A check that reports, instead of refusing, reports this too."""
    exposure = check_exposure(f"ws:{address}", token="t")
    assert (exposure.status, "invalid host or port" in exposure.detail) == ("fail", True)
    (warning,) = a2a_endpoint_scheme_warnings(f"https:{address}", tls_active=True)
    assert "has an invalid host or port" in warning


@pytest.mark.parametrize(
    ("command", "words"),
    [
        (
            ["multihub", "follow", "--peer-uri", "ws:{}"],
            "could not follow peer hub: invalid host or port",
        ),
        (["a2a-client", "--endpoint-url", "http:{}"], "a2a client endpoint has an invalid host"),
    ],
)
@pytest.mark.parametrize("address", UNREADABLE)
def test_a_command_names_the_address_it_cannot_read(
    command: list[str], words: str, address: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command ends with its own message and no traceback."""
    assert main([word.format(address) for word in command]) != 0
    assert words in capsys.readouterr().err


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
@pytest.mark.parametrize("address", UNREADABLE)
def test_the_a2a_server_answers_a_target_that_is_no_address(method: str, address: str) -> None:
    """The caller gets a 400 with a reason; the connection used to end without an answer."""
    status, body = HandlerHarness(method, f"http:{address}").run()
    assert status == 400
    assert body["detail"] == "The request target has an invalid host or port"
    assert body["error"]["details"][0]["reason"] == "A2A_HTTP_INVALID_TARGET"


@pytest.mark.parametrize(
    "address",
    [
        "ssh://git@host:group/name",
        "https://[x/name",
        "https://host:99999/name",
        "a b://host/name",
        "git+ssh://git@host/name",
        "git+https://host/name",
        "ssh://git@[::1]:22/name",
        "https://host/group/@scope/name",
        "https://host//group/name",
        "file:///srv/git/name",
        "git@host:group/name",
    ],
)
def test_a_repository_name_is_kept_as_it_was_declared(address: str) -> None:
    """The hub journals the name and never opens it, so its host and port are not judged."""
    assert _repository(address) == {
        "repository": address,
        "branch": "main",
        "revision": "b" * 40,
    }


@pytest.mark.parametrize(
    ("address", "words"),
    [
        ("https://user@[x/name", "a credential"),
        ("HTTPS://user@host:99999/name", "a credential"),
        ("http://user@host/name", "a credential"),
        ("ssh://git:secret@host:group/name", "a credential"),
        ("https://[x/name?access_token=x", "a query or fragment"),
        ("ssh://git@host:group/name#part", "a query or fragment"),
        ("host/name?token=x&next=https://other", "a query or fragment"),
        ("host/name#https://other", "a query or fragment"),
        ("//git:secret@host/name://other", "a credential"),
        ("//x/https://user:secret@host/name", "a credential"),
        ("a//b/https://token@host/name", "a credential"),
        ("https://host/https://token@other/name", "a credential"),
        ("git+https://token@host/name", "a credential"),
        ("git+HTTP://token@host/name", "a credential"),
        ("https:///token@host/name", "a credential"),
        ("ssh:////git:secret@host/name", "a credential"),
        ("ssh://git%3Asecret@host/name", "a credential"),
        ("ssh://git%3asecret@host/name", "a credential"),
    ],
)
def test_a_repository_name_never_carries_a_credential(address: str, words: str) -> None:
    """Neither an unreadable host nor an address that comes late hides it from the check."""
    with pytest.raises(OperationRecordError, match=f"cannot carry {words}"):
        _repository(address)
