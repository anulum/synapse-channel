# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — provider claim-hook documentation regressions

from pathlib import Path


def test_provider_claim_hook_guide_is_discoverable_and_honest() -> None:
    readme = Path("README.md").read_text(encoding="utf-8")
    nav = Path("mkdocs.yml").read_text(encoding="utf-8")
    guide = Path("docs/claim-guard-hooks.md").read_text(encoding="utf-8")

    assert "docs/claim-guard-hooks.md" in readme
    assert "claim-guard-hooks.md" in nav
    for command in (
        "agy-claim-hook",
        "claude-claim-hook",
        "codex-claim-hook",
        "gemini-claim-hook",
        "grok-claim-hook",
        "kimi-claim-hook",
    ):
        assert command in readme
        assert command in guide
    assert "guardrail rather than" in guide
    assert "complete enforcement boundary" in " ".join(guide.split())
    assert "hook runner itself as fail-open" in guide
    assert "host-level behaviour" in guide
    assert "behavior" not in guide
    assert "BeforeTool" in guide
    assert '{"decision": "deny", "reason": …}' in guide
    assert '{"decision": "ask"}' in guide
    assert "`decision` is required" in guide
    assert "optional `Cwd` argument" in guide
    assert "live hook captures" not in guide
    assert "measured 1.5.10" not in guide
    assert "measured against installed 1.5.10+" not in guide
    assert "~/.gemini/config/hooks.json" in guide
    assert ".agents/hooks.json" in guide
    assert "milliseconds" in guide
    assert "~/.grok/hooks/" in guide
    assert "search_replace" in guide
    assert "--install-config" in guide
    assert "--uninstall-config" in guide
    assert "$KIMI_CODE_HOME/config.toml" in guide
    assert "final-component symlink" in guide
    assert "not complete Bash or filesystem isolation" in readme
    assert "git-claim-check --staged" in guide
    assert "whole-worktree claim" in guide
    for shell_tool in (
        "Bash",
        "run_command",
        "run_shell_command",
        "run_terminal_command",
        "`bash`",
    ):
        assert shell_tool in guide
    assert "unified `exec_command` calls both match `Bash`" in guide
    assert "`write_stdin` continuation does not run `PreToolUse` again" in guide
    assert "ollama launch codex --model gemma3:1b" in guide
    assert "Launching Codex through Ollama changes the model route" in guide
    assert "https://docs.ollama.com/cli" in guide
    # Provider × fail-closed matrix for hook-host residuals
    assert "Provider × fail-closed matrix" in guide
    assert "Host crash / timeout / bad JSON" in guide
    assert "Symbol-claim pre-edit use" in guide
    assert "patch payload requires whole-file claims" in guide
    assert "Parallel sibling-symbol work therefore belongs in isolated" in guide
    assert "maps both hunk sides" in guide
    for provider in (
        "Antigravity CLI",
        "Claude Code",
        "Codex",
        "Gemini CLI",
        "Grok",
        "Kimi Code",
        "OpenCode",
    ):
        assert provider in guide
    security = Path("SECURITY.md").read_text(encoding="utf-8")
    assert "docs/claim-guard-hooks.md" in security
    assert (
        "https://github.com/anulum/synapse-channel/blob/main/SECURITY.md#out-of-scope--known-limitations"
        in guide
    )
    assert "doctor --a2a-policy" in security
