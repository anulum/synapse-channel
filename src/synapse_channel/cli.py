# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — unified `synapse` command-line entry point
"""Command-line entry point for the Synapse channel.

The ``synapse`` command exposes these subcommands:

* ``hub`` — run the coordination hub;
* ``demo`` — run a self-contained first-run coordination demo;
* ``quickstart-coding`` — create and run the coding-fleet first-run demo;
* ``fleet-init`` — run local onboarding checks, scaffold, probes and a demo;
* ``new`` — create runnable demo workspaces;
* ``worker`` — run a model worker that answers on the channel;
* ``team`` — launch a hub plus one or two local workers in one shot;
* ``send`` — connect, send one message, optionally wait for replies, and exit;
* ``wait`` — block until a message addressed to you arrives, then exit (a wake trigger);
* ``arm`` — keep a directed waiter armed, re-arming after every wake or reconnect;
* ``waker`` — supervise active terminal-agent wake delivery independently of agent turns;
* ``listen`` — connect and stream channel messages until interrupted;
* ``relay`` — decode and print a lite relay log a hub mirrored to a file;
* ``ingest`` — stream durable events from a hub event store since a sequence cursor (read-side);
* ``compact`` — bound the durable log: keep latest-N checkpoints per task, age out old findings;
* ``event-query`` — query event-log state at a sequence or timestamp;
* ``postmortem`` — build a replayable task postmortem from the event log;
* ``debug`` — fork a task's reconstructed state at a sequence point (read-only what-if);
* ``reproduce`` — fingerprint a task's authoritative history into a deterministic digest;
* ``causality`` — trace coordination causes, effects, or counterfactuals over the event log;
* ``merkle`` — commit the event log to a Merkle root and prove event inclusion;
* ``compliance`` — export retained-log evidence and observe calendar retention;
* ``reliability`` — build evidence-only reliability memory from the event log;
* ``accounting`` — record and report opt-in model cost/token usage from the event log;
* ``entitlements`` — inspect and correct the owner-local account and quota ledger;
* ``review-feedback`` — bind and route independently decided review to its author;
* ``fleet-scorecard`` — compose durable fleet evidence into JSON or an OTLP push;
* ``approval`` — request, decide, and replay human-in-the-loop approval gates;
* ``ttl-advice`` — build read-only adaptive lease TTL advice from the event log;
* ``dashboard`` — serve a local read-only web dashboard for hub snapshots;
* ``directory`` — print a read-only capability/resource discovery directory;
* ``route-task`` — recommend agents for a board task from local capability signals;
* ``resource-bids`` — rank live resource offers for a board task without reserving them;
* ``memory-recall`` — recall matching durable memory records from a local event store;
* ``board`` — print the hub's shared task/progress blackboard;
* ``supervisor`` — run an LLM-free supervisor that re-offers stalled tasks;
* ``manifest`` — print the capability manifest of advertised agents;
* ``who`` — list the agents currently online, optionally for one project;
* ``state`` — print active claims and their checkpoints (a resume view);
* ``git-claim`` — claim a task scoped to the current git branch (branch resolved client-side);
* ``git-claim-check`` — require owned claims for every staged Git path;
* ``git-hook`` — install git hooks that auto-release branch-scoped claims on commit/merge;
* ``git-release`` — release branch-scoped claims whose paths were committed/merged (hook-invoked);
* ``conflicts`` — predict merge conflicts between branch-scoped claims on different branches;
* ``contracts`` — find API contract conflicts between branches that share no file;
* ``health`` — probe the hub and report reachability as the exit code;
* ``verify-release`` — run declared checks and write an observed release receipt;
* ``verify-result`` — verify a requested result (file, git, deployment, migration);
* ``work-state`` — hand over verifiable work state for a task, never authority;
* ``policy-check`` — evaluate a release receipt against a policy file (advisory);
* ``policy`` — sign and verify policy files for ``policy-check``;
* ``export`` — export a hub store to portable files and plain SQLite (read-only);
* ``identity`` — inventory and audit declared agent identities;
* ``acl`` — shadow-mode (non-blocking) ACL evaluation of candidate accesses;
* ``lock`` — hold a lease while running a command, to serialise it across agents;
* ``release`` — manually drop a claim you own (e.g. an ``--auto-release-on manual`` claim);
* ``task`` — declare and update the shared task plan from the command line;
* ``mcp`` — run a Model Context Protocol server over stdio, bridged to the hub;
* ``mcp-tools`` / ``mcp-call`` — list and call allowlisted external MCP tools (outbound);
* ``mcp-pin`` — print outbound MCP tool descriptors and their pins for a server's config;
* ``a2a-card`` — emit an Agent2Agent Agent Card projected from the live manifest;
* ``a2a-conformance`` — print the local Agent2Agent conformance matrix;
* ``init`` — print or install local user services for hub, presence, and wake arming;
* ``worker-session`` — launch a provider command with identity env and a wake sidecar.
* ``channel`` — manage private-channel membership (create/join/leave/list);
* ``encrypt-key`` — generate and check at-rest encryption key files;
* ``token-set`` — add, retire and list a hub's connect tokens;
* ``agent-tmux`` — wake an existing terminal-agent tmux session from Synapse messages;
* ``codex-tmux`` — Codex-named alias of ``agent-tmux``;
* ``shell-hook`` / ``install-shell-hook`` — auto-arm fresh terminals and provider CLIs;
* ``completions`` — print a static tab-completion script for bash, zsh, or fish.

This module is the thin entry point: it builds the top-level parser
(:func:`build_parser`), resolves the shared-secret token, and dispatches
(:func:`main`). Every subcommand group — process (hub/worker/team/supervisor),
messaging (send/wait/arm/listen), read-only query (who/state/board/manifest/health),
service setup / worker-session, task-plan write (task declare/update/progress),
git, locking, mcp, and file/event — lives in its own ``cli_*`` module and
registers its subparsers through
:func:`build_parser`.

Registration is lazy: the ``cli_*`` modules are imported only when their
commands are needed. :func:`main` reads the requested command off ``argv``
first and registers just the unit that owns it, so ``synapse who`` does not
pay the import cost of the whole surface. A standalone ``--version`` needs
only the top-level parser. Help and unknown commands use the full table.
"""

