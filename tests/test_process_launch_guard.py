# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — guard: child processes start only at the audited choke point
"""Keep every process launch in ``src/`` at :mod:`synapse_channel.core.process_launch`.

The scan names every way Python can start a process: importing ``subprocess``,
``asyncio.subprocess`` or ``pty``; ``asyncio.create_subprocess_exec`` or
``create_subprocess_shell`` by attribute or by import, and the event loop's
``subprocess_exec`` and ``subprocess_shell``; the ``os`` exec, spawn,
``system``, ``popen`` and ``posix_spawn`` families; and a dynamic import of a
launch module. Modules still migrating to the choke point are listed exactly, so a
batch that moves a module must shrink :data:`MIGRATING` in the same commit and no
new direct launch can appear meanwhile. The source ``# nosec`` lines are pinned
per file in the same way.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src"
CHOKE_POINT = "src/synapse_channel/core/process_launch.py"
_NOSEC = re.compile(r"#\s*nosec\b")
"""Bandit's own marker form: ``#`` and ``nosec`` with any spacing between them."""

_LAUNCH_MODULES = frozenset({"subprocess", "asyncio.subprocess", "pty"})
_ASYNC_LAUNCHERS = frozenset(
    {"create_subprocess_exec", "create_subprocess_shell", "subprocess_exec", "subprocess_shell"}
)
_OS_LAUNCHERS = frozenset(
    {
        "system",
        "popen",
        "startfile",
        "posix_spawn",
        "posix_spawnp",
        *(f"exec{suffix}" for suffix in ("v", "ve", "vp", "vpe", "l", "le", "lp", "lpe")),
        *(f"spawn{suffix}" for suffix in ("v", "ve", "vp", "vpe", "l", "le", "lp", "lpe")),
    }
)

#: The choke point itself.
CHOKE_POINT_PRIMITIVES = frozenset(
    {"asyncio.create_subprocess_exec", "import asyncio.subprocess", "import subprocess"}
)

#: Permanent: the fence runs under ``python -I -S`` before it becomes the agent, so it
#: cannot import the package; its ``os.execvp`` replaces itself with the agent's argv.
PERMANENT = {
    "src/synapse_channel/seat_fence.py": frozenset({"os.execvp"}),
}

