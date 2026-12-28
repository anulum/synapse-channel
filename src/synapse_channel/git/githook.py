# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — git hooks that auto-release branch-scoped claims
"""Git hook integration that auto-releases branch-scoped claims.

A companion to :mod:`synapse_channel.git.gitclaim`. ``synapse git-hook install``
writes ``post-commit`` and ``post-merge`` hooks that call ``synapse git-release``,
which releases this agent's branch-scoped claims whose declared paths were just
committed or merged. As everywhere in the git integration, the work is entirely
client-side: the hub only ever receives an ordinary release and never learns that
git was involved. Both the git executor and the file resolution are injectable so
the flow is unit-testable without a real repository.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import stat
import sys
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from websockets.exceptions import ConnectionClosed

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.owner_registration import close_owner, register_owner
from synapse_channel.core.path_identity import (
    ClaimScopeIdentity,
    PathIdentityError,
    claim_scope_covers_path,
    claim_worktrees_match,
    parse_optional_claim_scope_identity,
)
from synapse_channel.core.protocol import MessageType, loads_document
from synapse_channel.core.release_sidecar import release_connection_name
from synapse_channel.git.gitclaim import AgentFactory, GitError, GitRunner, _default_git_runner
from synapse_channel.git.path_identity import resolve_claim_scope_identity
from synapse_channel.git.semantic_enforcement import (
    project_change_paths,
    semantic_sources_from_paths,
)
from synapse_channel.git.semantic_release import (
    SemanticReleaseResolver,
    release_candidates,
    release_context,
    resolve_release_semantics,
)
from synapse_channel.terminal_text import shell_command_arg, shell_long_option, terminal_text

WelcomeProbe = Callable[[str], Awaitable[bool | None]]

HOOK_MARKER = "# synapse-git-hook"
"""Marker line that identifies a hook this tool wrote, so it is never clobbered."""

TRIGGER_HOOKS = {"commit": "post-commit", "merge": "post-merge"}
"""Maps an auto-release trigger to the git hook filename that fires it."""

RELEASE_UNREACHABLE_EXIT_CODE = 69
"""Exit when git-release could not reach the hub and claims may stay held.

69 is the usual service-unavailable status. 75 is already the waker's temporary
reload, so this result uses a different code. The installed hook keeps
``|| true`` and does not fail the commit.
"""

RELEASE_REFUSED_EXIT_CODE = 1
"""Exit when the hub refused a release and the claim is still held, as ``synapse release`` does."""


def hooks_directory(*, runner: GitRunner = _default_git_runner) -> Path:
    """Return the repository's git hooks directory via ``git rev-parse``."""
    return Path(runner(["rev-parse", "--git-path", "hooks"]))


def _resolve_synapse_bin(explicit: str | None) -> str:
    """Resolve the ``synapse`` executable baked into a hook.

    An explicit path wins; otherwise the absolute path of ``synapse`` on the
    current ``PATH`` is used, so a hook is not vulnerable to a later ``PATH``
    hijack. When ``synapse`` cannot be found, the bare name is used as a fallback
    (resolved from ``PATH`` at hook time).
    """
    if explicit:
        return explicit
    found = shutil.which("synapse")
    return str(Path(found).resolve()) if found else "synapse"


def _hook_script(
    trigger: str, *, uri: str, name: str, token_file: str | None, synapse_bin: str
) -> str:
    """Build the shell-script body of a hook that calls ``synapse git-release``.

    The hook passes ``--resolve-identity`` so ``git-release`` reads the seat
    identity, hub, and token file recorded for the *current* worktree by
    ``synapse git-init``. Because git worktrees share one hooks directory, that
    resolution lets a single shared hook release each worktree's own claims.
    The baked ``--name`` stays in the script for a caller that does not pass
    ``--resolve-identity``. A hook that does pass it skips the release when the
    worktree records no identity.

    Every value baked into the script is shell-quoted, so a name, URI, token path,
    or executable path containing spaces or shell metacharacters can neither break
    the hook nor inject a command into it. ``synapse_bin`` is the resolved path to
    the ``synapse`` executable (an absolute path hardens the hook against a
    ``PATH`` hijack).
    """
    auth = f" {shell_long_option('--token-file', token_file)}" if token_file else ""
    # The comment is part of the installed script: a hook never blocks a commit,
    # so a non-zero release result must not fail the commit that just landed.
    return (
        "#!/bin/sh\n"
        f"{HOOK_MARKER}\n"
        "# A hook never blocks a commit: git-release exits non-zero when the\n"
        "# hub was not reached, and that result must not fail the commit.\n"
        f"{shell_command_arg(synapse_bin)} git-release --resolve-identity "
        f"{shell_long_option('--trigger', trigger)} {shell_long_option('--uri', uri)} "
        f"{shell_long_option('--name', name)}{auth} || true\n"
    )