from __future__ import annotations

import argparse
import importlib
import os
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from synapse_channel.build_identity import identity_text
from synapse_channel.cli_argparse_introspection import (
    nested_parsers,
    parser_option_strings,
    restore_subparsers,
    snapshot_subparsers,
)
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.console_streams import replace_closed_standard_streams
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.secret_files import TOKEN_ENV as TOKEN_ENV
from synapse_channel.core.secret_files import SecretFileError, read_secret_file


class _VersionAction(argparse.Action):
    """Print the version and an opt-in upgrade notice, then exit.

    Behaves like argparse's built-in ``version`` action (prints and raises
    ``SystemExit``) but appends a one-line PyPI upgrade notice on stderr when
    ``SYNAPSE_UPDATE_CHECK=1`` is set and a newer release exists. The notice is
    best-effort and silenced by ``SYNAPSE_NO_UPDATE_CHECK``.
    """

    def __init__(self, option_strings: list[str], dest: str, **kwargs: Any) -> None:
        kwargs.setdefault("nargs", 0)
        kwargs.setdefault("help", "show the version and exit; optional update check is opt-in")
        super().__init__(option_strings, dest, **kwargs)

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        """Print the build identity and any opt-in upgrade notice, then exit."""
        print(identity_text())
        from synapse_channel.update_check import update_notice

        notice = update_notice()
        if notice:
            print(notice, file=sys.stderr)
        parser.exit()


# -- parser -------------------------------------------------------------------

if TYPE_CHECKING:
    from importlib.metadata import EntryPoint

_Registrar = Callable[["_SubParsers"], object]

