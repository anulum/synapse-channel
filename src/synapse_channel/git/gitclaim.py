# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — client-side git integration for branch-scoped claims
"""Client-side git integration for branch-scoped claims.

Git execution stays on the client side of the bus, with its dependency-neutral
subprocess boundary in :mod:`synapse_channel.git.git_runtime`. The hub never
runs git or reads a filesystem: a git-aware agent resolves its current branch
locally and attaches the result as opaque metadata on an ordinary claim, so the
hub can display and group claims by branch without ever touching a repository.
This module resolves the branch and drives a git-scoped claim through a
:class:`~synapse_channel.client.agent.SynapseAgent`.

The git subprocess is injectable (``runner``) so the flow is unit-testable
without a real repository.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.claim_confirmation import (
    DEFAULT_CLAIM_REPLY_TIMEOUT,
    ClaimIntent,
    valid_claim_timeout,
)
from synapse_channel.core.state import GitContext
from synapse_channel.git.claim_transport import claim_outcome
from synapse_channel.git.git_runtime import (
    GitError as GitError,
)
from synapse_channel.git.git_runtime import (
    GitRunner as GitRunner,
)
from synapse_channel.git.git_runtime import (
    _default_git_runner as _default_git_runner,
)
from synapse_channel.git.semantic_claim_request import (
    resolve_semantic_request,
    write_semantic_evidence,
)
from synapse_channel.terminal_text import shell_command_arg, shell_long_option

AgentFactory = Callable[..., SynapseAgent]
"""Factory that builds the hub client; injectable for testing."""


def _unique_ordered(values: list[str]) -> list[str]:
    """Return values without duplicates while preserving first-seen order."""
    return list(dict.fromkeys(values))


def resolve_branch(*, runner: GitRunner = _default_git_runner) -> str:
    """Return the current branch via ``git rev-parse --abbrev-ref HEAD``.

    Parameters
    ----------
    runner : GitRunner, default=_default_git_runner
        The git executor; injectable for testing.

    Returns
    -------
    str
        The current branch name (``HEAD`` when detached).

    Raises
    ------
    GitError
        When the git command fails.
    """
    return runner(["rev-parse", "--abbrev-ref", "HEAD"])


def resolve_repo(*, runner: GitRunner = _default_git_runner) -> str:
    """Return the repository root via ``git rev-parse --show-toplevel``.

    The root path labels the claim's worktree so that claims in *different*
    repositories never contend: a git-scoped claim must isolate its file scope to
    its own repository, never to the hub's shared default tree. Two linked git
    worktrees over one ``.git`` resolve to distinct roots and so stay isolated
    too, which is the worktree-isolation contract the scope model already honours.

    Parameters
    ----------
    runner : GitRunner, default=_default_git_runner
        The git executor; injectable for testing.

    Returns
    -------
    str
        The absolute path of the repository's top-level directory.

    Raises
    ------
    GitError
        When the git command fails.
    """
    return runner(["rev-parse", "--show-toplevel"])


def _warn_if_auto_release_unbacked(
    auto_release_on: str, task_id: str, name: str, *, runner: GitRunner
) -> None:
    """Warn when a claim's auto-release trigger has no git hook to enact it.

    ``auto_release_on commit/merge`` is enacted only by the client-side git hook,
    never by the hub, so without ``synapse git-hook`` installed the claim sits held
    until it is dropped manually. The note points at both remedies — install the
    hook, or release it by hand — so the banner never implies an automation that is
    not actually wired. (Imported lazily because :mod:`synapse_channel.git.githook`
    imports this module.)
    """
    if auto_release_on not in ("commit", "merge"):
        return
    from synapse_channel.git.githook import hook_installed

    if hook_installed(auto_release_on, runner=runner):
        return
    release_command = (
        f"synapse release {shell_long_option('--name', name)} -- {shell_command_arg(task_id)}"
    )
    print(
        f"  note: auto-release on {auto_release_on} is enacted by a git hook that is "
        f"not installed in this clone — it will NOT fire. Run `synapse git-hook` once "
        f"to enable it, or drop the claim manually with "
        f"`{release_command}`."
    )


async def run_git_claim(
    *,
    uri: str,
    name: str,
    task_id: str,
    paths: list[str],
    base: str = "main",
    auto_release_on: str = "merge",
    token: str | None = None,
    semantic_selectors: tuple[str, ...] = (),
    semantic_diff_base: str | None = None,
    semantic_diff_head: str | None = None,
    semantic_diff_paths: tuple[str, ...] = (),
    semantic_evidence_json: str | None = None,
    agent_factory: AgentFactory = SynapseAgent,
    runner: GitRunner = _default_git_runner,
    ready_timeout: float = 5.0,
    attempts: int | None = None,
    poll_interval: float = 0.05,
    reply_timeout: float = DEFAULT_CLAIM_REPLY_TIMEOUT,
    confirm_only: bool = False,
) -> int:
    """Resolve the current branch and send a git-scoped claim, printing the outcome.

    The branch is resolved locally and carried as a :class:`GitContext` on an
    ordinary claim; the hub treats it as opaque metadata. The repository root is
    also resolved locally and set as the claim's worktree, so a git-scoped claim
    is isolated to its own repository and never contends with a claim in another
    repository (even one declaring identically-named paths).

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    name : str
        Identity of the claiming agent.
    task_id : str
        Identifier of the task to claim.
    paths : list[str]
        File-scope paths to declare on the claim.
    base : str, default="main"
        The branch the work merges back into. Defaults to ``main``.
    auto_release_on : str, default="merge"
        The declared auto-release trigger (``manual``/``commit``/``merge``) a
        git hook will later enact. Defaults to ``merge``.
    token : str | None, default=None
        Shared-secret token for a secured hub.
    semantic_selectors : tuple[str, ...], default=()
        Client-side semantic selectors in ``kind:value`` form. They are resolved
        against the local git root into ordinary ``paths`` before the claim is
        sent; the hub never receives semantic selectors.
    semantic_diff_base : str | None, default=None
        Local Git revision the semantic diff starts from; ``None`` for none.
    semantic_diff_head : str | None, default=None
        Local Git revision the semantic diff ends at; ``None`` compares the
        base with the working tree.
    semantic_diff_paths : tuple[str, ...], default=()
        Optional repository-relative path filters for diff inference.
    semantic_evidence_json : str | None, default=None
        Optional destination for receipt-ready selector evidence JSON. Relative
        paths are written below the resolved git root.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the hub client; injectable for testing.
    runner : GitRunner, default=_default_git_runner
        The git executor; injectable for testing.
    ready_timeout : float, default=5.0
        Seconds to wait for the hub connection readiness event.
    attempts : int | None, default=None
        Legacy deadline override: ``attempts * poll_interval`` seconds.
        Omit to use ``reply_timeout``. No polling is performed.
    poll_interval : float, default=0.05
        Legacy per-attempt duration, used only with ``attempts``.
    reply_timeout : float, default=DEFAULT_CLAIM_REPLY_TIMEOUT
        Deadline for each send/reply exchange, including confirmation. Defaults
        to 30 seconds; must be finite, positive and at most 300 seconds.
    confirm_only : bool, default=False
        Read and verify the existing exact lease without claiming or renewing it.

    Returns
    -------
    int
        ``0`` on a grant or confirmed live lease; ``1`` on Git/readiness failure
        or explicit denial; ``2`` on an invalid deadline; ``3`` when the outcome
        remains unknown. Unknown never authorizes edits or implies a denial.
    """
    deadline = reply_timeout if attempts is None else attempts * poll_interval
    if not valid_claim_timeout(deadline) or not valid_claim_timeout(ready_timeout):
        print("git claim refused: deadlines must be finite, positive and at most 300 seconds")
        return 2
    try:
        branch = resolve_branch(runner=runner)
        repo = resolve_repo(runner=runner)
    except GitError:
        print("git error: could not resolve the current repository and branch")
        return 1
    repo_root = Path(repo)
    try:
        semantic_request = resolve_semantic_request(
            repo_root,
            selectors=semantic_selectors,
            diff_base=semantic_diff_base,
            diff_head=semantic_diff_head,
            diff_paths=semantic_diff_paths,
        )
        if semantic_evidence_json and (
            semantic_request.selector_records or semantic_request.diff_base is not None
        ):
            write_semantic_evidence(semantic_request, repo_root, semantic_evidence_json)
    except (RuntimeError, ValueError):
        print("semantic claim error: could not resolve the requested semantic scope")
        return 1
    except OSError:
        print("semantic claim evidence error: could not write semantic evidence")
        return 1
    if semantic_request.selector_records:
        print(f"semantic selectors resolved: {len(semantic_request.selector_records)} selector(s)")
    if semantic_request.diff_base is not None:
        narrowed = sum(record.narrowed for record in semantic_request.diff_records)
        print(
            "semantic diff resolved: "
            f"{len(semantic_request.diff_records)} file(s), {narrowed} narrowed"
        )
    claim_paths = _unique_ordered([*paths, *semantic_request.claim_paths])
    try:
        from synapse_channel.git.path_identity import resolve_claim_scope_identity

        canonical_root, canonical_paths, path_identity = resolve_claim_scope_identity(
            repo_root,
            claim_paths,
            runner=runner,
        )
    except (OSError, RuntimeError, ValueError):
        print("claim path identity error: could not resolve canonical claim paths")
        return 1
    context = GitContext(branch=branch, base=base, auto_release_on=auto_release_on)

    intent = ClaimIntent(
        task_id=task_id.strip(),
        owner=name,
        worktree=canonical_root.as_posix(),
        paths=canonical_paths,
        path_identity=path_identity.as_dict(),
        git=context.as_dict(),
    )
    status, recovered = await claim_outcome(
        uri=uri,
        intent=intent,
        token=token,
        agent_factory=agent_factory,
        ready_timeout=ready_timeout,
        reply_timeout=deadline,
        confirm_only=confirm_only,
    )
    if status == 0:
        label = "confirmed live claim" if recovered else "claimed"
        print(
            f"{label} '{task_id}' on branch {branch} "
            f"(base {base}, auto-release on {auto_release_on})"
        )
        _warn_if_auto_release_unbacked(auto_release_on, task_id, name, runner=runner)
    return status