#: Modules that still launch directly. Each migration batch removes its modules here.
MIGRATING = {
    "src/synapse_channel/agent_tmux.py": frozenset({"import subprocess"}),
    "src/synapse_channel/agent_tmux_types.py": frozenset({"import subprocess"}),
    "src/synapse_channel/agent_tmux_wait.py": frozenset({"import subprocess"}),
    "src/synapse_channel/build_identity.py": frozenset({"import subprocess"}),
    "src/synapse_channel/cli_attention.py": frozenset({"import subprocess"}),
    "src/synapse_channel/cli_claude_plugin.py": frozenset({"import subprocess"}),
    "src/synapse_channel/cli_cross_repo.py": frozenset({"import subprocess"}),
    "src/synapse_channel/cli_doctor.py": frozenset({"import subprocess"}),
    "src/synapse_channel/cli_doctor_mcp_hosts.py": frozenset({"import subprocess"}),
    "src/synapse_channel/cli_integration_catalog.py": frozenset({"import subprocess"}),
    "src/synapse_channel/cli_label.py": frozenset({"import subprocess"}),
    "src/synapse_channel/cli_ledger_restore.py": frozenset({"import subprocess"}),
    "src/synapse_channel/cli_lock_process.py": frozenset({"asyncio.create_subprocess_exec"}),
    "src/synapse_channel/client/diagnostics.py": frozenset({"import subprocess"}),
    "src/synapse_channel/client/launcher.py": frozenset({"import subprocess"}),
    "src/synapse_channel/codex_mcp_package.py": frozenset({"import subprocess"}),
    "src/synapse_channel/commit.py": frozenset({"asyncio.create_subprocess_exec"}),
    "src/synapse_channel/core/release_verification.py": frozenset({"import subprocess"}),
    "src/synapse_channel/core/review_feedback.py": frozenset({"import subprocess"}),
    "src/synapse_channel/demo_runtime.py": frozenset({"import subprocess"}),
    "src/synapse_channel/ergonomics.py": frozenset({"import subprocess"}),
    "src/synapse_channel/git/attested_history.py": frozenset({"import subprocess"}),
    "src/synapse_channel/git/contract_conflicts.py": frozenset({"import subprocess"}),
    "src/synapse_channel/git/git_runtime.py": frozenset({"import subprocess"}),
    "src/synapse_channel/git/semantic_diff.py": frozenset({"import subprocess"}),
    "src/synapse_channel/guardrail_regex.py": frozenset({"asyncio.create_subprocess_exec"}),
    "src/synapse_channel/host_sessions_accounting.py": frozenset({"import subprocess"}),
    "src/synapse_channel/host_sessions_tmux.py": frozenset({"import subprocess"}),
    "src/synapse_channel/hub_restart.py": frozenset({"import subprocess"}),
    "src/synapse_channel/mcp/wake_dispatch.py": frozenset({"asyncio.create_subprocess_exec"}),
    "src/synapse_channel/mutation_governance.py": frozenset({"import subprocess"}),
    "src/synapse_channel/operations/allowance_clock_transport.py": frozenset(
        {"asyncio.create_subprocess_exec"}
    ),
    "src/synapse_channel/operations/runner.py": frozenset({"import subprocess"}),
    "src/synapse_channel/pane_bridge_wait.py": frozenset({"import subprocess"}),
    "src/synapse_channel/participants/allowance_read.py": frozenset(
        {"asyncio.create_subprocess_exec"}
    ),
    "src/synapse_channel/participants/headless_kernel.py": frozenset({"import subprocess"}),
    "src/synapse_channel/participants/headless_opencode.py": frozenset({"import subprocess"}),
    "src/synapse_channel/participants/headless_pi.py": frozenset({"import subprocess"}),
    "src/synapse_channel/participants/pi_process.py": frozenset({"asyncio.create_subprocess_exec"}),
    "src/synapse_channel/participants/pty_participant.py": frozenset({"import subprocess"}),
    "src/synapse_channel/restore_run.py": frozenset({"asyncio.create_subprocess_exec"}),
    "src/synapse_channel/result_verification.py": frozenset({"import subprocess"}),
    "src/synapse_channel/seat_hold.py": frozenset(
        {"asyncio.create_subprocess_exec", "import subprocess"}
    ),
    "src/synapse_channel/seat_restore.py": frozenset({"import subprocess"}),
    "src/synapse_channel/service_dependencies.py": frozenset({"import subprocess"}),
    "src/synapse_channel/service_setup.py": frozenset({"import subprocess"}),
    "src/synapse_channel/session_ledger_collect.py": frozenset({"import subprocess"}),
    "src/synapse_channel/setup_executor.py": frozenset({"import subprocess"}),
    "src/synapse_channel/setup_inspector.py": frozenset({"import subprocess"}),
    "src/synapse_channel/setup_verifier.py": frozenset({"import subprocess"}),
    "src/synapse_channel/terminal_label_tmux.py": frozenset({"import subprocess"}),
    "src/synapse_channel/tmux_server.py": frozenset({"import subprocess"}),
    "src/synapse_channel/wake_adapters/codex_queue.py": frozenset({"import subprocess"}),
    "src/synapse_channel/wake_adapters/pane_bridge.py": frozenset({"import subprocess"}),
    "src/synapse_channel/waker_commands.py": frozenset({"import subprocess"}),
    "src/synapse_channel/work_state.py": frozenset({"import subprocess"}),
    "src/synapse_channel/worker_session.py": frozenset({"import subprocess"}),
}