#: A plugin entry point already refused or failed: ``(entry-point name, distribution)``.
_PluginKey = tuple[str, str | None]

#: Registration units in ``--help`` display order. Each unit pairs the
#: ``"module:function"`` registrar of one command family with the exact
#: top-level commands it adds. The pairing, coverage, and per-unit parser
#: equivalence are all pinned by contract tests, so a unit that drifts from
#: its declaration cannot ship.
_REGISTRATION_UNITS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("synapse_channel.cli_compliance:add_parsers", ("compliance",)),
    ("synapse_channel.cli_processes:add_parsers", ("hub", "worker", "team", "supervisor")),
    ("synapse_channel.cli_demo:add_parsers", ("demo",)),
    ("synapse_channel.cli_commands_overview:add_parsers", ("commands",)),
    ("synapse_channel.cli_setup:add_parsers", ("setup",)),
    ("synapse_channel.cli_completions:add_parsers", ("completions",)),
    ("synapse_channel.cli_quickstart_coding:add_parsers", ("quickstart-coding",)),
    ("synapse_channel.cli_fleet_init:add_parsers", ("fleet-init",)),
    ("synapse_channel.cli_new:add_parsers", ("new",)),
    ("synapse_channel.cli_messaging:add_parsers", ("send", "wait", "listen")),
    ("synapse_channel.cli_multihub:add_parsers", ("multihub",)),
    ("synapse_channel.cli:_register_participant_group", ("participant",)),
    ("synapse_channel.cli_claim_parse:add_parsers", ("claim-parse",)),
    ("synapse_channel.cli_progress:add_parsers", ("progress",)),
    ("synapse_channel.cli_arm:add_parser", ("arm",)),
    ("synapse_channel.cli_waker:add_parsers", ("waker",)),
    (
        "synapse_channel.cli_queries:add_parsers",
        ("who", "state", "dead-letters", "approvals", "board", "manifest", "health"),
    ),
    ("synapse_channel.cli_status:add_parsers", ("status",)),
    ("synapse_channel.cli_dashboard:add_parsers", ("dashboard",)),
    ("synapse_channel.cli_pid_monitor:add_parsers", ("pid-monitor",)),
    ("synapse_channel.cli_directory:add_parsers", ("directory",)),
    ("synapse_channel.cli_semantic_routing:add_parsers", ("route-task",)),
    ("synapse_channel.cli_dispatch:add_parsers", ("dispatch",)),
    ("synapse_channel.cli_resource_bidding:add_parsers", ("resource-bids",)),
    ("synapse_channel.cli_sandbox:add_parsers", ("sandbox",)),
    ("synapse_channel.cli_capability_cards:add_parsers", ("capability-card",)),
    ("synapse_channel.cli_deliberate:add_parsers", ("deliberate",)),
    ("synapse_channel.cli_memory_projection:add_parsers", ("memory-recall",)),
    ("synapse_channel.cli_services:add_parsers", ("init", "worker-session")),
    ("synapse_channel.cli_service:add_parsers", ("service",)),
    ("synapse_channel.cli_label:add_parsers", ("label",)),
    ("synapse_channel.cli_seat_hold:add_parsers", ("seat-hold",)),
    ("synapse_channel.cli_ledger:add_parsers", ("ledger",)),
    ("synapse_channel.cli_agent_tmux:add_parsers", ("agent-tmux",)),
    ("synapse_channel.cli_channels:add_parsers", ("channel",)),
    ("synapse_channel.cli_encrypt_key:add_parsers", ("encrypt-key",)),
    ("synapse_channel.cli_row_mac:add_parsers", ("row-mac",)),
    ("synapse_channel.cli_token_set:add_parsers", ("token-set",)),
    ("synapse_channel.cli_sqlcipher:add_parsers", ("sqlcipher",)),
    ("synapse_channel.cli_codex_tmux:add_parsers", ("codex-tmux",)),
    ("synapse_channel.cli_shell:add_parsers", ("shell-hook", "install-shell-hook")),
    ("synapse_channel.cli_mcp:add_parsers", ("mcp",)),
    ("synapse_channel.cli_mcp_call:add_parsers", ("mcp-tools", "mcp-call", "mcp-pin")),
    ("synapse_channel.cli_mcp_registry:add_parsers", ("mcp-registry",)),
    ("synapse_channel.cli_mcp_gate:add_parsers", ("mcp-gate",)),
    (
        "synapse_channel.cli_a2a:add_parsers",
        ("a2a-card", "a2a-serve", "a2a-interop-trace", "a2a-client"),
    ),
    ("synapse_channel.cli_a2a_conformance:add_parsers", ("a2a-conformance",)),
    ("synapse_channel.cli_adapters:add_parsers", ("adapters",)),
    ("synapse_channel.cli_integration_catalog:add_parsers", ("integrations",)),
    (
        "synapse_channel.cli_git:add_parsers",
        ("git-claim", "git-hook", "git-init", "git-release", "conflicts"),
    ),
    ("synapse_channel.cli_contracts:add_parsers", ("contracts",)),
    ("synapse_channel.cli_git_claim_check:add_parser", ("git-claim-check",)),
    ("synapse_channel.cli_verify_release:add_parsers", ("verify-release",)),
    ("synapse_channel.cli_verify_result:add_parsers", ("verify-result",)),
    ("synapse_channel.cli_operation:add_parsers", ("operation",)),
    ("synapse_channel.cli_generation:add_parsers", ("generation",)),
    ("synapse_channel.cli_effect_suite:add_parsers", ("effect-suite",)),
    ("synapse_channel.cli_work_state:add_parsers", ("work-state",)),
    ("synapse_channel.cli_policy_check:add_parsers", ("policy-check",)),
    ("synapse_channel.cli_qualify:add_parsers", ("qualify",)),
    ("synapse_channel.cli_policy_signing:add_parsers", ("policy",)),
    ("synapse_channel.cli_export:add_parsers", ("export",)),
    ("synapse_channel.cli_mailbox:add_parsers", ("mailbox",)),
    ("synapse_channel.cli_identity:add_parsers", ("identity",)),
    ("synapse_channel.cli_acl_shadow:add_parsers", ("acl",)),
    ("synapse_channel.cli_role:add_parsers", ("role",)),
    ("synapse_channel.cli_locking:add_parsers", ("lock", "release")),
    ("synapse_channel.cli_streams:add_parsers", ("relay", "ingest", "compact")),
    ("synapse_channel.cli_event_query:add_parsers", ("event-query",)),
    ("synapse_channel.cli_federation:add_parsers", ("federation",)),
    ("synapse_channel.cli_postmortem:add_parsers", ("postmortem",)),
    ("synapse_channel.cli_replay:add_parsers", ("debug", "reproduce")),
    ("synapse_channel.cli_causality:add_parsers", ("causality",)),
    ("synapse_channel.cli_merkle:add_parsers", ("merkle",)),
    ("synapse_channel.cli_bundle:add_parsers", ("bundle",)),
    ("synapse_channel.cli_backup:add_parsers", ("backup",)),
    ("synapse_channel.cli_aef:add_parsers", ("aef",)),
    ("synapse_channel.cli_reliability:add_parsers", ("reliability",)),
    ("synapse_channel.cli_trust_graph:add_parsers", ("trust-graph",)),
    ("synapse_channel.cli_reputation:add_parsers", ("reputation",)),
    ("synapse_channel.cli_cross_repo:add_parsers", ("cross-repo",)),
    ("synapse_channel.cli_benchmark:add_parsers", ("benchmark",)),
    ("synapse_channel.cli_accounting:add_parsers", ("accounting",)),
    ("synapse_channel.cli_models:add_parsers", ("models",)),
    ("synapse_channel.cli_guardrail:add_parsers", ("guardrail",)),
    ("synapse_channel.cli_entitlements:add_parsers", ("entitlements",)),
    ("synapse_channel.cli_spend:add_parsers", ("spend",)),
    ("synapse_channel.cli_app_tasks:add_parsers", ("app-task",)),
    ("synapse_channel.cli_attention:add_parsers", ("attention",)),
    ("synapse_channel.cli_review_feedback:add_parsers", ("review-feedback",)),
    ("synapse_channel.cli_fleet_scorecard:add_parsers", ("fleet-scorecard",)),
    ("synapse_channel.cli_approvals:add_parsers", ("approval",)),
    ("synapse_channel.cli_verdicts:add_parsers", ("verdict",)),
    ("synapse_channel.cli_adaptive_ttl:add_parsers", ("ttl-advice",)),
    ("synapse_channel.cli_auto_action:add_parsers", ("auto-action",)),
    ("synapse_channel.cli_tasks:add_parsers", ("task",)),
    ("synapse_channel.cli_native_record:add_parsers", ("native-record",)),
    ("synapse_channel.cli_native_hook:add_parsers", ("native-hook", "native-seat")),
    ("synapse_channel.cli_ops:add_parsers", ("ops",)),
    ("synapse_channel.cli_workflow:add_parsers", ("workflow",)),
    ("synapse_channel.cli_doctor:add_parsers", ("doctor",)),
    ("synapse_channel.cli_feed:add_parsers", ("feed",)),
)


