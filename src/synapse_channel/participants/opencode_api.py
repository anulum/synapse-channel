# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — authenticated OpenCode server participant
"""Drive the pinned OpenCode server API with bounded stdlib HTTP requests."""

from __future__ import annotations

import asyncio
import http.client
import json
import threading
from abc import abstractmethod
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from contextvars import copy_context
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.http_response import DEFAULT_RESPONSE_LIMIT, BoundedReadError, read_framed
from synapse_channel.core.protocol import loads_document
from synapse_channel.participants.envelope import (
    TurnRequest,
    TurnResult,
    build_turn_result,
    error_turn_result,
    stamp_model,
)
from synapse_channel.participants.headless_opencode import compose_opencode_prompt
from synapse_channel.participants.opencode_auth import (
    basic_authorization,
    load_password_file,
    validate_endpoint,
)
from synapse_channel.participants.opencode_stream import (
    OPENCODE_SCHEMA_VERIFIED,
    OPENCODE_SCHEMA_VERSION,
    parse_opencode_api_response,
)
from synapse_channel.participants.participant import ParticipantChannel, ParticipantHealth

DEFAULT_ENDPOINT = "http://127.0.0.1:4096"
DEFAULT_TIMEOUT = 600.0
MAX_RESPONSE_BYTES = DEFAULT_RESPONSE_LIMIT

# Blocking prompt requests can occupy every worker in the event loop's pool.
# Abort requests need separate capacity. Threads start only on first use.
_ABORT_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="opencode-abort")


class OpenCodeApiError(SynapseError, RuntimeError):
    """The OpenCode API failed negotiation, transport, or schema validation."""

    code = "opencode_api"


class HttpRequester(Protocol):
    """Injectable bounded HTTP request boundary."""

    @abstractmethod
    def __call__(
        self,
        method: str,
        url: str,
        body: bytes | None,
        headers: Mapping[str, str],
        *,
        timeout: float,
    ) -> tuple[int, bytes]:
        """Return an HTTP status and bounded response body."""


@dataclass
class _Turn:
    """Cancellation marker and dispatch ownership for exactly one invocation."""

    cancelled: threading.Event = field(default_factory=threading.Event)
    session: str = ""


def _default_requester(
    method: str,
    url: str,
    body: bytes | None,
    headers: Mapping[str, str],
    *,
    timeout: float,
) -> tuple[int, bytes]:
    """Send a fixed API route on the origin admitted by validate_endpoint."""
    parsed = urlsplit(url)
    connection_type = (
        http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    )
    target = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
    try:
        with closing(connection_type(parsed.netloc, timeout=timeout)) as connection:
            connection.request(method, target, body=body, headers=dict(headers))
            with connection.getresponse() as response:
                return response.status, read_framed(response, limit=MAX_RESPONSE_BYTES)
    except BoundedReadError as exc:
        reason = {
            "invalid_content_length": "OpenCode returned an invalid Content-Length.",
            "response_too_large": "OpenCode response exceeds the bounded size limit.",
        }.get(str(exc), "OpenCode returned an invalid or incomplete HTTP response.")
        raise OpenCodeApiError(reason) from None
    except (OSError, http.client.HTTPException):
        raise OpenCodeApiError("OpenCode HTTP request failed.") from None


def _model_ref(model: str) -> dict[str, str] | None:
    if not model:
        return None
    provider, separator, model_id = model.partition("/")
    if not separator or not provider or not model_id:
        raise OpenCodeApiError("OpenCode API model must be provider/model.")
    return {"providerID": provider, "modelID": model_id}


