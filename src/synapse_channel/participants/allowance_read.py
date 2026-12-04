# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded native CLI quota reads
"""Query fixed read-only vendor commands under the inherited seat login."""

from __future__ import annotations

import asyncio
import json
import os
import signal
from asyncio import create_subprocess_exec
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Final, cast

from synapse_channel import __version__
from synapse_channel.core.errors import SynapseError
from synapse_channel.participants.allowance import AllowanceWindow, Reader, cli_version
from synapse_channel.participants.allowance_adapters import (
    allowance_windows,
    decode_allowance_json,
    object_data,
)

ALLOWANCE_INPUT_LIMIT: Final = 1_048_576
_LIVE_ARGUMENTS = {"agy": ("usage", "--json"), "grok": ("usage", "--json")}


class AllowanceReadError(SynapseError, RuntimeError):
    """A bounded failure code that can be reported without vendor diagnostics."""

    code = "allowance_read"


@asynccontextmanager
async def _child(
    argv: tuple[str, ...], *, interactive: bool = False
) -> AsyncIterator[asyncio.subprocess.Process]:
    """Own one bounded vendor child and discard its unfiltered diagnostics."""
    process = await create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE if interactive else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=ALLOWANCE_INPUT_LIMIT,
        start_new_session=os.name == "posix",
    )
    try:
        yield process
    finally:
        await _close_child(process)


async def _close_child(process: asyncio.subprocess.Process) -> None:
    """Close input and reap this invocation, including on a timeout."""
    if process.stdin is not None:
        process.stdin.close()
    if process.returncode is None:
        with suppress(ProcessLookupError, PermissionError):
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
    stream = cast(asyncio.StreamReader, process.stdout)  # _child always requests stdout=PIPE.
    async with asyncio.timeout(2):
        while await stream.read(65_536):
            pass
        await process.wait()


async def _read_text(argv: tuple[str, ...]) -> bytes:
    """Read one command's output without buffering beyond the allowance limit."""
    async with _child(argv) as process:
        stream = cast(asyncio.StreamReader, process.stdout)
        output = bytearray()
        while chunk := await stream.read(65_536):
            if len(output) + len(chunk) > ALLOWANCE_INPUT_LIMIT:
                raise AllowanceReadError("invalid_response")
            output.extend(chunk)
        if await process.wait() != 0:
            raise AllowanceReadError("unavailable")
        return bytes(output)


async def _send(writer: asyncio.StreamWriter, message: dict[str, object]) -> None:
    """Send one JSONL request through the existing app-server protocol."""
    writer.write((json.dumps(message, separators=(",", ":")) + "\n").encode())
    await writer.drain()


async def _response(stream: asyncio.StreamReader, request_id: int) -> dict[str, object]:
    """Read one correlated response while ignoring bounded notifications."""
    remaining = ALLOWANCE_INPUT_LIMIT
    while line := await stream.readline():
        remaining -= len(line)
        if remaining < 0:
            break
        decoded = decode_allowance_json(line)
        if not isinstance(decoded, dict):
            break
        response = object_data(decoded)
        ident = response.get("id")
        if type(ident) is not int or ident != request_id:
            continue
        if "error" in response:
            raise AllowanceReadError("unavailable")
        if isinstance(response.get("result"), dict):
            return object_data(response["result"])
        break
    raise AllowanceReadError("invalid_response")


async def _codex_read() -> bytes:
    """Read only the rate limits through a private stdio app-server."""
    return json.dumps(await _codex_request("account/rateLimits/read")).encode()


async def read_codex_account() -> dict[str, object]:
    """Read the signed-in account description through a private stdio app-server.

    The result can contain the account's e-mail address. Callers keep it in
    memory and reduce it to a keyed fingerprint.
    """
    return await _codex_request("account/read")


async def _codex_request(method: str) -> dict[str, object]:
    """Send one parameterless read request after the app-server handshake."""
    async with _child(("codex", "app-server", "--listen", "stdio://"), interactive=True) as process:
        stream = cast(asyncio.StreamReader, process.stdout)
        writer = cast(asyncio.StreamWriter, process.stdin)  # interactive=True requests stdin=PIPE.
        await _send(
            writer,
            {
                "id": 0,
                "method": "initialize",
                "params": {"clientInfo": {"name": "synapse", "version": __version__}},
            },
        )
        await _response(stream, 0)
        await _send(writer, {"method": "initialized"})
        await _send(writer, {"id": 1, "method": method})
        return await _response(stream, 1)


async def _version(reader: Reader, timeout: float) -> str | None:
    """Get the release version without preserving a native banner."""
    try:
        async with asyncio.timeout(timeout):
            data = await _read_text((reader, "--version"))
    except (AllowanceReadError, OSError, TimeoutError):
        return None
    return cli_version(data.decode(errors="replace"))


async def read_live_allowance(
    reader: Reader, *, timeout: float
) -> tuple[str | None, tuple[AllowanceWindow, ...], str]:
    """Return native CLI version, validated windows and a stable missing-data reason."""
    if reader not in {"codex", *_LIVE_ARGUMENTS}:
        return None, (), "capture_required"
    version = await _version(reader, timeout)
    try:
        async with asyncio.timeout(timeout):
            data = (
                await _codex_read()
                if reader == "codex"
                else await _read_text((reader, *_LIVE_ARGUMENTS[reader]))
            )
    except TimeoutError:
        return version, (), "timeout"
    except AllowanceReadError as error:
        return version, (), str(error)
    except OSError:
        return version, (), "unavailable"
    except ValueError:
        return version, (), "invalid_response"
    return version, allowance_windows(reader, data), "no_quota_data"