def _register_participant_group(
    subparsers: _SubParsers,
) -> None:
    """Register ``participant`` with its deliberation and costs extensions.

    The two extension modules attach subcommands to the group returned by the
    base registrar, so the three registrations must run together and in order.
    """
    from synapse_channel.cli_participants import add_parsers as add_participant_parsers
    from synapse_channel.cli_participants_costs import (
        add_parsers as add_participant_costs_parsers,
    )
    from synapse_channel.cli_participants_deliberate import (
        add_parsers as add_participant_deliberation_parsers,
    )

    participant_group = add_participant_parsers(subparsers)
    add_participant_deliberation_parsers(participant_group)
    add_participant_costs_parsers(participant_group)


def _registrar(spec: str) -> _Registrar:
    """Resolve a ``"module:function"`` registration spec, importing on demand."""
    module_name, _, function_name = spec.partition(":")
    registrar: _Registrar = getattr(importlib.import_module(module_name), function_name)
    return registrar


def _unit_owning(command: str) -> str | None:
    """Return the registrar spec whose unit provides ``command``, if any."""
    for spec, commands in _REGISTRATION_UNITS:
        if command in commands:
            return spec
    return None


#: Explicitly allowlisted external ``synapse.cli`` plugins: ``{command -> distribution}``.
#: Checked against ``ep.dist.name`` before ``ep.load()`` so unapproved packages
#: installed in the environment can never inject commands into a CLI handling hub tokens.
_ALLOWED_CLI_PLUGINS: dict[str, str] = {
    "work": "ordinantia",
}


