# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — local health checks behind the `synapse doctor` command
"""Local health checks behind ``synapse doctor``.

Each check produces a :class:`Diagnosis` — a named pass/warn/fail verdict with a
concrete remedy — so the dispatch can render them and exit non-zero when a check
fails. The checks are pure functions of their inputs (a resolved identity, the
configured URI and token, a reachability result, the live roster), so the whole
diagnosis is testable without a live hub; :mod:`synapse_channel.cli_doctor`
gathers the live inputs and renders the report.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from synapse_channel.core.hub import is_loopback_host
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.url_parts import split_url
from synapse_channel.machine_identity import MACHINE_KEY_FILENAME, identity_dir
from synapse_channel.terminal_text import shell_long_option, terminal_text
from synapse_channel.waiter_identity import (
    pane_waiter_name,
    presence_holders,
    split_roster,
    waiter_name,
    waiter_owner,
)

if TYPE_CHECKING:
    # Import-time-only: keeps the ``Identity`` type annotation without importing
    # ``ergonomics`` at runtime, which would close an ergonomics -> cli -> cli_doctor
    # -> diagnostics import cycle.
    from synapse_channel.ergonomics import Identity

DoctorStatus = Literal["pass", "warn", "fail"]
"""The three verdicts a check can return."""

_STATUS_OK_MARK = "ok"
"""Rendered marker for a passing doctor check."""

_GIT_TOPLEVEL_TIMEOUT_SECONDS = 10.0
"""How long ``git rev-parse --show-toplevel`` may take before the root counts as unresolved."""

_STATUS_MARK: dict[DoctorStatus, str] = {
    "pass": _STATUS_OK_MARK,
    "warn": "warn",
    "fail": "FAIL",
}
"""How each status is marked in a rendered report line."""


@dataclass(frozen=True)
class Diagnosis:
    """One named check verdict with a remedy.

    Attributes
    ----------
    check : str
        Short check name shown in the report.
    status : DoctorStatus
        ``pass`` healthy, ``warn`` a non-fatal footgun, ``fail`` a misconfiguration
        the user almost certainly wants to fix.
    detail : str
        One line on what was found.
    remedy : str, default=""
        What to do about it; empty when nothing is needed.
    """

    check: str
    status: DoctorStatus
    detail: str
    remedy: str = ""


def check_machine_key_home(env: Mapping[str, str]) -> Diagnosis:
    """Name ``XDG_DATA_HOME`` as the holder of the pinned machine key.

    The auto-provisioned key lives under that data home. Pointing
    ``XDG_DATA_HOME`` somewhere else creates a second key, and a hub that
    already pinned the seat refuses the new key with close code 4013.

    Parameters
    ----------
    env : Mapping[str, str]
        Process environment. ``XDG_DATA_HOME`` selects the data home; an empty
        value uses ``$HOME/.local/share``.

    Returns
    -------
    Diagnosis
        A pass when the data home is the XDG default, or a warning when
        ``XDG_DATA_HOME`` redirects it.
    """
    raw = env.get("XDG_DATA_HOME", "").strip()
    home = env.get("HOME", "").strip()
    default_home = (Path(home) if home else Path.home()) / ".local" / "share"
    data_home = Path(raw) if raw else default_home
    key_path = identity_dir(base=data_home) / MACHINE_KEY_FILENAME
    detail = f"XDG_DATA_HOME holds the pinned machine key at {key_path}"
    if raw and Path(raw) != default_home:
        return Diagnosis(
            check="machine-key-home",
            status="warn",
            detail=detail,
            remedy=(
                "Redirecting XDG_DATA_HOME creates a second machine key and the hub "
                "refuses the pinned seat with 4013. Keep one data home for every "
                "command that must present that key."
            ),
        )
    suffix = "" if raw else " (XDG_DATA_HOME is unset; the XDG default applies)"
    return Diagnosis(check="machine-key-home", status="pass", detail=detail + suffix)


def check_identity(identity: Identity) -> Diagnosis:
    """Verify the resolved coordination identity is deliberate, not accidental.

    A project that resolves to the home directory, a system path, or an empty
    string is almost always an accident, and one derived from the working
    directory is fragile (the CWD resets between harness tool calls), so each is
    surfaced with the fix.
    """
    if not identity.plausible:
        return Diagnosis(
            check="identity",
            status="fail",
            detail=(
                f"resolved project {identity.project!r} (from {identity.source}) looks "
                "accidental — the home directory, a system path, or empty"
            ),
            remedy="set $SYN_PROJECT or pass --project <repo> so the identity is explicit",
        )
    if identity.source == "cwd":
        return Diagnosis(
            check="identity",
            status="warn",
            detail=f"project {identity.project!r} was derived from the working directory",
            remedy="set $SYN_PROJECT or pass --project to pin it (the CWD drifts between calls)",
        )
    return Diagnosis(
        check="identity",
        status="pass",
        detail=(
            f"project {identity.project!r} (identity {identity.identity!r}) from {identity.source}"
        ),
    )


def check_send_identity(send_name: str, *, project: str) -> Diagnosis:
    """Flag a send name that would not receive project-routed replies.

    Project membership is the ``<project>/<seat>`` slash convention; a
    ``<project>-<suffix>`` hyphen name sits OUTSIDE its own project namespace, so a
    reply addressed to it never reaches the project inbox. The ``-rx``/``-keeper``
    hyphen suffixes are for connection/presence names, never a send identity.
    """
    if send_name == project or send_name.startswith(f"{project}/"):
        return Diagnosis(
            check="send-identity",
            status="pass",
            detail=f"send name {send_name!r} is project-routable",
        )
    if send_name.startswith(f"{project}-"):
        return Diagnosis(
            check="send-identity",
            status="warn",
            detail=(
                f"send name {send_name!r} is a hyphen child of project {project!r}, so it "
                "sits outside the project namespace and replies to it miss the project inbox"
            ),
            remedy=f"send as the bare project {project!r} or a slash seat {project}/<seat>",
        )
    return Diagnosis(
        check="send-identity",
        status="pass",
        detail=f"send name {send_name!r} is unrelated to project {project!r}",
    )


def check_exposure(uri: str, token: str | None) -> Diagnosis:
    """Warn when the hub URI points off loopback without a token.

    An off-loopback hub is reachable from the network; the hub itself refuses to
    bind such an address unauthenticated, so a client pointed there without a
    token would also fail to connect.
    """
    parts = split_url(uri)
    if parts is None:
        return Diagnosis(
            check="exposure",
            status="fail",
            detail=f"hub URI {uri!r} has an invalid host or port",
            remedy="give the hub's address as ws://HOST:PORT or wss://HOST:PORT",
        )
    host = parts.hostname or ""
    if is_loopback_host(host):
        return Diagnosis(
            check="exposure",
            status="pass",
            detail=f"hub URI {uri!r} is loopback-only",
        )
    if token:
        return Diagnosis(
            check="exposure",
            status="pass",
            detail=f"hub URI {uri!r} is off loopback but a token is set",
        )
    return Diagnosis(
        check="exposure",
        status="warn",
        detail=f"hub URI {uri!r} is off loopback with no token",
        remedy="set --token (the hub refuses to bind an unauthenticated off-loopback host)",
    )


def check_disk_space(
    path: str | PathLike[str],
    *,
    total_bytes: int,
    free_bytes: int,
    warn_used_percent: float,
    warn_free_mib: int,
) -> Diagnosis:
    """Report local filesystem pressure for the path Synapse should monitor.

    Parameters
    ----------
    path : str | PathLike[str]
        Filesystem path whose containing mount was measured.
    total_bytes : int
        Total bytes available on the containing filesystem.
    free_bytes : int
        Free bytes available on the containing filesystem.
    warn_used_percent : float
        Warn when used space is greater than or equal to this percentage.
    warn_free_mib : int
        Warn when free space is below this many MiB.

    Returns
    -------
    Diagnosis
        A pass, or a warning when pressure is high or cannot be computed.
    """
    free_mib = free_bytes / (1024 * 1024)
    if total_bytes <= 0:
        return Diagnosis(
            check="disk",
            status="warn",
            detail=f"could not compute filesystem pressure for {str(path)!r}",
            remedy="verify the path exists and re-run `synapse doctor --disk-path <path>`",
        )
    used_percent = 100.0 * (1.0 - (free_bytes / total_bytes))
    detail = f"{str(path)!r} has {free_mib:.1f} MiB free ({used_percent:.1f}% used)"
    if used_percent >= warn_used_percent or free_mib < warn_free_mib:
        return Diagnosis(
            check="disk",
            status="warn",
            detail=detail,
            remedy=(
                "move build trees, caches, logs, or virtualenvs off the pressured "
                "filesystem before long-running Synapse sessions"
            ),
        )
    return Diagnosis(check="disk", status="pass", detail=detail)


def check_reachable(reachable: bool, uri: str) -> Diagnosis:
    """Report whether the hub answered a roster query."""
    if reachable:
        return Diagnosis(check="hub", status="pass", detail=f"hub at {uri} answered")
    return Diagnosis(
        check="hub",
        status="fail",
        detail=f"hub at {uri} did not answer",
        remedy="start it with `synapse hub`, or point --uri at a running hub",
    )


def check_waiter(roster: list[str] | None, waiter_name: str) -> Diagnosis:
    """Report whether this identity's ``-rx`` waiter is live on the bus.

    Presence (reachable) and a live waiter (promptly woken) are different: an
    agent whose ``-rx`` waiter is absent from the roster stays reachable yet is
    never woken — it goes dark — so a missing waiter is a warning, not a pass.
    """
    if roster is None:
        return Diagnosis(
            check="waiter",
            status="warn",
            detail="could not check the waiter — the hub is unreachable",
            remedy="bring the hub up, then re-run",
        )
    owner = waiter_owner(waiter_name)
    live_waiter = next(
        (candidate for candidate in (waiter_name, pane_waiter_name(owner)) if candidate in roster),
        None,
    )
    if live_waiter is not None:
        return Diagnosis(
            check="waiter",
            status="pass",
            detail=f"waiter {terminal_text(live_waiter)!r} is live on the bus",
        )
    return Diagnosis(
        check="waiter",
        status="warn",
        detail=(
            f"no waiter {terminal_text(waiter_name)!r} on the bus — directed messages "
            "will not wake you"
        ),
        remedy=(
            "arm one in the background: synapse wait "
            f"{shell_long_option('--name', waiter_name)} "
            f"{shell_long_option('--for', owner)} --directed-only"
        ),
    )


def _mcp_server_importable() -> bool:
    """Return whether the installed MCP SDK provides the server class ``synapse mcp`` uses."""
    import importlib

    from synapse_channel.mcp.registration import MCP_SERVER_MODULE

    try:
        importlib.import_module(MCP_SERVER_MODULE)
    except ImportError:
        return False
    return True


def _record_posture(
    findings: list[str],
    remedies: list[str],
    status: DoctorStatus,
    finding: str,
    remedy: str | None,
    proposed: DoctorStatus,
) -> DoctorStatus:
    """Append one finding and keep the more severe verdict."""
    findings.append(finding)
    if remedy:
        remedies.append(remedy)
    if proposed == "fail" or status == "fail":
        return "fail"
    if proposed == "warn" or status == "warn":
        return "warn"
    return "pass"


def _mcp_extra_finding(available: bool, hint: str) -> tuple[str, str | None, DoctorStatus]:
    """Describe whether the optional MCP server package can be imported."""
    if available:
        return "mcp extra importable", None, "pass"
    return "mcp extra not installed", hint, "warn"


def _claim_tool_finding(
    tools: Collection[str], required: Collection[str]
) -> tuple[str, str | None, DoctorStatus]:
    """Describe whether the registered MCP tools include the claim set."""
    missing = sorted(set(required) - set(tools))
    if missing:
        return (
            f"claim tools missing from inventory: {', '.join(missing)}",
            "rebuild/update synapse-channel so registration exports claim tools",
            "fail",
        )
    return (
        "claim tools registered: " + ", ".join(sorted(required)),
        None,
        "pass",
    )


def _resolved_git_toplevel(cwd: Path | None, git_toplevel: str | None) -> str:
    """Return an injected worktree root, or the root git reports from cwd."""
    if git_toplevel is not None:
        return git_toplevel
    from synapse_channel.core import process_launch

    root = Path.cwd() if cwd is None else Path(cwd)
    try:
        proc = process_launch.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=root,
            stdout=process_launch.PIPE,
            stderr=process_launch.PIPE,
            text=True,
            timeout=_GIT_TOPLEVEL_TIMEOUT_SECONDS,
        )
    except (OSError, process_launch.TimeoutExpired):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _git_worktree_finding(toplevel: str) -> tuple[str, str | None, DoctorStatus]:
    """Describe whether a git worktree root is available for MCP claim tools."""
    if toplevel:
        return f"git worktree resolvable ({toplevel})", None, "pass"
    return (
        "git worktree not resolvable from cwd",
        "run doctor from a git checkout before using MCP git-claim tools",
        "warn",
    )


def _hub_token_finding(
    token: str | None, token_file: str | PathLike[str] | None
) -> tuple[str, str | None, DoctorStatus]:
    """Describe whether the hub token arrives on argv or in a file."""
    if bool(token) and not bool(token_file):
        return (
            "hub token present on argv (process-visible)",
            "prefer --token-file with mode 0600; avoid --token SECRET",
            "warn",
        )
    if bool(token_file):
        return "hub token via token-file (preferred)", None, "pass"
    return "no hub token configured (ok for open loopback)", None, "pass"


def _assemble_mcp_posture(
    *,
    cwd: Path | None,
    token: str | None,
    token_file: str | PathLike[str] | None,
    git_toplevel: str | None,
    mcp_extra_available: bool | None,
) -> tuple[list[str], list[str], DoctorStatus]:
    """Collect the MCP findings in verdict order: extra, tools, worktree, token."""
    from synapse_channel.mcp.registration import (
        MCP_EXTRA_HINT,
        REQUIRED_MCP_CLAIM_TOOLS,
        registered_mcp_tool_names,
    )

    findings: list[str] = []
    remedies: list[str] = []
    available = _mcp_server_importable() if mcp_extra_available is None else mcp_extra_available
    status = _record_posture(
        findings, remedies, "pass", *_mcp_extra_finding(available, MCP_EXTRA_HINT)
    )
    status = _record_posture(
        findings,
        remedies,
        status,
        *_claim_tool_finding(registered_mcp_tool_names(), REQUIRED_MCP_CLAIM_TOOLS),
    )
    status = _record_posture(
        findings,
        remedies,
        status,
        *_git_worktree_finding(_resolved_git_toplevel(cwd, git_toplevel)),
    )
    status = _record_posture(findings, remedies, status, *_hub_token_finding(token, token_file))
    return findings, remedies, status


def check_mcp_posture(
    *,
    cwd: Path | None = None,
    token: str | None = None,
    token_file: str | PathLike[str] | None = None,
    git_toplevel: str | None = None,
    mcp_extra_available: bool | None = None,
) -> Diagnosis:
    """Report MCP security posture for operators.

    Parameters
    ----------
    cwd : Path | None, default=None
        Working directory used to resolve a Git worktree (defaults to process cwd).
    token : str | None, default=None
        Inline hub token from argv (discouraged).
    token_file : str | PathLike[str] | None, default=None
        Owner-only token file path preferred over argv.
    git_toplevel : str | None, default=None
        Injected ``git rev-parse --show-toplevel`` result for tests.
    mcp_extra_available : bool | None, default=None
        Injected MCP SDK availability; when ``None``, probe the optional import.

    Returns
    -------
    Diagnosis
        The posture findings and their remedies.
    """
    findings, remedies, status = _assemble_mcp_posture(
        cwd=cwd,
        token=token,
        token_file=token_file,
        git_toplevel=git_toplevel,
        mcp_extra_available=mcp_extra_available,
    )
    return Diagnosis(
        check="mcp_posture",
        status=status,
        detail="; ".join(findings),
        remedy="; ".join(remedies),
    )


def check_a2a_origin_policy(*, allow_origins: tuple[str, ...] = ()) -> Diagnosis:
    """Report the effective A2A Origin/Host browser-boundary policy.

    Host authority is always enforced. Opaque ``null`` and every other present
    Origin are denied unless an exact allow-list entry is supplied.
    """
    from synapse_channel.a2a_http_protocol import describe_a2a_origin_policy

    try:
        policy = describe_a2a_origin_policy(allow_origins=allow_origins)
    except ValueError as exc:
        return Diagnosis(
            check="a2a_origin_policy",
            status="fail",
            detail=f"invalid --a2a-allow-origin value: {exc}",
            remedy="pass exact HTTP(S) origins such as https://ide.example (no opaque null)",
        )
    enabled = bool(policy["allow_list_enabled"])
    raw_origins = policy["allow_origins"]
    origins: list[str] = (
        [str(item) for item in raw_origins] if isinstance(raw_origins, list) else []
    )
    origin_text = ", ".join(origins) if origins else "(none)"
    detail = (
        "opaque null origins rejected; "
        f"allow-list {'ON' if enabled else 'OFF (default deny)'}; "
        f"origins=[{origin_text}]; "
        "Host authority binding always enforced"
    )
    if enabled:
        return Diagnosis(
            check="a2a_origin_policy",
            status="pass",
            detail=detail,
            remedy="mirror these origins on synapse a2a-serve --allow-origin …",
        )
    return Diagnosis(
        check="a2a_origin_policy",
        status="pass",
        detail=detail,
        remedy=(
            "origin-less clients remain allowed through exact Host; for a browser UI, "
            "pass --a2a-allow-origin and a2a-serve --allow-origin for each concrete origin"
        ),
    )


def check_a2a_webhook_redirect_policy() -> Diagnosis:
    """Report the fixed A2A webhook redirect credential-custody policy."""
    from synapse_channel.safe_webhook_transport import describe_webhook_redirect_policy

    policy = describe_webhook_redirect_policy()
    raw_statuses = policy["authenticated_statuses"]
    statuses = (
        "/".join(str(item) for item in raw_statuses) if isinstance(raw_statuses, list) else ""
    )
    return Diagnosis(
        check="a2a_webhook_redirect_policy",
        status="warn",
        detail=(
            f"HTTPS downgrade {policy['https_downgrade']}; sensitive headers stay on "
            f"{policy['authenticated_origin']} origin and require {statuses}; "
            f"redirect limit={policy['max_redirects']}"
        ),
        remedy=(
            "configure authenticated webhook URLs with HTTPS; initial plaintext "
            "credential transport is a separate residual policy"
        ),
    )


def check_a2a_bind_posture(
    *,
    host: str = "127.0.0.1",
    bearer_auth: bool = False,
    tls_active: bool = False,
    insecure_off_loopback: bool = False,
    endpoint_url: str | None = None,
) -> Diagnosis:
    """Report the A2A bind exposure matrix (hub bind posture + native TLS).

    Mirrors :func:`synapse_channel.a2a_bind_exposure.a2a_bind_problems` so
    operators can diagnose a planned ``a2a-serve`` posture without starting the
    bridge. Optional ``endpoint_url`` adds Agent Card scheme consistency
    advisories from :func:`~synapse_channel.a2a_bind_exposure.a2a_endpoint_scheme_warnings`.
    """
    from synapse_channel.a2a_bind_exposure import (
        a2a_bind_problems,
        a2a_endpoint_scheme_warnings,
    )

    problems = a2a_bind_problems(
        host,
        bearer_auth=bearer_auth,
        tls_active=tls_active,
    )
    scheme_notes = (
        a2a_endpoint_scheme_warnings(endpoint_url, tls_active=tls_active) if endpoint_url else []
    )
    posture = (
        f"host={host!r}; bearer_auth={bearer_auth}; "
        f"tls_active={tls_active}; insecure_off_loopback={insecure_off_loopback}"
    )
    if problems and not insecure_off_loopback:
        detail = f"{posture}; refuse: {'; '.join(problems)}"
        if scheme_notes:
            detail = f"{detail}; scheme: {'; '.join(scheme_notes)}"
        return Diagnosis(
            check="a2a_bind_posture",
            status="fail",
            detail=detail,
            remedy=(
                "bind loopback, enable --bearer-auth with --tls-certfile/"
                "--tls-keyfile off loopback, or pass --insecure-off-loopback only "
                "on a trusted private network"
            ),
        )
    if problems and insecure_off_loopback:
        detail = f"{posture}; override: {'; '.join(problems)}"
        if scheme_notes:
            detail = f"{detail}; scheme: {'; '.join(scheme_notes)}"
        return Diagnosis(
            check="a2a_bind_posture",
            status="warn",
            detail=detail,
            remedy=(
                "prefer native TLS or loopback; --insecure-off-loopback accepts "
                "cleartext residual risk"
            ),
        )
    if scheme_notes:
        return Diagnosis(
            check="a2a_bind_posture",
            status="warn",
            detail=f"{posture}; scheme: {'; '.join(scheme_notes)}",
            remedy=(
                "align --endpoint-url scheme with native TLS or the reverse-proxy termination model"
            ),
        )
    return Diagnosis(
        check="a2a_bind_posture",
        status="pass",
        detail=f"{posture}; bind matrix clear",
        remedy="mirror this posture on synapse a2a-serve",
    )


def check_multi_seat_posture(
    *,
    roster: list[str] | None,
    token: str | None,
    identity_trust: str | PathLike[str] | None = None,
    role_grants: str | PathLike[str] | None = None,
    force: bool = False,
    rate_limit_enabled: bool | None = None,
) -> Diagnosis:
    """Advise multi-seat trust materials when more than one seat is live.

    A multi-seat fleet (several agents, or several waiters, or ``force=True``)
    should use a connect token and the ``--team-secure`` materials (identity trust
    bundle + role-grant store). Solo loopback remains a pass so everyday single-
    agent use is not noisy. Missing materials are warnings, not failures — the
    operator may still be on open loopback deliberately.

    Flood limits are a separate multi-seat footgun: the hub leaves per-agent and
    per-host rate limiters off unless ``--rate`` / ``--host-rate`` are positive or
    ``--secure`` composes them. Pass ``rate_limit_enabled=False`` when the live
    hub is known to have limiters disabled, ``True`` when they are confirmed on,
    or leave ``None`` when the doctor cannot observe hub flood settings (still
    surfaces an advisory so multi-seat fleets are not silent on the class).
    """
    if roster is None:
        return Diagnosis(
            check="multi-seat",
            status="warn",
            detail="could not assess multi-seat posture — the hub is unreachable",
            remedy="bring the hub up, then re-run (or pass --multi-seat to force the checklist)",
        )
    agents, waiters = split_roster(roster)
    multi = force or len(agents) >= 2 or (len(agents) >= 1 and len(waiters) >= 2)
    if not multi:
        return Diagnosis(
            check="multi-seat",
            status="pass",
            detail=(
                f"single-seat roster ({len(agents)} agent(s), {len(waiters)} waiter(s)); "
                "multi-seat trust checklist skipped"
            ),
            remedy="pass --multi-seat to force the team-secure checklist",
        )
    gaps: list[str] = []
    if not token:
        gaps.append("no connect token")
    trust_path = Path(identity_trust) if identity_trust else None
    roles_path = Path(role_grants) if role_grants else None
    if trust_path is None or not trust_path.is_file():
        gaps.append("identity trust bundle missing")
    if roles_path is None or not roles_path.is_file():
        gaps.append("role-grants store missing")
    if rate_limit_enabled is False:
        gaps.append("flood rate limiters disabled")
    elif rate_limit_enabled is None:
        gaps.append("flood rate limiters not confirmed")
    detail = f"multi-seat roster ({len(agents)} agent(s), {len(waiters)} waiter(s))" + (
        f": {'; '.join(gaps)}" if gaps else ": token + trust + role-grants + rate limits present"
    )
    flood_remedy = (
        "bound multi-seat floods with `synapse hub --secure` (composes per-agent and "
        "per-host rates) or explicit positive `--rate` / `--host-rate` "
        "(limiters stay off when rate is 0)"
    )
    if gaps:
        trust_bits = [g for g in gaps if not g.startswith("flood rate")]
        remedy_parts: list[str] = []
        if trust_bits:
            remedy_parts.append(
                "for multi-seat trust: set --token, enrol keys "
                "(`synapse identity keygen … --trust FILE`), grant roles "
                "(`synapse role grant …`), then start "
                "`synapse hub --team-secure --identity-trust … --role-grants …` "
                "(see docs/team-secure.md and the multi-seat golden path)"
            )
        if any(g.startswith("flood rate") for g in gaps):
            remedy_parts.append(flood_remedy)
        return Diagnosis(
            check="multi-seat",
            status="warn",
            detail=detail,
            remedy="; ".join(remedy_parts),
        )
    return Diagnosis(
        check="multi-seat",
        status="pass",
        detail=detail,
        remedy=(
            "start the hub with --team-secure (and the trust/role paths) if it is "
            "not already; private directed messages require that profile; keep "
            "flood bounds via --secure or explicit --rate/--host-rate"
        ),
    )


def check_sqlcipher_event_store(
    db_path: str | PathLike[str] | None,
    key_file: str | PathLike[str] | None,
) -> Diagnosis:
    """Verify an encrypted hub event store opens with the supplied key file.

    When ``key_file`` is omitted the check is a soft pass — SQLCipher is opt-in.
    When a key file is supplied, the store must open through SQLCipher or the
    check fails closed with a concrete remedy.
    """
    if not key_file:
        return Diagnosis(
            check="sqlcipher-store",
            status="pass",
            detail="SQLCipher key not configured (plaintext or unset --db-key-file)",
            remedy="",
        )
    key_path = Path(key_file).expanduser()
    if not key_path.is_file():
        return Diagnosis(
            check="sqlcipher-store",
            status="fail",
            detail=f"SQLCipher key file missing: {key_path}",
            remedy="synapse encrypt-key generate <path> && chmod 600 <path>",
        )
    if not db_path:
        return Diagnosis(
            check="sqlcipher-store",
            status="fail",
            detail="--db-key-file set without an event-store path",
            remedy="pass --db-path to the hub store (same path as synapse hub --db)",
        )
    store_path = Path(db_path).expanduser()
    if not store_path.is_file():
        return Diagnosis(
            check="sqlcipher-store",
            status="warn",
            detail=f"event store not found yet: {store_path}",
            remedy=(
                "start the hub once with --db and --db-key-file so the encrypted "
                "store is created, then re-run doctor"
            ),
        )
    from synapse_channel.core.persistence_reader import EventLogReader
    from synapse_channel.core.persistence_sqlcipher import (
        SqlCipherKeyError,
        SqlCipherUnavailableError,
    )

    try:
        store = EventLogReader(store_path, key_file=key_path)
    except SqlCipherUnavailableError:
        return Diagnosis(
            check="sqlcipher-store",
            status="fail",
            detail="SQLCipher driver not installed",
            remedy="pip install 'synapse-channel[sqlcipher]'",
        )
    except (SqlCipherKeyError, ValueError, OSError) as exc:
        return Diagnosis(
            check="sqlcipher-store",
            status="fail",
            detail=f"cannot open encrypted event store with key file: {exc}",
            remedy=(
                "confirm --db-path matches hub --db and the key is the current "
                "SQLCipher key (rekey with synapse encrypt-key rekey-sqlcipher if rotated)"
            ),
        )
    encrypted = store.encrypted
    try:
        seq = store.max_seq()
    finally:
        store.close()
    if not encrypted:  # pragma: no cover
        return Diagnosis(
            check="sqlcipher-store",
            status="fail",
            detail=f"{store_path} opened without SQLCipher despite a key file",
            remedy="migrate with synapse encrypt-key migrate-sqlcipher, then use --db-key-file",
        )
    return Diagnosis(
        check="sqlcipher-store",
        status="pass",
        detail=f"SQLCipher event store opens with key file (max_seq={seq})",
        remedy="",
    )


def check_deaf_agents(
    roster: list[str] | None, wake_capabilities: Mapping[str, object] | None = None
) -> Diagnosis:
    """Warn when live agents have no matching ``-rx`` wake waiter on the bus.

    Presence without a waiter is the "online but deaf" failure: directed messages
    land in the feed and never wake the seat. ``-rx`` names are ignored as agents
    (they are waiters themselves), as are presence holders: names that declared
    the wake capability ``passive`` (:func:`presence_holders`), which keep a
    project visible and durable but never represent a wakeable seat. When the hub
    reports no capabilities (``wake_capabilities`` is ``None``), a name ending in
    ``-presence`` is taken as a holder instead, and the detail says so.
    """
    if roster is None:
        return Diagnosis(
            check="deaf-agents",
            status="warn",
            detail="could not check for deaf agents — the hub is unreachable",
            remedy="bring the hub up, then re-run",
        )
    agents, _waiters = split_roster(roster)
    if wake_capabilities is None:
        holders = {agent for agent in agents if agent.endswith("-presence")}
        basis = "; the hub reported no wake capabilities, so -presence names count as presence"
    else:
        holders = set(presence_holders(agents, wake_capabilities))
        basis = ""
    wakeable_agents = [agent for agent in agents if agent not in holders]
    live = set(roster)
    deaf = [
        agent
        for agent in wakeable_agents
        if waiter_name(agent) not in live and pane_waiter_name(agent) not in live
    ]
    if not deaf:
        return Diagnosis(
            check="deaf-agents",
            status="pass",
            detail=(
                "every live agent that is wakeable has a -rx waiter "
                f"({len(wakeable_agents)} agent(s)){basis}"
            ),
        )
    listing = ", ".join(terminal_text(agent) for agent in deaf[:3])
    more = f" and {len(deaf) - 3} more" if len(deaf) > 3 else ""
    sample = deaf[0]
    return Diagnosis(
        check="deaf-agents",
        status="warn",
        detail=f"agents present without a wake waiter: {listing}{more}{basis}",
        remedy=(
            "arm waiters: synapse wait "
            f"{shell_long_option('--name', waiter_name(sample))} "
            f"{shell_long_option('--for', sample)} --directed-only "
            "(repeat per deaf agent)"
        ),
    )


def check_unread_addressees(
    *,
    feed_lines: Sequence[str],
    cursor_names: Collection[str],
    roster: list[str] | None,
) -> Diagnosis:
    """Warn when recent directed traffic addresses a name nobody reads.

    A message addressed to an identity whose inbox no cursor drains and
    whose waiter is not on the bus lands durably in the feed and wakes no
    one — the human ends up relaying, which is the exact failure the bus
    exists to remove. A target counts as read when its project's inbox
    cursor exists (the project-stable inbox covers ``project/...``
    sub-addresses), its own aliased cursor exists, or the name (or its
    ``-rx`` waiter) is live on the roster. Broadcasts and group globs are
    not directed traffic and are ignored.
    """
    targets: dict[str, int] = {}
    for raw in feed_lines:
        line = raw.strip()
        if not line:
            continue
        try:
            record = loads_document(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("ty") != "chat":
            continue
        target = str(record.get("to", "")).strip()
        if not target or target == "all" or "*" in target:
            continue
        targets[target] = targets.get(target, 0) + 1
    cursors = set(cursor_names)
    live = set(roster or [])
    unread: dict[str, int] = {}
    for target, count in targets.items():
        project = target.split("/", 1)[0]
        if project in cursors or target.replace("/", "__") in cursors:
            continue
        if target in live or waiter_name(target) in live or pane_waiter_name(target) in live:
            continue
        unread[target] = count
    if not unread:
        return Diagnosis(
            check="addressees",
            status="pass",
            detail="every directed address in the recent feed has a reader",
        )
    worst = sorted(unread.items(), key=lambda item: (-item[1], item[0]))
    listing = ", ".join(f"{terminal_text(name)} ({count} msg)" for name, count in worst[:3])
    more = f" and {len(worst) - 3} more" if len(worst) > 3 else ""
    return Diagnosis(
        check="addressees",
        status="warn",
        detail=f"directed messages nobody reads: {listing}{more}",
        remedy=(
            f"drain them: syn inbox {shell_long_option('--as', worst[0][0])} (repeat --as per name)"
        ),
    )


def summarise(diagnoses: list[Diagnosis]) -> tuple[int, list[str]]:
    """Format the report lines and return ``(exit_code, lines)``.

    The exit code is ``1`` when any check failed, else ``0`` — warnings flag
    footguns but do not fail the command.
    """
    lines: list[str] = []
    fails = sum(1 for d in diagnoses if d.status == "fail")
    warns = sum(1 for d in diagnoses if d.status == "warn")
    for diagnosis in diagnoses:
        lines.append(f"[{_STATUS_MARK[diagnosis.status]}] {diagnosis.check}: {diagnosis.detail}")
        if diagnosis.remedy:
            lines.append(f"      → {diagnosis.remedy}")
    if fails:
        lines.append(f"synapse doctor: FAILED — {fails} issue(s), {warns} warning(s)")
    elif warns:
        lines.append(f"synapse doctor: {warns} warning(s), no failures")
    else:
        lines.append("synapse doctor: all clear")
    return (1 if fails else 0, lines)