def install_hooks(
    *,
    uri: str,
    name: str,
    token_file: str | None = None,
    synapse_bin: str | None = None,
    runner: GitRunner = _default_git_runner,
    hooks_dir: Path | None = None,
) -> list[str]:
    """Install ``post-commit`` and ``post-merge`` auto-release hooks.

    A hook this tool already wrote (carrying :data:`HOOK_MARKER`) is overwritten;
    a pre-existing hook from anything else is left untouched and reported, so a
    user's own hooks are never clobbered.

    Parameters
    ----------
    uri : str
        Hub endpoint written into the hook script.
    name : str
        Agent identity written into the hook script. At run time
        ``--resolve-identity`` uses the worktree's identity, and skips the
        release when the worktree records none.
    token_file : str | None, default=None
        A token file written into the hook for a caller that does not resolve
        its identity at run time.
    synapse_bin : str | None, default=None
        Path to the ``synapse`` executable to invoke from the hook; when ``None``
        the absolute path of ``synapse`` on the current ``PATH`` is baked in, so
        the hook is not vulnerable to a later ``PATH`` hijack.
    runner : GitRunner, default=_default_git_runner
        The git executor; injectable for testing.
    hooks_dir : Path | None, default=None
        Override the hooks directory; resolved from git when ``None``.

    Returns
    -------
    list[str]
        One human-readable line per hook installed or skipped.
    """
    target = hooks_dir if hooks_dir is not None else hooks_directory(runner=runner)
    target.mkdir(parents=True, exist_ok=True)
    binary = _resolve_synapse_bin(synapse_bin)
    results: list[str] = []
    for trigger, filename in sorted(TRIGGER_HOOKS.items()):
        path = target / filename
        if path.exists() and HOOK_MARKER not in path.read_text(encoding="utf-8", errors="ignore"):
            results.append(f"skipped {filename}: a non-Synapse hook already exists")
            continue
        path.write_text(
            _hook_script(trigger, uri=uri, name=name, token_file=token_file, synapse_bin=binary),
            encoding="utf-8",
        )
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        results.append(f"installed {filename} (releases claims set to auto-release on {trigger})")
    return results


def hook_installed(
    trigger: str,
    *,
    runner: GitRunner = _default_git_runner,
    hooks_dir: Path | None = None,
) -> bool:
    """Return whether this tool's auto-release hook for ``trigger`` is installed.

    Only the client-side git hook selects claims for auto-release. On a
    shared-token hub, or a hub with no token, the hub also refuses a sidecar
    release unless the claim's ``auto_release_on`` is the commit or merge
    trigger that release presents. This report tells a caller whether a
    ``--auto-release-on commit/merge`` claim will be released automatically,
    or is waiting on a ``synapse git-hook``.

    Parameters
    ----------
    trigger : str
        ``commit`` or ``merge``; any other value returns ``False``.
    runner : GitRunner, default=_default_git_runner
        The git executor; injectable for testing.
    hooks_dir : Path | None, default=None
        Override the hooks directory; resolved from git when ``None``.

    Returns
    -------
    bool
        ``True`` only when the matching hook file exists and carries
        :data:`HOOK_MARKER` (so a user's unrelated hook of the same name is not
        mistaken for one of ours).
    """
    filename = TRIGGER_HOOKS.get(trigger)
    if filename is None:
        return False
    target = hooks_dir if hooks_dir is not None else hooks_directory(runner=runner)
    path = target / filename
    return path.exists() and HOOK_MARKER in path.read_text(encoding="utf-8", errors="ignore")


def _hook_synapse_bin(text: str) -> str | None:
    """Return the ``synapse`` executable a Synapse hook script invokes, or ``None``.

    Reads the resolved binary back out of the hook's ``git-release`` command
    (the first shell token). Comment lines are ignored, so a note that mentions
    the command is not mistaken for it.
    """
    for line in text.splitlines():
        if line.lstrip().startswith("#") or "git-release" not in line:
            continue
        tokens = shlex.split(line)
        return tokens[0] if tokens else None
    return None


