# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — provider composer classification
"""Classify provider input while keeping terminal transport orchestration small."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from synapse_channel.agent_tmux_types import (
        AgentTmuxConfig,
        CommandRunner,
    )

PROVIDER_IDLE_PATTERNS = {
    "codex": re.compile(r"(?m)^\s*›(?:\s|$)"),
    "claude": re.compile(r"(?m)^\s*❯(?:\s|$)"),
    "kimi": re.compile(r"(?m)^\s*(?:›|❯|>)\s*(?:$|Ask\b|Type\b)"),
    # The live composer is a boxed row (`│ ❯ … │`), not a bare prompt at column 0.
    "grok": re.compile(r"(?m)^[\s│]*[›❯>]\s*(?:$|Ask\b|Type\b|│\s*$)"),
    "gemini": re.compile(
        r"(?im)^\s*(?:›|❯|>)?\s*(?:Type your message|Type a message|Ask Gemini)\b"
    ),
    "opencode": re.compile(r"(?im)^\s*Ask anything\.\.\.\s*(?:\"|$)"),
    # Antigravity CLI draws its composer as a `>` row between two full-width
    # rules; the row is empty when the composer is idle.
    "agy": re.compile(r"(?m)^[ \t]*─{20,}[ \t]*\n>[ \t]*\n[ \t]*─{20,}[ \t]*$"),
}
"""Provider-specific idle composer markers; unknown providers fail closed."""

_COMPOSER_RULE = re.compile(r"(?m)^[ \t]*─{20,}[ \t]*$")
"""A horizontal rule row on an Antigravity CLI screen."""

_CLAUDE_RULE = re.compile(r"(?m)^[ \t]*(?:─{20,}|─{2,} [^\n]*\S ─+)[ \t]*$")
"""A rule row of a ``claude`` screen; the upper one carries the title of a named session."""

_AGY_BUSY_FOOTER = re.compile(r"(?im)^[ \t]*esc to cancel\b")
"""The Antigravity CLI footer while a turn runs or a dialog waits for an answer."""

_UNSAFE_PANE_PATTERN = re.compile(
    r"(?im)(?:"
    r"^\s*(?:›|❯|>|→)?\s*\d+[.)]\s+"
    # `always-approve` is the Grok status token, not a permission chooser.
    r"|\b(?:(?<!always-)approve|approval|allow|deny|permission|confirm|confirmation|trust)\b"
    r"|\b(?:working|thinking|generating|running tool|press .*? to cancel|esc(?: to)? interrupt)\b"
    r")"
)
"""Conservative modal/busy markers that override every idle marker."""

_STATUS_ROW = re.compile(r"(?m)^(?![ \t]*(?:\d+[.)]|[·✢✳✶✻✽]))(?![^\n]*\w\?)[^\n]*[·│|][^\n]*$")
"""A footer row of separate fields, which is no question, no choice and no spinner."""

_FOOTER_KEYS = re.compile(r"(?i)\bpress .*? to cancel\b|\besc(?: to)? interrupt\b")
"""The keys a footer offers only while a turn runs or a question waits."""


def _footer_markers(footer: str) -> str:
    """Return the footer with every status row reduced to its key hints.

    A status row shows names that a user chose: a folder, a branch, the title of
    the session. A word such as ``allow`` in one of them says nothing about the
    pane. Rows of any other form are kept whole for the modal checks.
    """
    return _STATUS_ROW.sub(lambda row: " ".join(_FOOTER_KEYS.findall(row[0])), footer)


_CODEX_UPDATE_MODAL_PATTERN = re.compile(
    r"(?is)Update available!\s*\S+\s*->\s*\S+.*Skip until next version.*"
    r"Press enter to continue"
)
"""Exact Codex update chooser that blocks the interactive composer."""

_CODEX_PROMPT_ROW = re.compile(r"(?m)^[ \t]*›(?:[ \t]|$)")
"""The marker of the ``codex`` composer, of an earlier user turn or of a chosen answer."""

_CODEX_BUSY_ROW = re.compile(r"(?m)\(\d[^()\n]*\bto interrupt\)|^[ \t]*![ \t]+Approval needed in\b")
"""Rows above the composer while a turn runs, or while another thread asks a question."""

_CODEX_FOOTER = re.compile(r"·|\bshortcuts\b|\bcontext\b")
"""Marks the footer, which one blank row separates from the composer."""

_CODEX_EMPTY_COMPOSER = frozenset(
    {
        "",
        "Ask Codex to do anything",
        "Ask a follow-up question",
        # Releases before the two texts above drew one of these at random.
        "Explain this codebase",
        "Summarize recent commits",
        "Implement {feature}",
        "Find and fix a bug in @filename",
        "Write tests for @filename",
        "Improve documentation in @filename",
        "Run /review on my current changes",
        "Use /skills to list available skills",
    }
)
"""What an empty ``codex`` composer shows; any other text is a draft."""


_CLAUDE_FINISHED = re.compile(r"(?m)^✻ \w+ for (?:\d+[hms] )*\d+[hms](?: · done .*)?$")
_CLAUDE_MODE = re.compile(r"(?m)(·[ \t]+)thinking(?=[ \t]*[│|][ \t]*v\d+\.\d+\.\d+\b)")
_CLAUDE_CREDIT_TIP = re.compile(
    r"(?m)^[ \t]*/usage-credits to finish what you[’']re working on\.[ \t]*$"
)
_CLAUDE_SPINNER = re.compile(r"(?m)^[ \t]*[·✢✳✶✻✽].*(?:…|\.\.\.)")


def _claude_live_region(screen: str) -> tuple[str, str | None]:
    """Return safety context and composer text, keeping incomplete boxes closed.

    A running turn can show an empty box with a spinner above it. Only a
    completed turn delimits history. The versioned mode label is inert only
    below the lower rule. Of the footer's status rows only the key hints count;
    its other rows stay for the modal checks.
    """
    rules = list(_CLAUDE_RULE.finditer(screen))
    if not rules:
        # A screen without a box: the prompt is the last line, below any earlier output.
        plain = screen.strip().removesuffix("? for shortcuts").strip()
        last = plain.rsplit("\n", 1)[-1].strip()
        return screen, last[1:].strip() if re.match(r"❯(?:\s|$)", last) else None
    if len(rules) < 2:
        return screen, None
    upper, lower = rules[-2:]
    box = screen[upper.end() : lower.start()].strip()
    footer = screen[lower.end() :]
    if not re.match(r"❯(?:\s|$)", box) or "❯" in footer:
        return screen, None
    history = screen[: upper.start()]
    ends = list(_CLAUDE_FINISHED.finditer(history))
    start = ends[-1].end() if ends else 0
    # The quota notice uses "working" in a suggestion above the box.
    context = _CLAUDE_CREDIT_TIP.sub("", history[start:])
    markers = _footer_markers(_CLAUDE_MODE.sub(r"\1", footer))
    return f"{context}\n{box}\n{markers}", box[1:].strip()


def _codex_live_region(screen: str) -> tuple[str, str | None]:
    """Return what a ``codex`` pane shows now and the text of its composer.

    The client keeps earlier turns above the composer, separated by a blank row. A
    question takes the composer's place and marks one answer with the same
    ``›``, so the rows that touch the marked row belong to it. Of the footer's
    status rows only the key hints count. Without a marked row the whole screen
    is read and there is no composer text.
    """
    prompts = list(_CODEX_PROMPT_ROW.finditer(screen))
    if not prompts:
        return screen, None
    row = prompts[-1]
    below = screen[row.end() :].rstrip()
    blocks = re.split(r"\n[ \t]*\n", below)
    if len(blocks) > 1 and _CODEX_FOOTER.search(blocks[-1]):
        footer = blocks.pop()
        below = below.removesuffix(footer) + _footer_markers(footer)
    blank_rows = list(re.finditer(r"(?m)^[ \t]*\n", screen[: row.start()]))
    start = blank_rows[-1].end() if blank_rows else 0
    return screen[start : row.end()] + below, " ".join(" ".join(blocks).split())


def _codex_pane_state(screen: str) -> str:
    """Classify a ``codex`` pane from its composer, the busy row above it and the footer."""
    if _CODEX_UPDATE_MODAL_PATTERN.search(screen):
        return "update-required"
    live, composer = _codex_live_region(screen)
    if _CODEX_BUSY_ROW.search(screen) or _UNSAFE_PANE_PATTERN.search(live):
        return "blocked"
    return "idle" if composer in _CODEX_EMPTY_COMPOSER else "unknown"


def _agy_live_region(screen: str) -> str | None:
    """Return the Antigravity CLI's current composer and footer, or None.

    ``agy`` keeps its composer as a ``>`` row between two full-width rules
    above one footer row, and leaves every earlier turn, thought summary and
    tip above them. A thought summary may say "thinking" or "approve", so only
    the screen from the upper composer rule down says what the pane is doing.
    A permission dialog replaces the composer and its busy footer stays; the
    region from the second-last rule then holds the dialog and that footer.
    """
    rules = list(_COMPOSER_RULE.finditer(screen))
    if not rules:
        return None
    return screen[rules[-2 if len(rules) > 1 else -1].start() :]


_GROK_TURN_END = re.compile(r"(?m)^[ \t]*Worked for \d[^\n]*$")
"""The line Grok prints when it finishes a turn, such as ``Worked for 12m9s``."""

_GROK_BUSY_FOOTER = re.compile(r"Ctrl\+c:cancel|Enter:send now|Ctrl\+;:queue")
"""Footer keys Grok shows only while a turn runs: Enter then sends at once or queues."""

_GROK_PROMPT_LINE = re.compile(r"(?m)^[ \t│]*[›❯>].*$")
"""Any prompt-prefixed row on a Grok screen, either a user turn or the live composer."""


def _grok_live_region(screen: str) -> str:
    """Return the part of a Grok pane after its last finished turn.

    Grok ends each turn with a ``Worked for <time>`` line and keeps every
    earlier answer above it. An answer may hold a numbered line or the word
    "approve", which would read as a chooser or a busy marker. A busy spinner,
    a modal chooser and a new turn's output all come after the last finished
    turn, so only that part says what the pane does now. Without such a line
    the whole screen is read, as before.
    """
    ends = list(_GROK_TURN_END.finditer(screen))
    return screen[ends[-1].start() :] if ends else screen


def _agy_pane_state(screen: str) -> str:
    """Classify an Antigravity CLI pane from its composer and footer only."""
    region = _agy_live_region(screen)
    if region is None:
        return "unknown"
    if _UNSAFE_PANE_PATTERN.search(region) or _AGY_BUSY_FOOTER.search(region):
        return "blocked"
    if PROVIDER_IDLE_PATTERNS["agy"].search(region):
        return "idle"
    return "unknown"


def _agy_composer_holds_only(screen: str, required_text: str) -> bool:
    """Return whether the Antigravity CLI composer row holds exactly the staged hint.

    The hint counts only as the whole content of the ``>`` row between the two
    composer rules. The same fixed hint left in an earlier turn above them, or
    an owner's draft in the composer, never counts.
    """
    region = _agy_live_region(screen)
    if region is None:
        return False
    match = _rendered_text_match(region, required_text)
    if match is None:
        return False
    return (
        re.fullmatch(r"[ \t]*─{20,}[ \t]*\n>[ \t]*", region[: match.start()]) is not None
        and re.match(r"[ \t]*\n[ \t]*─{20,}[ \t]*(?:\n|$)", region[match.end() :]) is not None
    )


def pane_state(provider: str, screen: str) -> str:
    """Return the existing provider pane's operational wake state.

    Parameters
    ----------
    provider : str
        Supported terminal provider whose composer markers are used.
    screen : str
        Current visible terminal capture, retained only by the caller.

    Returns
    -------
    str
        ``update-required``, ``blocked``, ``idle`` or ``unknown``. Busy or
        modal markers take precedence over an idle marker. An Antigravity CLI
        pane is read from its composer and footer only, and a Grok pane only
        after its last finished turn; Grok's running-turn footer (cancel, send
        now, queue) is busy. A ``codex`` pane is read from its composer, the
        rows that touch it, the footer and its running-turn row.

    Raises
    ------
    KeyError
        An unsupported provider reaches idle-marker lookup.
    """
    if provider == "codex":
        return _codex_pane_state(screen)
    if provider == "claude":
        live, composer = _claude_live_region(screen)
        if _UNSAFE_PANE_PATTERN.search(live) or _CLAUDE_SPINNER.search(live):
            return "blocked"
        return "idle" if composer == "" else "unknown"
    if provider == "agy":
        return _agy_pane_state(screen)
    if provider == "grok":
        screen = _grok_live_region(screen)
        # The spinner line comes and goes during a turn; the footer stays.
        if _GROK_BUSY_FOOTER.search(screen):
            return "blocked"
    if _UNSAFE_PANE_PATTERN.search(screen):
        return "blocked"
    if PROVIDER_IDLE_PATTERNS[provider].search(screen):
        return "idle"
    return "unknown"


def _rendered_text_match(screen: str, required_text: str) -> re.Match[str] | None:
    """Return the last match of terminal-rendered text, tolerant of wrapping.

    Words may be separated by any whitespace and by the box edges (``│``) that a
    boxed composer draws where it wraps a long line onto its next row.
    """
    pattern = r"[\s│]+".join(re.escape(token) for token in required_text.split())
    matches = list(re.finditer(pattern, screen))
    return matches[-1] if matches else None


def _contains_rendered_text(screen: str, required_text: str) -> bool:
    """Return whether terminal wrapping preserved the complete required text."""
    return _rendered_text_match(screen, required_text) is not None


def _grok_composer_holds_only(screen: str, required_text: str) -> bool:
    """Return whether the live Grok composer holds exactly the staged hint.

    Only the live region (after the last ``Worked for`` turn end) is read, so
    an earlier finished wake in the scrollback never counts as a staged hint.
    Even without a finished-turn boundary, an earlier wake can still be on the
    screen as a past turn while the owner types a draft in the composer.
    Sending Enter then would submit that draft. The hint therefore counts only
    when the prompt marker is all that precedes it on its row, only the box
    edge follows it on its last row, and no prompt row follows below. The box
    wraps the long hint over several rows; any composer row below the hint and
    above the box's bottom edge (``╰``) must be empty, so a draft typed on a
    new composer row is never submitted with the hint.
    """
    live = _grok_live_region(screen)
    match = _rendered_text_match(live, required_text)
    if match is None:
        return False
    line_prefix = live[: match.start()].rsplit("\n", 1)[-1]
    row_tail, _newline, below = live[match.end() :].partition("\n")
    rows = below.split("\n")
    bottom = next((index for index, row in enumerate(rows) if row.lstrip().startswith("╰")), 0)
    return (
        re.fullmatch(r"[ \t│]*(?:›|❯|>)[ \t]*", line_prefix) is not None
        and re.fullmatch(r"[ \t│]*", row_tail) is not None
        and re.search(r"(?m)^[ \t│]*[›❯>]", below) is None
        and all(re.fullmatch(r"[ \t│]*", row) is not None for row in rows[:bottom])
    )


def _staged_composer_holds_only(provider: str, screen: str, required_text: str) -> bool:
    """Return whether a pane without its idle marker holds exactly the staged hint.

    Five profiles lose their idle marker once the fixed hint is pasted, so
    Enter would never be sent and the hint would stay queued. Their pasted
    hint itself is checked instead:

    - OpenCode mini removes its empty-composer placeholder. Only the complete
      hint immediately followed by the composer footer counts; arbitrary
      typed text is never an idle marker.
    - Grok's idle marker matches only an empty composer, including the boxed
      row the live pane draws. The hint counts only as that row's whole content.
    - Claude requires the entire live input to match the staged hint.
    - ``codex`` requires the same of its composer.
    - Antigravity CLI's idle marker is an empty composer row. The hint counts
      only as that row's whole content.

    A busy or modal pane never reaches this check. Every other profile keeps
    its idle marker after a paste and is never admitted here.
    """
    if provider == "opencode":
        match = _rendered_text_match(screen, required_text)
        return match is not None and (
            re.fullmatch(r"\s*(?:BUILD|PLAN)\b[^\n]*\bctrl\+p cmd\s*", screen[match.end() :])
            is not None
        )
    if provider in ("claude", "codex"):
        read = _claude_live_region if provider == "claude" else _codex_live_region
        _, composer = read(screen)
        return composer is not None and composer.split() == required_text.split()
    if provider == "grok":
        return _grok_composer_holds_only(screen, required_text)
    if provider == "agy":
        return _agy_composer_holds_only(screen, required_text)
    return False


def screen_is_safe_for_submit(
    provider: str,
    screen: str,
    *,
    required_text: str | None = None,
) -> tuple[bool, str]:
    """Classify current terminal text before accepting a managed wake.

    Parameters
    ----------
    provider : str
        Supported terminal provider whose composer markers are used.
    screen : str
        Current visible terminal capture; never included in the reason.
    required_text : str | None, default=None
        Complete previously staged hint to verify through terminal wrapping.

    Returns
    -------
    tuple[bool, str]
        Existing readiness verdict and payload-free explanation. This is a
        screen observation, not proof that a provider executed a model turn.

    Raises
    ------
    KeyError
        An unsupported provider reaches idle-marker lookup.
    """
    state = pane_state(provider, screen)
    if state == "update-required":
        return False, f"{provider} update chooser blocks the managed composer"
    if state == "blocked":
        return False, f"{provider} pane is busy, modal, or ambiguous"
    if state != "idle":
        if required_text is not None and _staged_composer_holds_only(
            provider, screen, required_text
        ):
            return True, f"{provider} staged composer verified"
        return False, f"{provider} idle composer marker is absent"
    # The idle composer of these four is empty, so a staged hint there was not
    # accepted, even when an earlier turn above it shows the same hint.
    if required_text is not None and (
        provider in ("agy", "claude", "codex", "grok")
        or not _contains_rendered_text(screen, required_text)
    ):
        return False, "wake prompt was not accepted by the idle composer"
    return True, f"{provider} idle composer verified"


def _grok_user_turn_above_empty_composer(live: str, prompt: str) -> bool:
    """Return whether ``live`` shows ``prompt`` as a user turn above an empty composer."""
    prompt_lines = list(_GROK_PROMPT_LINE.finditer(live))
    if not prompt_lines:
        return False
    composer_line = prompt_lines[-1]
    if PROVIDER_IDLE_PATTERNS["grok"].match(composer_line.group(0)) is None:
        return False
    above = live[: composer_line.start()]
    match = _rendered_text_match(above, prompt)
    if match is None or "│" in match.group(0):
        return False
    line_prefix = above[: match.start()].rsplit("\n", 1)[-1]
    return re.fullmatch(r"[ \t]*(?:›|❯|>)[ \t]*", line_prefix) is not None


def _grok_wake_was_consumed(screen: str, prompt: str) -> bool:
    """Settle a Grok wake only when a turn has visibly started.

    A Grok wake is never settled while the fixed hint still sits in the
    composer, nor by an empty composer alone. Only the running-turn footer in
    the live region (after the last finished turn) or the hint rendered as a
    non-boxed user turn above an empty composer settles the attempt.
    """
    if _grok_composer_holds_only(screen, prompt):
        return False
    live = _grok_live_region(screen)
    if _GROK_BUSY_FOOTER.search(live) is not None:
        return True
    return _grok_user_turn_above_empty_composer(live, prompt)


def staged_wake_was_consumed(
    provider: str,
    screen: str,
    prompt: str,
) -> bool:
    """Classify the terminal observation of a previously staged hint.

    A disappeared hint cannot safely be replayed. A visible hint is settled
    only by a later idle composer or the existing native streaming markers.
    Grok settles a staged wake only when a turn has visibly started in the
    live region (after the last finished turn): either the running-turn footer
    is shown with the composer no longer holding the hint, or the hint is
    rendered as a user turn above an empty composer.
    This preserves the legacy observation contract; it is not model receipt
    or completion acknowledgement.

    Parameters
    ----------
    provider : str
        Supported terminal provider whose idle marker is used.
    screen : str
        Current visible terminal capture, retained only by the caller.
    prompt : str
        Fixed routing hint that the caller previously staged.

    Returns
    -------
    bool
        Whether existing terminal observations settle the staged attempt.

    Raises
    ------
    KeyError
        An unsupported provider reaches idle-marker lookup.
    """
    if provider == "grok":
        return _grok_wake_was_consumed(screen, prompt)
    prompt_match = _rendered_text_match(screen, prompt)
    if prompt_match is None:
        return True
    if provider == "opencode":
        # Mini renders a submitted user turn with › and an interrupt footer
        # while streaming. The staged input has neither that turn prefix nor
        # the busy footer. Require both; busy text alone remains insufficient.
        prefix = screen[: prompt_match.start()].rsplit("\n", 1)[-1].strip()
        if prefix == "›" and re.search(
            r"(?m)^\s*(?:BUILD|PLAN)\b[^\n]*\besc interrupt\b[^\n]*\bctrl\+p cmd\s*$",
            screen[prompt_match.end() :],
        ):
            return True
    return PROVIDER_IDLE_PATTERNS[provider].search(screen, prompt_match.end()) is not None


def bound_screen_safety(
    config: AgentTmuxConfig,
    provider: str,
    screen: str,
    *,
    runner: CommandRunner,
    required_text: str | None = None,
) -> tuple[bool, str]:
    """Use the opted-in native input proof, retaining every legacy provider guard.

    Parameters
    ----------
    config : AgentTmuxConfig
        Terminal configuration selecting native or legacy input verification.
    provider : str
        Detected provider name.
    screen : str
        Current bounded pane capture.
    runner : CommandRunner
        Bound process runner used for native editor probes.
    required_text : str | None, default=None
        Exact staged hint to verify; None requires empty native input.

    Returns
    -------
    tuple[bool, str]
        Admission result and caller-safe reason. A matching staged hint also
        records its verification for later recovery.
    """
    if not config.opencode_editor_readback:
        return screen_is_safe_for_submit(provider, screen, required_text=required_text)
    if provider != "opencode":
        return False, "native input readback requires an OpenCode pane"
    from synapse_channel.opencode_composer_probe import inspect_editor_composer

    try:
        snapshot = inspect_editor_composer(config, screen, runner=runner)
    except (OSError, ValueError):
        return False, "native OpenCode input readback is unavailable"
    if not snapshot.matches(required_text):
        return False, "native OpenCode input contains another draft"
    if required_text is not None:
        from synapse_channel.opencode_composer_probe import set_stage_verified

        set_stage_verified(config, True)
    return True, "native OpenCode input verified"


def bound_staged_wake_was_consumed(
    config: AgentTmuxConfig,
    provider: str,
    screen: str,
    prompt: str,
    *,
    runner: CommandRunner,
) -> bool:
    """Settle a native paste only after its actual staged input was verified.

    Parameters
    ----------
    config : AgentTmuxConfig
        Terminal and persistent staged-wake configuration.
    provider : str
        Detected provider name.
    screen : str
        Current bounded pane capture.
    prompt : str
        Complete fixed wake hint previously staged.
    runner : CommandRunner
        Bound native process runner when the profile requires readback.

    Returns
    -------
    bool
        Whether terminal observations or an empty native readback show the
        previously verified hint was consumed. This is not model completion.
    """
    if not config.opencode_editor_readback:
        return staged_wake_was_consumed(provider, screen, prompt)
    from synapse_channel.opencode_composer_probe import (
        inspect_editor_composer,
        profile_is_bound,
        stage_is_verified,
    )

    if not stage_is_verified(config) or not profile_is_bound(config, runner):
        return False
    if staged_wake_was_consumed(provider, screen, prompt):
        return True
    try:
        return inspect_editor_composer(config, screen, runner=runner).matches(None)
    except (OSError, ValueError):
        return False


def bound_pane_state(
    config: AgentTmuxConfig,
    provider: str,
    screen: str,
    *,
    runner: CommandRunner,
) -> str:
    """Describe readiness without invoking any native editor during status.

    Parameters
    ----------
    config : AgentTmuxConfig
        Terminal configuration selecting the input verification profile.
    provider : str
        Detected provider name.
    screen : str
        Current bounded pane capture.
    runner : CommandRunner
        Observational native process runner; no editor keys are sent.

    Returns
    -------
    str
        Legacy readiness or readback-required, readback-unavailable, blocked
        or unknown for the opted-in native profile.
    """
    if not config.opencode_editor_readback:
        return pane_state(provider, screen)
    if provider != "opencode":
        return "unknown"
    from synapse_channel.opencode_composer_probe import footer_is_probeable, profile_is_bound

    if not profile_is_bound(config, runner):
        return "readback-unavailable"
    return "readback-required" if footer_is_probeable(screen) else "blocked"


def provider_compatibility(
    provider: str | None,
    state: str,
    *,
    active: bool,
    codex_policy_aligned: bool,
) -> tuple[bool, str]:
    """Describe launch/profile support separately from native wake acceptance.

    Parameters
    ----------
    provider : str | None
        Detected provider or None when no supported profile is present.
    state : str
        Current pane readiness classification.
    active : bool
        Whether the provider process is live.
    codex_policy_aligned : bool
        Whether the existing centrally managed Codex launch policy is aligned.

    Returns
    -------
    tuple[bool, str]
        Compatibility assessment and its explanation. An aligned process still
        requires current input checks before a wake may be submitted.
    """
    aligned = (
        active
        and provider is not None
        and state in {"idle", "blocked", "readback-required"}
        and codex_policy_aligned
    )
    if not active:
        return aligned, "active provider pane was not verified"
    if provider is None:
        return aligned, "provider has no supported pane profile"
    if state == "update-required":
        return aligned, "provider update chooser blocks automatic wake delivery"
    if not codex_policy_aligned:
        return aligned, "Codex update checks are not centrally managed for this session"
    if state == "unknown":
        return aligned, "provider pane readiness is unknown"
    if state == "readback-unavailable":
        return aligned, "native editor profile is not bound to this running client"
    if state == "readback-required":
        return aligned, "native input readback is required before wake submission"
    return aligned, "provider launch and pane profile are aligned"