def allowlisted_plugin_commands() -> frozenset[str]:
    """Return the top-level commands an approved external plugin may provide.

    Each command is live only while its approved distribution is installed; the
    command-line reference documents it either way.

    Returns
    -------
    frozenset[str]
        The allowlisted plugin command names, such as ``work``.
    """
    return frozenset(_ALLOWED_CLI_PLUGINS)


def _builtin_commands() -> frozenset[str]:
    """Return the complete set of built-in top-level command names."""
    return frozenset(command for _spec, commands in _REGISTRATION_UNITS for command in commands)


def _normalise_distribution_name(name: str) -> str:
    """Normalise a Python distribution name for PEP 503 comparison."""
    return name.lower().replace("_", "-")


def _plugin_approved(name: str, dist_name: str | None) -> bool:
    """Return whether ``name`` is allowlisted for exactly the distribution ``dist_name``."""
    expected = _ALLOWED_CLI_PLUGINS.get(name)
    return (
        expected is not None
        and dist_name is not None
        and _normalise_distribution_name(dist_name) == _normalise_distribution_name(expected)
    )


def _exit_reason(code: object) -> str:
    """Describe a plugin's ``sys.exit(code)`` the way the interpreter would treat it.

    ``None`` is a successful exit, an integer is the exit status, and any other
    value is a message the interpreter would print before exiting with 1.
    """
    if code is None:
        return "exited with status 0"
    if isinstance(code, int):
        return f"exited with status {code}"
    return f"exited: {code}"


