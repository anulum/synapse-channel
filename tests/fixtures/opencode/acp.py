# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — real OpenCode ACP acceptance exchange
"""Perform bounded ACP exchanges with a real OpenCode process."""

from __future__ import annotations

import contextlib
import json
import queue
import subprocess
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import IO, Any

from hang_guard import HANG_GUARD_SECONDS

_INITIALIZE_PARAMS = {
    "protocolVersion": 1,
    "clientCapabilities": {"_meta": {"terminal-auth": True}},
    "clientInfo": {"name": "synapse-channel-test", "version": "0.1.0"},
}


def _close_main_pipes(*streams: IO[str]) -> None:
    """Close the pipes the main thread owns; a dead child's stdin may refuse a flush."""
    for stream in streams:
        with contextlib.suppress(OSError):
            stream.close()


def _start_acp_initialize(
    binary: str,
    cwd: Path,
    env: Mapping[str, str],
) -> tuple[subprocess.Popen[str], IO[str], IO[str], queue.Queue[str], threading.Thread]:
    """Start one ACP process and a thread that owns its stdout."""
    process = subprocess.Popen(
        [binary, "acp", "--cwd", str(cwd)],
        cwd=cwd,
        env=dict(env),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if process.stdin is None or process.stdout is None or process.stderr is None:
        process.kill()
        raise AssertionError("OpenCode ACP pipes were not created")
    stdin = process.stdin
    stdout = process.stdout
    stderr_stream = process.stderr
    responses: queue.Queue[str] = queue.Queue()

    def _read_response() -> None:
        # The reader owns stdout and closes it: closing it from the main thread
        # while this read is blocked would wait on the buffer lock.
        try:
            for line in stdout:
                responses.put(line)
        finally:
            stdout.close()

    reader = threading.Thread(target=_read_response, daemon=True)
    reader.start()
    return process, stdin, stderr_stream, responses, reader


def acp_initialize(
    binary: str,
    *,
    cwd: Path,
    env: Mapping[str, str],
) -> tuple[dict[str, Any], str]:
    """Perform one real ACP initialize exchange and close cleanly on stdin EOF."""
    process, stdin, stderr_stream, responses, reader = _start_acp_initialize(binary, cwd, env)
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": _INITIALIZE_PARAMS,
    }
    try:
        stdin.write(json.dumps(request) + "\n")
        stdin.flush()
        line = responses.get(timeout=HANG_GUARD_SECONDS)
        stdin.close()
        process.wait(timeout=10)
        stderr = stderr_stream.read()
        if process.returncode != 0:
            raise AssertionError(f"OpenCode ACP exited {process.returncode}: {stderr[-2000:]}")
        decoded = json.loads(line)
        if not isinstance(decoded, dict):
            raise AssertionError("OpenCode ACP returned a non-object JSON-RPC response")
        return decoded, stderr
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        reader.join(timeout=2)
        _close_main_pipes(stdin, stderr_stream)


def _start_acp_prompt(
    binary: str,
    cwd: Path,
    env: Mapping[str, str],
) -> tuple[
    subprocess.Popen[str],
    IO[str],
    IO[str],
    queue.Queue[str],
    list[str],
    threading.Thread,
]:
    """Start one ACP process and collect session updates from its stdout."""
    process = subprocess.Popen(
        [binary, "acp", "--cwd", str(cwd)],
        cwd=cwd,
        env=dict(env),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if process.stdin is None or process.stdout is None or process.stderr is None:
        process.kill()
        raise AssertionError("OpenCode ACP pipes were not created")
    stdin = process.stdin
    stdout = process.stdout
    stderr_stream = process.stderr
    responses: queue.Queue[str] = queue.Queue()
    chunks: list[str] = []

    def _read_response() -> None:
        # The reader owns stdout and closes it: closing it from the main thread
        # while this read is blocked would wait on the buffer lock.
        try:
            for line in stdout:
                responses.put(line)
        finally:
            stdout.close()

    reader = threading.Thread(target=_read_response, daemon=True)
    reader.start()
    return process, stdin, stderr_stream, responses, chunks, reader


def _exchange_acp_prompt(
    stdin: IO[str],
    responses: queue.Queue[str],
    chunks: list[str],
    request_id: int,
    method: str,
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """Send one ACP request and return its reply, keeping session text updates."""
    stdin.write(
        json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}) + "\n"
    )
    stdin.flush()
    for _ in range(256):
        try:
            message = json.loads(responses.get(timeout=HANG_GUARD_SECONDS))
        except queue.Empty as exc:
            raise AssertionError(f"OpenCode ACP {method} timed out") from exc
        if not isinstance(message, dict):
            raise AssertionError("OpenCode ACP returned a non-object JSON-RPC message")
        if message.get("method") == "session/update":
            update = message.get("params", {}).get("update", {})
            content = update.get("content", {})
            if isinstance(content, dict) and isinstance(content.get("text"), str):
                chunks.append(content["text"])
        if message.get("id") == request_id:
            return message
    raise AssertionError(f"OpenCode ACP {method} exceeded the bounded message count")


def acp_session_prompt(
    binary: str,
    *,
    cwd: Path,
    env: Mapping[str, str],
    prompt: str,
) -> tuple[str, str, str, str]:
    """Exercise ACP session creation and one scripted-provider prompt."""
    process, stdin, stderr_stream, responses, chunks, reader = _start_acp_prompt(binary, cwd, env)
    try:
        initialize = _exchange_acp_prompt(
            stdin, responses, chunks, 1, "initialize", _INITIALIZE_PARAMS
        )
        if initialize.get("result", {}).get("protocolVersion") != 1:
            raise AssertionError("OpenCode ACP initialize protocol changed")
        session = _exchange_acp_prompt(
            stdin, responses, chunks, 2, "session/new", {"cwd": str(cwd), "mcpServers": []}
        )
        session_id = session.get("result", {}).get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            raise AssertionError("OpenCode ACP did not create a session")
        result = _exchange_acp_prompt(
            stdin,
            responses,
            chunks,
            3,
            "session/prompt",
            {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]},
        )
        stop_reason = result.get("result", {}).get("stopReason")
        if not isinstance(stop_reason, str):
            raise AssertionError("OpenCode ACP prompt has no stop reason")
        stdin.close()
        process.wait(timeout=10)
        stderr = stderr_stream.read()
        if process.returncode != 0:
            raise AssertionError(f"OpenCode ACP exited {process.returncode}: {stderr[-2000:]}")
        return session_id, stop_reason, "".join(chunks), stderr
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        reader.join(timeout=2)
        _close_main_pipes(stdin, stderr_stream)