def _binary_resolvable(synapse_bin: str | None) -> bool:
    """Return whether a hook's ``synapse`` executable can be found and run.

    An absolute path must be an executable file; a bare name must resolve on the
    current ``PATH``. ``None`` (no binary parsed) is never resolvable.
    """
    if not synapse_bin:
        return False
    candidate = Path(synapse_bin)
    if candidate.is_absolute():
        return candidate.is_file() and os.access(candidate, os.X_OK)
    return shutil.which(synapse_bin) is not None


def check_hooks(
    *,
    runner: GitRunner = _default_git_runner,
    hooks_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Report the install state of each auto-release hook and its executable.

    Only the client-side hook selects claims for auto-release, and a hook that
    is missing — or that bakes in a ``synapse`` path which has since moved —
    fails silently at commit time. On a shared-token hub, or a hub with no
    token, the hub also refuses a sidecar release unless the claim's
    ``auto_release_on`` is the trigger that release presents. This surfaces
    the hook state so an operator can
    confirm a working setup with ``synapse git-hook test`` instead of discovering a
    no-op the next time a claim should have auto-released.

    Parameters
    ----------
    runner : GitRunner, default=_default_git_runner
        The git executor; injectable for testing.
    hooks_dir : Path | None, default=None
        Override the hooks directory; resolved from git when ``None``.

    Returns
    -------
    list[dict[str, Any]]
        One mapping per trigger (sorted): ``trigger``, ``filename``, ``installed``
        (carries :data:`HOOK_MARKER`), ``synapse_bin`` (the executable the hook
        invokes, or ``None``), and ``binary_ok`` (whether that executable resolves).
    """
    target = hooks_dir if hooks_dir is not None else hooks_directory(runner=runner)
    report: list[dict[str, Any]] = []
    for trigger, filename in sorted(TRIGGER_HOOKS.items()):
        path = target / filename
        text = path.read_text(encoding="utf-8", errors="ignore") if path.exists() else ""
        installed = HOOK_MARKER in text
        synapse_bin = _hook_synapse_bin(text) if installed else None
        report.append(
            {
                "trigger": trigger,
                "filename": filename,
                "installed": installed,
                "synapse_bin": synapse_bin,
                "binary_ok": _binary_resolvable(synapse_bin) if installed else False,
            }
        )
    return report


def changed_files(trigger: str, *, runner: GitRunner = _default_git_runner) -> list[str]:
    """Return the files touched by the just-completed commit or merge.

    Parameters
    ----------
    trigger : str
        ``commit`` (files in ``HEAD``) or ``merge`` (the ``ORIG_HEAD..HEAD`` range).
    runner : GitRunner, default=_default_git_runner
        The git executor; injectable for testing.

    Returns
    -------
    list[str]
        Repository-relative paths of the changed files.
    """
    if trigger == "merge":
        out = runner(["diff", "--name-only", "ORIG_HEAD", "HEAD"])
    else:
        out = runner(["diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"])
    return [line for line in out.splitlines() if line.strip()]


def _paths_overlap(
    claim_paths: list[str],
    changed: list[str],
    claim_identity: ClaimScopeIdentity | None = None,
    changed_identity: ClaimScopeIdentity | None = None,
) -> bool:
    """Return whether a claim's declared paths intersect the changed files.

    An empty claim scope (the whole worktree) is touched by any change. A declared
    path matches a changed file it equals or is a directory prefix of. When path
    identities are present, matching is filesystem-canonical; otherwise literal
    path comparison is retained.
    """
    if not claim_paths:
        return bool(changed)
    for claim_index, raw in enumerate(claim_paths):
        prefix = raw.rstrip("/")
        for changed_index, changed_path in enumerate(changed):
            if claim_scope_covers_path(
                prefix,
                claim_identity.paths[claim_index] if claim_identity is not None else None,
                changed_path,
                changed_identity.paths[changed_index] if changed_identity is not None else None,
                case_sensitive=(
                    claim_identity.case_sensitive and changed_identity.case_sensitive
                    if claim_identity is not None and changed_identity is not None
                    else claim_identity.case_sensitive
                    if claim_identity is not None
                    else changed_identity.case_sensitive
                    if changed_identity is not None
                    else None
                ),
            ):
                return True
    return False


def _report_unreached_release(*, name: str, uri: str, changed: list[str], reached: bool) -> int:
    """Warn that this release did not happen and return the unreached code.

    A hub that was ``reached`` ended the connection or gave no answer in time.

    Claim task ids are not stored in the repository. The warning says the claims
    of ``name`` may stay held, names the paths this commit changed when git
    reported any, and prints the manual ``synapse release`` command.
    """
    problem = (
        f"The hub at {uri} did not say which claims are held."
        if reached
        else f"Could not reach hub at {uri}."
    )
    print(f"[{name}] {problem}", file=sys.stderr)
    if changed:
        listed = ", ".join(changed)
        print(
            f"Claims of {name} may stay held. This commit changed: {listed}.",
            file=sys.stderr,
        )
    else:
        print(f"Claims of {name} may stay held.", file=sys.stderr)
    command = (
        f"synapse release {shell_long_option('--name', name)} "
        f"{shell_long_option('--uri', uri)} -- <task>"
    )
    print(f"Release them with: {command}", file=sys.stderr)
    return RELEASE_UNREACHABLE_EXIT_CODE


async def welcome_advertises_release_sidecar(uri: str, *, timeout: float = 1.0) -> bool | None:
    """Read one welcome without binding a name.

    ``True`` when the welcome advertises ``release_sidecar``. ``False`` when a
    welcome arrives without it, so the caller must not open ``<name>-release``.
    ``None`` when no welcome arrives in ``timeout`` (a secured hub withholds it
    until authentication). The probe sends no frame.
    """
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidHandshake

    try:
        async with connect(uri, open_timeout=timeout) as websocket:
            raw = await asyncio.wait_for(websocket.recv(), timeout=timeout)
    except (TimeoutError, OSError, InvalidHandshake, EOFError):
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        data = loads_document(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("type") != MessageType.WELCOME:
        return None
    return data.get("release_sidecar") is True


def _release_connection_names(owner: str, advertised: bool | None) -> list[str]:
    """Choose the connection names.

    A welcome without the sidecar uses the seat alone. Otherwise the sidecar is
    tried first and the seat is the single fallback, including when the welcome
    advertises the sidecar and that attempt does not register.
    """
    if advertised is False:
        return [owner]
    return [release_connection_name(owner), owner]


async def _open_release_connection(
    owner: str,
    collect: Callable[[dict[str, Any]], Awaitable[None]],
    *,
    uri: str,
    token: str | None,
    advertised: bool | None,
    agent_factory: AgentFactory,
    registrar: Callable[..., Awaitable[asyncio.Task[None] | None]],
    ready_timeout: float,
) -> tuple[Any, asyncio.Task[None] | None]:
    """Bind the first connection name the hub accepts."""
    agent: Any = None
    conn_task: asyncio.Task[None] | None = None
    for connection_name in _release_connection_names(owner, advertised):
        agent = agent_factory(connection_name, collect, uri=uri, verbose=False, token=token)
        conn_task = await registrar(agent, ready_timeout)
        if conn_task is not None:
            return agent, conn_task
        await close_owner(agent, conn_task)
        agent, conn_task = None, None
    return agent, conn_task


@dataclass
class _HubAnswers:
    """What the hub has answered on one release connection."""

    snapshots: list[dict[str, Any]] = field(default_factory=list)
    refusals: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    async def collect(self, data: dict[str, Any]) -> None:
        """Keep the lists of the claims and the hub's reasons.

        A refused release has its own frame. A gate in front of it, such as the access
        rules, answers with an error that names no task.
        """
        if data.get("type") == MessageType.STATE_SNAPSHOT:
            snapshot = data.get("snapshot", {})
            if isinstance(snapshot, dict):
                self.snapshots.append(snapshot)
        elif data.get("type") == MessageType.RELEASE_DENIED:
            self.refusals[str(data.get("task_id"))] = str(data.get("payload"))
        elif data.get("type") == MessageType.ERROR:
            self.errors.append(str(data.get("payload")))

    def leases(self, name: str) -> dict[str, object]:
        """Return the epoch of each claim that ``name`` holds in the latest list."""
        claims = self.snapshots[-1].get("active_claims") or []
        return {
            str(claim.get("task_id")): claim.get("epoch")
            for claim in claims
            if claim.get("owner") == name
        }

    def reason(self, task_id: str) -> str:
        """Return why the hub kept the claim, as far as it said so."""
        said = self.refusals.get(task_id) or "; ".join(dict.fromkeys(self.errors))
        return said or "it gave no reason"


async def _bind_release_agent(
    owner: str,
    *,
    uri: str,
    token: str | None,
    welcome_probe: WelcomeProbe,
    agent_factory: AgentFactory,
    registrar: Callable[..., Awaitable[asyncio.Task[None] | None]],
    ready_timeout: float,
) -> tuple[Any, asyncio.Task[None] | None, _HubAnswers]:
    """Open the release connection and collect what the hub answers on it."""
    answers = _HubAnswers()
    agent, conn_task = await _open_release_connection(
        owner,
        answers.collect,
        uri=uri,
        token=token,
        advertised=await welcome_probe(uri),
        agent_factory=agent_factory,
        registrar=registrar,
        ready_timeout=ready_timeout,
    )
    return agent, conn_task, answers


def _commit_touches_claim(
    claim: Mapping[str, Any],
    claim_paths: list[str],
    root: str,
    changed: list[str],
    changed_identity: ClaimScopeIdentity,
    semantic_changed: tuple[str, ...],
) -> bool:
    """Return whether a claim covers what was committed, in this worktree and no other.

    Physical changed paths carry filesystem identity; projected semantic sources keep
    literal overlap for symbol scopes.
    """
    try:
        claim_identity = parse_optional_claim_scope_identity(claim)
    except PathIdentityError:
        return False
    claim_worktree = str(claim.get("worktree") or "")
    if claim_identity is not None and (
        not claim_identity.validates_display_scope(claim_worktree, claim_paths)
        or claim_identity.case_sensitive != changed_identity.case_sensitive
    ):
        return False
    if not claim_worktrees_match(claim_worktree, claim_identity, root, changed_identity):
        return False
    return _paths_overlap(claim_paths, changed, claim_identity, changed_identity) or (
        bool(semantic_changed) and _paths_overlap(claim_paths, list(semantic_changed))
    )


async def _listed_claims(agent: Any, answers: _HubAnswers) -> list[Any] | None:
    """Ask the hub which claims are held; ``None`` when it did not say it.

    No answer is not the answer that nothing is held. The hub works through the frames of
    a connection in turn, so an answer also says that it has read those before it.
    """
    if agent is None:
        return None
    known = len(answers.snapshots)
    with suppress(ConnectionClosed):
        await agent.request_state()
    for _ in range(40):
        if len(answers.snapshots) > known:
            return answers.snapshots[-1].get("active_claims") or []
        await asyncio.sleep(0.05)
    return None


async def _release_claims(
    agent: Any, answers: _HubAnswers, *, name: str, trigger: str, released: list[str]
) -> int | None:
    """Release the claims and say what became of them; ``None`` when the hub read nothing.

    The hub refused a release when ``name`` still holds the same lease behind it, whatever
    frame it answered with. A claim that somebody else has released or taken in the
    meantime, or that this name has claimed anew, needs nothing here.
    """
    if not released:
        return 0
    before = answers.leases(name)
    answers.errors.clear()
    for task_id in released:
        with suppress(ConnectionClosed):
            await agent.release(task_id, trigger=trigger)
    if await _listed_claims(agent, answers) is None:
        return None
    same = before.items() & answers.leases(name).items()
    kept = [task_id for task_id in released if (task_id, before.get(task_id)) in same]
    requested = [task_id for task_id in released if task_id not in kept]
    if requested:
        print(f"release requested on {trigger}: {', '.join(requested)}")
    for task_id in kept:
        print(
            f"[{name}] The hub refused to release '{task_id}': "
            f"{terminal_text(answers.reason(task_id))}",
            file=sys.stderr,
        )
    return RELEASE_REFUSED_EXIT_CODE if kept else 0


async def _close_release_connection(agent: Any, conn_task: asyncio.Task[None] | None) -> None:
    """Join a release connection when one was opened."""
    if agent is not None:
        await close_owner(agent, conn_task)


async def run_git_release(
    *,
    uri: str,
    name: str,
    trigger: str,
    token: str | None = None,
    agent_factory: AgentFactory = SynapseAgent,
    runner: GitRunner = _default_git_runner,
    semantic_resolver: SemanticReleaseResolver = resolve_release_semantics,
    ready_timeout: float = 5.0,
    welcome_probe: WelcomeProbe = welcome_advertises_release_sidecar,
    registrar: Callable[..., Awaitable[asyncio.Task[None] | None]] = register_owner,
) -> int:
    """Release this agent's branch-scoped claims whose paths were committed/merged.

    A hook must never block a commit, so the installed hook keeps ``|| true``.
    An unreachable hub, including a name conflict that outlasts the registration
    budget, is still not a successful release, and neither is a hub that ends the
    connection or does not answer before it has listed the claims or read the releases:
    this function warns on stderr and returns :data:`RELEASE_UNREACHABLE_EXIT_CODE`.
    A git failure before the hub is contacted returns ``1``, and so does a release that the
    hub refused while the claim is still held; its reason goes to stderr.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    name : str
        Identity of the releasing agent.
    trigger : str
        ``commit`` or ``merge`` — only claims whose ``auto_release_on`` matches are
        released.
    token : str | None, default=None
        Shared-secret token for a secured hub.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the hub client; injectable for testing.
    runner : GitRunner, default=_default_git_runner
        The git executor; injectable for testing.
    semantic_resolver : SemanticReleaseResolver, default=resolve_release_semantics
        Committed-diff resolver for semantic claims; injectable for testing.
    ready_timeout : float, default=5.0
        Maximum seconds to wait for the hook client to receive the hub welcome.
    welcome_probe : WelcomeProbe, default=welcome_advertises_release_sidecar
        Checks whether the hub's welcome advertises the release sidecar.
    registrar : Callable[..., Awaitable[asyncio.Task[None] | None]], default=register_owner
        Registers the owner connection the release is sent through.

    Returns
    -------
    int
        ``0`` when the hub has read the release, including when no claim matched;
        :data:`RELEASE_UNREACHABLE_EXIT_CODE` when the hub could not be reached or
        did not answer;
        ``1`` when git fails before the hub is contacted, or when the hub refused a
        release of a claim that is still held.
    """
    try:
        changed = changed_files(trigger, runner=runner)
        root, branch = release_context(runner=runner)
    except GitError as exc:
        print(f"git error: {exc}")
        return 1

    try:
        canonical_root, canonical_changed, changed_identity = resolve_claim_scope_identity(
            root,
            changed,
            runner=runner,
        )
        changed = list(canonical_changed)
        root = canonical_root
    except (OSError, PathIdentityError, RuntimeError, ValueError):
        # Never release a claim when the local repository identity is unknown.
        # Returning zero preserves the post-hook contract without a fail-open
        # literal-path downgrade that could free another worktree's claim.
        return 0
    agent, conn_task, answers = await _bind_release_agent(
        name,
        uri=uri,
        token=token,
        welcome_probe=welcome_probe,
        agent_factory=agent_factory,
        registrar=registrar,
        ready_timeout=ready_timeout,
    )
    try:
        unreached = partial(_report_unreached_release, name=name, uri=uri, changed=changed)
        claims = await _listed_claims(agent, answers)
        if claims is None:
            return unreached(reached=agent is not None)
        candidates = release_candidates(
            claims,
            name=name,
            trigger=trigger,
            root=root,
            branch=branch,
        )
        semantic_sources = tuple(
            dict.fromkeys(
                source
                for _claim, paths in candidates
                for source in semantic_sources_from_paths(paths)
            )
        )
        semantic_changed: tuple[str, ...] = ()
        if semantic_sources:
            try:
                semantic_changed = project_change_paths(
                    semantic_sources,
                    semantic_resolver(root, trigger, semantic_sources),
                )
            except (OSError, RuntimeError, ValueError) as exc:
                print(f"[{name}] semantic auto-release retained symbol claims: {exc}")
        released = [
            str(claim.get("task_id"))
            for claim, paths in candidates
            if _commit_touches_claim(
                claim, list(paths), root.as_posix(), changed, changed_identity, semantic_changed
            )
        ]
        code = await _release_claims(agent, answers, name=name, trigger=trigger, released=released)
        return unreached(reached=True) if code is None else code
    finally:
        await _close_release_connection(agent, conn_task)