def _load_plugin(
    ep: EntryPoint,
    dist_name: str | None,
    subparsers: _SubParsers,
) -> bool:
    """Import one approved plugin and let it register; return whether it did.

    The plugin registers on ``subparsers`` itself, so its commands get the same
    program name and parser class as the built-in ones. If the import or the
    registrar raises, or calls ``sys.exit``, every subcommand it added is
    withdrawn again and a diagnostic goes to stderr, so no command is left
    without a handler. ``KeyboardInterrupt`` is not caught.
    """
    snapshot = snapshot_subparsers(subparsers)
    try:
        registrar: _Registrar = ep.load()
        registrar(subparsers)
    except (Exception, SystemExit) as exc:  # a broken optional plugin must not break the core CLI
        restore_subparsers(subparsers, snapshot)
        reason = _exit_reason(exc.code) if isinstance(exc, SystemExit) else str(exc)
        print(
            f"synapse: plugin {ep.name!r} from distribution {dist_name!r} failed to load: {reason}",
            file=sys.stderr,
        )
        return False
    return True


def _register_cli_plugins(
    subparsers: _SubParsers,
    *,
    command: str | None = None,
    diagnosed: set[_PluginKey] | None = None,
) -> bool:
    """Load allowlisted ``synapse.cli`` entry-point registrars.

    Built-in commands are never overridden, and unapproved distributions are
    ignored before ``ep.load()`` with a diagnostic on stderr. A plugin that
    fails to import or register is skipped with a diagnostic too, so a broken
    optional install never breaks ``--help`` or the built-in commands.

    Parameters
    ----------
    subparsers : _SubParsers
        The top-level subcommand group the plugins register on.
    command : str | None, default=None
        Load only the plugin for this command; ``None`` loads every
        allowlisted plugin.
    diagnosed : set[_PluginKey] | None, default=None
        Plugins already refused or failed while building the same parser, as
        ``(entry-point name, distribution)``. They are skipped without a second
        diagnostic, and each new refusal or failure is added, so one parse
        reports every plugin at most once.

    Returns
    -------
    bool
        ``True`` when at least one allowlisted plugin was registered.
    """
    builtins = _builtin_commands()
    if command is not None and (command in builtins or command not in _ALLOWED_CLI_PLUGINS):
        return False

    from importlib.metadata import entry_points

    reported: set[_PluginKey] = set() if diagnosed is None else diagnosed
    registered = False
    for ep in entry_points(group="synapse.cli"):
        dist_name = ep.dist.name if ep.dist is not None else None
        key = (ep.name, dist_name)
        if command is not None and ep.name != command:
            continue
        if ep.name in builtins or ep.name in subparsers.choices or key in reported:
            continue
        if not _plugin_approved(ep.name, dist_name):
            print(
                f"synapse: ignoring unapproved synapse.cli plugin {ep.name!r} "
                f"from distribution {dist_name or 'unknown'!r}",
                file=sys.stderr,
            )
            reported.add(key)
        elif _load_plugin(ep, dist_name, subparsers):
            registered = True
        else:
            reported.add(key)
    return registered


def _requested_command(argv: list[str]) -> str | None:
    """Return the first positional token of ``argv`` — the subcommand candidate.

    The top-level parser takes only zero-argument options (``--help``,
    ``--version``), so the first token that is neither an option nor the
    ``--`` separator names the command. A token this misjudges simply falls
    back to the full parser, which owns the error message.
    """
    for argument in argv:
        if not argument.startswith("-"):
            return argument
    return None


