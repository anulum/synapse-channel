# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — read-only native allowance transport
"""Exercise vendor allowance reads through real subprocess pipes."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS, read_until
from synapse_channel.core.process_launch import spawn_async
from synapse_channel.participants import allowance_read
from synapse_channel.participants.allowance_read import read_live_allowance


def _native_cli(path: Path, monkeypatch: pytest.MonkeyPatch, *, name: str, code: str) -> None:
    """Run the protocol fixture as a real child of the allowance reader."""
    script = path / f"{name}.py"
    script.write_text(code, encoding="utf-8")

    async def launch(argv: Sequence[str], **kwargs: Any) -> asyncio.subprocess.Process:
        assert argv[0] == name
        return await spawn_async((sys.executable, str(script), *argv[1:]), **kwargs)

    monkeypatch.setattr(allowance_read, "spawn_async", launch)


def test_live_codex_uses_only_the_rate_limit_rpc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Confirm dispatch feeds stdio without sending a model request."""
    _native_cli(
        tmp_path,
        monkeypatch,
        name="codex",
        code="""import json
import sys

if sys.argv[1:] == ["--version"]:
    assert sys.stdin.buffer.read() == b""
    print("codex-cli 1.2.3")
    sys.exit()
assert sys.argv[1:] == ["app-server", "--listen", "stdio://"]
init = json.loads(sys.stdin.readline())
assert init["method"] == "initialize"
print(json.dumps({"id": init["id"], "result": {}}), flush=True)
assert json.loads(sys.stdin.readline()) == {"method": "initialized"}
req = json.loads(sys.stdin.readline())
assert req["method"] == "account/rateLimits/read"
print(json.dumps({"method": "account/rateLimits/updated", "params": {}}), flush=True)
print(json.dumps({"id": req["id"], "result": {"rateLimits": {"primary": {"usedPercent": 7}}}}),
      flush=True)
""",
    )
    version, windows, _ = asyncio.run(read_live_allowance("codex", timeout=HANG_GUARD_SECONDS))
    assert version == "1.2.3"
    assert windows[0].used_percent == 7


@pytest.mark.parametrize(
    ("code", "reason", "share"),
    [
        ("sys.exit(1)", "unavailable", 1),
        ("print('x' * 1_048_577)", "invalid_response", 1),
        ("time.sleep(600)", "timeout", 20),
    ],
)
def test_live_uses_bounded_cli_and_drops_native_diagnostics(
    code: str,
    reason: str,
    share: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exercise the live usage child through its size, exit and time limits.

    The call for the version has the same limit, which a busy host can miss, so the test
    reads again until it has the version.
    """
    _native_cli(
        tmp_path,
        monkeypatch,
        name="agy",
        code=f"""import sys
import time

if sys.argv[1:] == ["--version"]:
    print("1.2.3")
    sys.exit()
assert sys.argv[1:] == ["usage", "--json"]
assert sys.stdin.buffer.read() == b""
print("sensitive vendor diagnostic", file=sys.stderr, flush=True)
{code}
""",
    )
    limit = HANG_GUARD_SECONDS / share
    version, windows, failure = read_until(
        lambda: asyncio.run(read_live_allowance("agy", timeout=limit)),
        lambda answer: answer[0] is not None,
    )
    assert (version, windows, failure) == ("1.2.3", (), reason)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        ("", "invalid_response"),
        ('print("non-json banner\\nadditional output", flush=True)', "invalid_response"),
        ('print(json.dumps({"id": 0, "error": {"message": "opaque"}}))', "unavailable"),
        ('print(json.dumps({"id": 0, "result": ["invalid"]}))', "invalid_response"),
        ('print("x" * 1_048_577)', "invalid_response"),
        (
            'print(json.dumps({"method": "ignored", "params": "x" * 600_000}), flush=True)\n'
            'print(json.dumps({"method": "ignored", "params": "y" * 600_000}), flush=True)',
            "invalid_response",
        ),
    ],
)
def test_live_codex_invalid_native_response(
    response: str, reason: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail closed on broken framing, invalid replies and oversized notifications."""
    _native_cli(
        tmp_path,
        monkeypatch,
        name="codex",
        code=f"""import json
import sys

if sys.argv[1:] == ["--version"]:
    print("codex 1.2.3")
    sys.exit()
json.loads(sys.stdin.readline())
{response}
""",
    )
    assert asyncio.run(read_live_allowance("codex", timeout=HANG_GUARD_SECONDS)) == (
        "1.2.3",
        (),
        reason,
    )


def test_missing_native_executable_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Try both native commands against a genuinely empty executable path."""

    async def launch(argv: Sequence[str], **kwargs: Any) -> asyncio.subprocess.Process:
        return await spawn_async((str(tmp_path / argv[0]), *argv[1:]), **kwargs)

    monkeypatch.setattr(allowance_read, "spawn_async", launch)
    assert asyncio.run(read_live_allowance("grok", timeout=HANG_GUARD_SECONDS)) == (
        None,
        (),
        "unavailable",
    )