#: Every source ``# nosec`` line, per file. A batch that removes markers lowers its counts.
NOSEC_LINES = {
    "src/synapse_channel/agent_tmux.py": 1,
    "src/synapse_channel/agent_tmux_types.py": 1,
    "src/synapse_channel/agent_tmux_wait.py": 1,
    "src/synapse_channel/build_identity.py": 2,
    "src/synapse_channel/cli.py": 1,
    "src/synapse_channel/cli_attention.py": 2,
    "src/synapse_channel/cli_claude_plugin.py": 3,
    "src/synapse_channel/cli_cross_repo.py": 2,
    "src/synapse_channel/cli_doctor.py": 2,
    "src/synapse_channel/cli_doctor_mcp_hosts.py": 2,
    "src/synapse_channel/cli_integration_catalog.py": 3,
    "src/synapse_channel/cli_label.py": 1,
    "src/synapse_channel/cli_ledger_restore.py": 2,
    "src/synapse_channel/cli_native_hook.py": 1,
    "src/synapse_channel/cli_shell.py": 2,
    "src/synapse_channel/client/diagnostics.py": 2,
    "src/synapse_channel/client/launcher.py": 1,
    "src/synapse_channel/codex_mcp_package.py": 2,
    "src/synapse_channel/core/at_rest_format.py": 1,
    "src/synapse_channel/core/policy_engine.py": 1,
    "src/synapse_channel/core/process_launch.py": 3,
    "src/synapse_channel/core/release_verification.py": 3,
    "src/synapse_channel/core/review_feedback.py": 2,
    "src/synapse_channel/demo_runtime.py": 2,
    "src/synapse_channel/ergonomics.py": 2,
    "src/synapse_channel/git/attested_history.py": 2,
    "src/synapse_channel/git/contract_conflicts.py": 2,
    "src/synapse_channel/git/git_runtime.py": 3,
    "src/synapse_channel/git/semantic_diff.py": 2,
    "src/synapse_channel/host_sessions_accounting.py": 2,
    "src/synapse_channel/host_sessions_tmux.py": 2,
    "src/synapse_channel/hub_restart.py": 1,
    "src/synapse_channel/mutation_governance.py": 2,
    "src/synapse_channel/operations/runner.py": 2,
    "src/synapse_channel/pane_bridge_wait.py": 2,
    "src/synapse_channel/participants/api_ollama.py": 1,
    "src/synapse_channel/participants/headless_kernel.py": 1,
    "src/synapse_channel/participants/headless_opencode.py": 1,
    "src/synapse_channel/participants/headless_pi.py": 2,
    "src/synapse_channel/participants/pty_participant.py": 1,
    "src/synapse_channel/restore_grace.py": 1,
    "src/synapse_channel/result_verification.py": 3,
    "src/synapse_channel/result_verification_effects.py": 1,
    "src/synapse_channel/seat_hold.py": 1,
    "src/synapse_channel/seat_restore.py": 2,
    "src/synapse_channel/service_dependencies.py": 1,
    "src/synapse_channel/service_setup.py": 1,
    "src/synapse_channel/session_ledger_collect.py": 1,
    "src/synapse_channel/setup_executor.py": 1,
    "src/synapse_channel/setup_inspector.py": 2,
    "src/synapse_channel/setup_verifier.py": 1,
    "src/synapse_channel/shell_integration.py": 1,
    "src/synapse_channel/terminal_label_tmux.py": 1,
    "src/synapse_channel/tmux_server.py": 1,
    "src/synapse_channel/update_check.py": 1,
    "src/synapse_channel/wake_adapters/codex_queue.py": 2,
    "src/synapse_channel/wake_adapters/pane_bridge.py": 1,
    "src/synapse_channel/waker_commands.py": 2,
    "src/synapse_channel/work_state.py": 2,
    "src/synapse_channel/worker_session.py": 6,
}