def _root_parser() -> argparse.ArgumentParser:
    """Register the global options shared by version probes and full CLI dispatch."""
    parser = argparse.ArgumentParser(prog="synapse", description="Synapse multi-agent channel.")
    parser.add_argument("--version", action=_VersionAction)
    return parser


def build_parser(*, command: str | None = None) -> argparse.ArgumentParser:
    """Build the top-level argument parser.

    Parameters
    ----------
    command : str | None, default=None
        When given and recognised, register only the unit (or allowlisted
        ``synapse.cli`` plugin) that owns this command, so start-up imports
        stay proportional to what will actually run. ``None`` or an
        unrecognised name registers every unit and allowlisted plugin — the
        full parser then renders ``--help`` and the canonical unknown-command
        error.

    Returns
    -------
    argparse.ArgumentParser
        The parser with every subcommand registered.
    """
    parser = _root_parser()
    sub = parser.add_subparsers(dest="command")

    # A plugin refused or broken on the targeted path is not reported again when
    # the full parser is built as the fallback.
    diagnosed: set[_PluginKey] = set()
    owner = _unit_owning(command) if command is not None else None
    if owner is not None:
        _registrar(owner)(sub)
    elif command is not None and _register_cli_plugins(sub, command=command, diagnosed=diagnosed):
        pass
    else:
        for spec, _commands in _REGISTRATION_UNITS:
            _registrar(spec)(sub)
        _register_cli_plugins(sub, diagnosed=diagnosed)

    # Give every command that takes --token a --token-file companion, so the secret
    # can come from a file instead of argv (which is visible to anyone running `ps`).
    # That holds for a nested command such as `operation declare` as well. A subparser
    # that already declares its own --token-file keeps it, so the loop stays
    # idempotent and never conflicts with a command-specific declaration.
    for subparser in nested_parsers(parser):
        option_strings = parser_option_strings(subparser)
        if "--token" in option_strings and "--token-file" not in option_strings:
            subparser.add_argument(
                "--token-file",
                default=None,
                help="Read the shared-secret token from this file instead of --token.",
            )

    return parser


def _token_set_conflict(args: argparse.Namespace) -> str | None:
    """Refuse a token set beside any single shared-secret source.

    A token set carries identifiers and validity windows. A second, unexpiring
    secret beside it would admit connections outside that lifecycle. Closing
    sessions at token expiry, requiring token expiry and bounding token lifetime
    need a token set, so each of those flags alone is refused.
    """
    if not getattr(args, "token_set", None):
        for flag in ("token_expiry_closes_sessions", "require_token_expiry", "max_token_days"):
            if getattr(args, flag, None):
                name = "--" + flag.replace("_", "-")
                return f"synapse {args.command}: {name} requires --token-set"
        return None
    if (
        args.token is None
        and getattr(args, "token_file", None) is None
        and not os.environ.get(TOKEN_ENV)
    ):
        return None
    return (
        f"synapse {args.command}: --token-set cannot be combined with --token, "
        f"--token-file or {TOKEN_ENV}"
    )


def _is_http_mcp(args: argparse.Namespace) -> bool:
    """Return whether ``args`` select ``synapse mcp --transport streamable-http``."""
    return args.command == "mcp" and getattr(args, "transport", "stdio") == "streamable-http"