class OpenCodeApiParticipant:
    """An OpenCode session driven through the source-pinned server API.

    The constructor configures an API seat with a bounded per-operation socket
    timeout.

    Each turn owns its cancellation marker. Distinct sessions may run
    concurrently, while a session with a pending prompt or abort stays busy.
    """

    def __init__(
        self,
        identity: str,
        *,
        directory: str | Path = ".",
        model: str = "",
        endpoint: str = DEFAULT_ENDPOINT,
        username: str = "opencode",
        password_file: str | None = None,
        allow_insecure_http: bool = False,
        requester: HttpRequester = _default_requester,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        if not 0 < timeout <= threading.TIMEOUT_MAX:
            raise ValueError("OpenCode timeout must be positive and within the system limit.")
        self._identity = identity
        self._directory = Path(directory).expanduser().resolve()
        self._model = model
        self._endpoint = validate_endpoint(endpoint, allow_insecure_http=allow_insecure_http)
        self._username = username
        self._password_file = password_file
        self._requester = requester
        self._timeout = timeout
        self._active_lock = threading.Lock()
        self._active: set[str] = set()
        self._aborting: set[str] = set()

    @property
    def identity(self) -> str:
        """Return the participant identity."""
        return self._identity

    @property
    def channel(self) -> ParticipantChannel:
        """Return the API transport channel."""
        return ParticipantChannel.API

    def _headers(self, *, body: bool = False) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if body:
            headers["Content-Type"] = "application/json"
        if self._password_file:
            headers["Authorization"] = basic_authorization(
                self._username, load_password_file(self._password_file)
            )
        return headers

    def _url(self, path: str, *, directory: bool = False) -> str:
        url = f"{self._endpoint}{path}"
        return f"{url}?{urlencode({'directory': str(self._directory)})}" if directory else url

    def _json_request(
        self,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None = None,
        *,
        directory: bool = False,
        dispatch: tuple[_Turn, str] | None = None,
    ) -> Any:
        """Decode only a successful JSON response under the document depth bound."""
        body = (
            json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        )
        url = self._url(path, directory=directory)
        headers = self._headers(body=payload is not None)
        if dispatch is not None:
            self._reserve(*dispatch)
        status, raw = self._requester(method, url, body, headers, timeout=self._timeout)
        if status < 200 or status >= 300:
            raise OpenCodeApiError(f"OpenCode API returned HTTP {status}.")
        try:
            return loads_document(raw)
        except ValueError:
            raise OpenCodeApiError("OpenCode API returned a non-JSON response.") from None

    def _negotiate(self) -> None:
        """Admit only a healthy server matching the verified schema."""
        health = self._json_request("GET", "/global/health")
        if not isinstance(health, dict):
            raise OpenCodeApiError("OpenCode health response has an invalid shape.")
        if (
            not OPENCODE_SCHEMA_VERIFIED
            or health.get("healthy") is not True
            or health.get("version") != OPENCODE_SCHEMA_VERSION
        ):
            raise OpenCodeApiError(
                f"OpenCode server is not verified schema {OPENCODE_SCHEMA_VERSION}."
            )

    def health(self) -> ParticipantHealth:
        """Probe exact server health and schema version without taking a turn."""
        try:
            self._negotiate()
        except (OSError, ValueError, OpenCodeApiError) as exc:
            return ParticipantHealth(self._identity, self.channel, False, str(exc))
        return ParticipantHealth(
            self._identity,
            self.channel,
            True,
            f"OpenCode API {OPENCODE_SCHEMA_VERSION} at {self._endpoint}",
        )

    def _create_session(self) -> str:
        response = self._json_request("POST", "/session", {}, directory=True)
        if not isinstance(response, dict):
            raise OpenCodeApiError("OpenCode session-create response has an invalid shape.")
        session_id: object = response.get("id")
        if not isinstance(session_id, str) or not session_id:
            raise OpenCodeApiError("OpenCode session-create response has an invalid shape.")
        return session_id

    def _abort(self, session_id: str) -> None:
        self._json_request("POST", f"/session/{quote(session_id, safe='')}/abort", directory=True)

    def _prompt(self, session_id: str, request: TurnRequest, turn: _Turn) -> Mapping[str, Any]:
        """Prepare the prompt before reserving its session at transport handoff."""
        payload: dict[str, Any] = {
            "parts": [
                {
                    "type": "text",
                    "text": compose_opencode_prompt(request.context, request.prompt),
                }
            ]
        }
        model = _model_ref(self._model)
        if model is not None:
            payload["model"] = model
        response = self._json_request(
            "POST",
            f"/session/{quote(session_id, safe='')}/message",
            payload,
            directory=True,
            dispatch=(turn, session_id),
        )
        if not isinstance(response, dict):
            raise OpenCodeApiError("OpenCode prompt response has an invalid shape.")
        return response

    def run_turn(self, request: TurnRequest) -> TurnResult:
        """Run a synchronous turn with its own session reservation."""
        return self._run_turn(request, _Turn())

    def _reserve(self, turn: _Turn, session_id: str) -> None:
        """Serialize dispatch and cancellation without holding the lock across HTTP."""
        with self._active_lock:
            if turn.cancelled.is_set():
                raise OpenCodeApiError("OpenCode turn cancelled before dispatch.")
            if session_id in self._active or session_id in self._aborting:
                raise OpenCodeApiError("OpenCode session already has an active turn or abort.")
            self._active.add(session_id)
            turn.session = session_id

    def _run_turn(self, request: TurnRequest, turn: _Turn) -> TurnResult:
        """Negotiate, reserve the requested session and check the reply belongs to it."""
        try:
            self._negotiate()
            if turn.cancelled.is_set():
                raise OpenCodeApiError("OpenCode turn cancelled during negotiation.")
            session_id = request.resume_session or self._create_session()
            outcome = parse_opencode_api_response(self._prompt(session_id, request, turn))
            if outcome.session_id and outcome.session_id != session_id:
                raise OpenCodeApiError("OpenCode reply belongs to another session.")
            return build_turn_result(
                participant=self._identity,
                channel=self.channel,
                request=request,
                outcome=outcome,
            )
        except (OSError, ValueError, OpenCodeApiError) as exc:
            return error_turn_result(
                participant=self._identity,
                channel=self.channel,
                request=request,
                reason=str(exc),
            )
        finally:
            with self._active_lock:
                self._active.discard(turn.session)
                turn.session = ""

    def _abort_reserved(self, session_id: str) -> None:
        """Keep a session unavailable until the remote abort attempt finishes."""
        try:
            self._abort(session_id)
        except (OSError, ValueError, OpenCodeApiError):
            pass
        finally:
            with self._active_lock:
                self._aborting.discard(session_id)

    async def take_turn(self, request: TurnRequest) -> TurnResult:
        """Run off-loop and best-effort abort only this invocation's dispatched session."""
        turn = _Turn()
        try:
            result = await asyncio.to_thread(self._run_turn, request, turn)
            return stamp_model(result, self._model)
        except asyncio.CancelledError:
            with self._active_lock:
                turn.cancelled.set()
                session_id = turn.session
                if session_id:
                    self._aborting.add(session_id)
            if session_id:
                context = copy_context()
                abort = asyncio.get_running_loop().run_in_executor(
                    _ABORT_POOL, lambda: context.run(self._abort_reserved, session_id)
                )
                await asyncio.shield(abort)
            raise