def launch_primitives(tree: ast.AST) -> frozenset[str]:
    """Return every process-launch primitive a module's syntax tree names."""
    found: set[str] = set()
    os_names = {"os"} | {
        alias.asname
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == "os" and alias.asname
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(
                f"import {alias.name}"
                for alias in node.names
                if alias.name in _LAUNCH_MODULES or alias.name.startswith("subprocess.")
            )
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.update(_from_import(node.module, node.names))
        elif isinstance(node, ast.Attribute):
            found.update(_attribute(node, os_names))
        elif isinstance(node, ast.Call):
            found.update(_dynamic_import(node))
    return frozenset(found)


def _from_import(module: str, names: list[ast.alias]) -> set[str]:
    """Return the launch primitives one ``from ... import`` brings in."""
    if module in _LAUNCH_MODULES or module.startswith("subprocess."):
        return {f"import {module}"}
    if module == "asyncio":
        launchers = _ASYNC_LAUNCHERS | {"subprocess"}
        return {f"asyncio.{alias.name}" for alias in names if alias.name in launchers}
    if module == "os":
        return {f"os.{alias.name}" for alias in names if alias.name in _OS_LAUNCHERS}
    return set()


def _attribute(node: ast.Attribute, os_names: set[str]) -> set[str]:
    """Return the launch primitive an attribute access names, if any.

    ``os_names`` holds ``os`` and every name the module bound to it with ``as``.
    """
    if node.attr in _ASYNC_LAUNCHERS:
        return {f"asyncio.{node.attr}"}
    value = node.value
    if node.attr in _OS_LAUNCHERS and isinstance(value, ast.Name) and value.id in os_names:
        return {f"os.{node.attr}"}
    return set()


def _dynamic_import(node: ast.Call) -> set[str]:
    """Return a launch module imported by ``import_module`` or ``__import__``."""
    function = node.func
    name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
    if name not in {"import_module", "__import__"} or not node.args:
        return set()
    target = node.args[0]
    if not (isinstance(target, ast.Constant) and isinstance(target.value, str)):
        return set()
    if target.value in _LAUNCH_MODULES or target.value.startswith("subprocess."):
        return {f"dynamic {target.value}"}
    return set()


def _source_trees() -> dict[str, ast.Module]:
    """Parse every module under ``src/``."""
    return {
        path.relative_to(ROOT).as_posix(): ast.parse(path.read_text(encoding="utf-8"))
        for path in sorted(SOURCE.rglob("*.py"))
    }


def test_processes_start_only_at_the_choke_point_or_in_listed_modules() -> None:
    """The observed launchers equal the choke point, the permanent fence and MIGRATING."""
    observed = {
        path: primitives
        for path, tree in _source_trees().items()
        if (primitives := launch_primitives(tree))
    }
    expected = {CHOKE_POINT: CHOKE_POINT_PRIMITIVES, **PERMANENT, **MIGRATING}
    assert observed == expected


def test_the_choke_point_stands_alone_and_never_uses_a_shell() -> None:
    """The choke point imports nothing from the package and passes no true ``shell``."""
    tree = _source_trees()[CHOKE_POINT]
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("synapse_channel")
        if isinstance(node, ast.Import):
            assert not any(alias.name.startswith("synapse_channel") for alias in node.names)
        if isinstance(node, ast.keyword) and node.arg == "shell":
            assert isinstance(node.value, ast.Constant) and node.value.value is False


def test_every_source_nosec_line_is_ledgered() -> None:
    """No unreviewed ``# nosec`` line can join the source, and removed ones are recorded."""
    counted = {
        path.relative_to(ROOT).as_posix(): count
        for path in sorted(SOURCE.rglob("*.py"))
        if (count := nosec_lines(path.read_text(encoding="utf-8")))
    }
    assert counted == NOSEC_LINES


def nosec_lines(text: str) -> int:
    """Return how many lines of ``text`` carry a Bandit ``nosec`` marker."""
    return sum(1 for line in text.splitlines() if _NOSEC.search(line))


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("x = 1  # nosec B105", 1),
        ("x = 1  #nosec", 1),
        ("x = 1  #   nosec: B105", 1),
        ("x = 1  # nosecure\ny = 2  # no sec", 0),
    ],
)
def test_the_nosec_count_follows_bandits_marker_form(text: str, count: int) -> None:
    """Every spacing Bandit honours is counted; other words are not."""
    assert nosec_lines(text) == count


@pytest.mark.parametrize(
    ("source", "primitive"),
    [
        ("import subprocess", "import subprocess"),
        ("import subprocess as sp", "import subprocess"),
        ("from subprocess import run", "import subprocess"),
        ("import asyncio.subprocess", "import asyncio.subprocess"),
        ("from asyncio import create_subprocess_exec", "asyncio.create_subprocess_exec"),
        ("from asyncio import subprocess", "asyncio.subprocess"),
        ("asyncio.create_subprocess_shell('x')", "asyncio.create_subprocess_shell"),
        ("loop.create_subprocess_exec('x')", "asyncio.create_subprocess_exec"),
        ("loop.subprocess_exec(factory, 'x')", "asyncio.subprocess_exec"),
        ("os.system('x')", "os.system"),
        ("os.popen('x')", "os.popen"),
        ("from os import execvp", "os.execvp"),
        ("os.posix_spawn('x', [], {})", "os.posix_spawn"),
        ("os.spawnlp(0, 'x')", "os.spawnlp"),
        ("import pty", "import pty"),
        ("importlib.import_module('subprocess')", "dynamic subprocess"),
        ("__import__('pty')", "dynamic pty"),
        ("importlib.import_module('subprocess.foo')", "dynamic subprocess.foo"),
        ("import os as _os\n_os.system('x')", "os.system"),
        ("from os import execvp as replace_self", "os.execvp"),
    ],
)
def test_the_scan_names_each_way_to_start_a_process(source: str, primitive: str) -> None:
    """Every launch form, including import aliases and dynamic imports, is found."""
    assert primitive in launch_primitives(ast.parse(source))


def test_the_scan_ignores_unrelated_names() -> None:
    """Other ``os`` functions, a string import and a non-launch module are not launches."""
    source = "import os\nos.getpid()\nimportlib.import_module('json')\nobj.system()"
    assert launch_primitives(ast.parse(source)) == frozenset()