def _resolve_token(args: argparse.Namespace) -> str | None:
    """Resolve the hub token from ``--token``, then ``--token-file``, then the env var.

    Precedence is ``--token`` (an explicit override) → ``--token-file`` → the
    ``SYNAPSE_TOKEN`` environment variable. Prefer ``--token-file`` or the
    environment variable for a real secret: a ``--token`` value is visible in the
    process list. (This describes which source is *used*, not which is more secure
    — a value passed as ``--token`` is exposed regardless of what wins.)

    When ``--token-file`` is set, the path is loaded through the shared
    owner-only secret floor (:func:`~synapse_channel.core.secret_files.read_secret_file`):
    symlink targets, group/world-readable modes, and empty files are refused.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed arguments; uses ``token`` and the optional ``token_file``.

    Returns
    -------
    str | None
        The resolved token, or ``None`` when no source supplies one.

    Raises
    ------
    SecretFileError
        When ``--token-file`` names a missing, empty, non-regular, foreign-owned,
        or group/world-accessible file (or secure validation is unavailable).
    """
    if args.token:
        return str(args.token)
    token_file = getattr(args, "token_file", None)
    if token_file:
        return read_secret_file(token_file, flag="--token-file")
    return os.environ.get(TOKEN_ENV) or None


def _force_utf8_console() -> None:
    """Make CLI output UTF-8 so it never crashes on a non-UTF-8 console.

    A Windows console defaults to a legacy code page (``cp1250`` and friends)
    that cannot encode the arrows, bullets, and sparkline glyphs the CLI
    prints — an unguarded ``print`` of those raises ``UnicodeEncodeError`` and
    aborts the whole command (found running ``synapse doctor`` on Windows).
    Reconfiguring the text streams to UTF-8 fixes the entire class at the entry
    point and is a harmless no-op where they are already UTF-8 (Linux, macOS, a
    modern Windows terminal). ``backslashreplace`` is a last-resort belt so a
    stream that still cannot encode a glyph degrades visibly instead of
    crashing; a stream that cannot be reconfigured at all is left untouched.

    A stream the command was started with closed is first replaced by one that
    discards (:mod:`synapse_channel.console_streams`), so parsing and usage
    errors still work: from Python 3.14, argparse cannot even build a parser
    while standard output is closed.
    """
    replace_closed_standard_streams()
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="backslashreplace")
        except (ValueError, OSError):
            pass


def _parser_for_arguments(arguments: list[str]) -> argparse.ArgumentParser:
    """Use only global options for a standalone version probe during onboarding."""
    if arguments == ["--version"]:
        return _root_parser()
    return build_parser(command=_requested_command(arguments))


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and dispatch to the selected subcommand.

    Parameters
    ----------
    argv : list[str] | None, default=None
        Argument vector; defaults to ``sys.argv[1:]`` when ``None``.

    Returns
    -------
    int
        The selected command's exit code, ``1`` when no command was given, or
        ``2`` when ``--token-file`` names a file that cannot be read.

    Raises
    ------
    SynapseError
        Any error other than a service-command timeout, unchanged.
    """
    if argv is None:
        _force_utf8_console()
    arguments = list(sys.argv[1:] if argv is None else argv)
    parser = _parser_for_arguments(arguments)
    args = parser.parse_args(arguments)
    if not hasattr(args, "func"):
        parser.print_help()
        return 1
    if hasattr(args, "token"):
        if conflict := _token_set_conflict(args):
            print(conflict, file=sys.stderr)
            return 2
        try:
            if args.command == "mcp" and args.token is not None and args.token_file is not None:
                print("synapse mcp: use either --token or --token-file", file=sys.stderr)
                return 2
            if _is_http_mcp(args):
                # The private HTTPS profile reads its own --token-file; a raw
                # --token stays in args.token, where the profile refuses it.
                if args.token is None and os.environ.get(TOKEN_ENV):
                    print(
                        f"synapse mcp: the private HTTPS profile reads its hub token only "
                        f"from --token-file; unset {TOKEN_ENV}",
                        file=sys.stderr,
                    )
                    return 2
            else:
                args.token = _resolve_token(args)
                if args.command == "mcp":
                    args.token_file = None
        except (OSError, SecretFileError) as exc:
            print(f"cannot read token file: {exc}", file=sys.stderr)
            return 2
    handler: Callable[[argparse.Namespace], int] = args.func
    try:
        return handler(args)
    except SynapseError as exc:
        if exc.code != "service_command_timeout":
            raise
        print(f"synapse {args.command}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
