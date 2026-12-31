# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — security documentation accuracy tests

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _read_repo_text(relative_path: str) -> str:
    """Read a repository text file for public documentation contract checks."""
    return (REPO_ROOT / relative_path).read_text(encoding="utf-8")


def _single_spaced(text: str) -> str:
    """Normalize documentation whitespace for prose phrase checks."""
    return " ".join(text.split())


def test_security_policy_uses_evidence_bounded_a2a_claim_language() -> None:
    security = _read_repo_text("SECURITY.md")
    prose = _single_spaced(security)

    assert "certified A2A implementation" not in prose
    assert "not externally validated for full A2A conformance" in prose
    assert "software behaviour only" in prose
    assert "receiver behaviour" in prose
    assert "behavior" not in security


def test_a2a_deployment_threat_model_pins_exposed_bridge_controls() -> None:
    """The A2A deployment review must keep exposed-bridge controls explicit."""
    threat_model = _single_spaced(_read_repo_text("docs/a2a-deployment-threat-model.md"))
    combined = _single_spaced(
        "\n".join(
            [
                _read_repo_text("README.md"),
                _read_repo_text("docs/cli.md"),
                _read_repo_text("SECURITY.md"),
            ]
        )
    )

    assert "--bearer-auth --a2a-token" in threat_model
    assert "--insecure-off-loopback" in threat_model
    assert "DNS rebinding" in threat_model
    assert "exact Host authority" in threat_model
    assert "opaque `null` is never permitted" in threat_model
    assert "a non-browser client sends no `Origin` and is unaffected" not in threat_model
    assert "Every present Origin is denied by default" in threat_model
    assert "direct HTTP handler refuses construction" in threat_model
    assert "Host authority is **always enforced**" in combined
    assert "Authenticated webhook receives 301/302/303" in threat_model
    assert "exact same normalized scheme, lowercase ASCII/punycode hostname" in threat_model
    assert "Unicode authority spellings fail closed" in threat_model
    assert "HTTPS-to-HTTP is refused even without a sensitive header" in threat_model
    assert "redirect chain is capped at five" in threat_model
    assert "Initial authenticated `http://` webhook URLs are not yet refused" in threat_model
    assert "redact `Authorization`" in threat_model
    assert "`--grpc-port` is absent by default" in threat_model
    assert "Missing or wrong bearer metadata is refused" in threat_model
    assert "native TLS certificate/key" in threat_model
    assert "one MiB" in threat_model
    assert "`maximum_concurrent_rpcs`" in threat_model
    assert "finite deadline" in threat_model
    assert "stable value-free" in threat_model
    assert "shared bearer authorises both shipped methods" in threat_model
    assert "not the generated official A2A protobuf contract" in threat_model
    assert "not per-client identity or a method-level ACL" in combined
    assert "requires every gRPC call to carry a finite deadline" in combined
    assert "Effective gRPC profile matrix" in threat_model
    assert "Missing, wrong, empty, or duplicate bearer metadata" in threat_model
    assert "Non-loopback without the existing HTTP exposure prerequisites" in threat_model
    assert "Explicit `--insecure-off-loopback` override" in threat_model
    assert "operator deployment sign-off" in combined
    assert "A2A deployment threat model" in combined
    assert "browser CORS behaviour" in threat_model
    assert "receiver behaviour" in threat_model
    assert "behavior" not in threat_model


def test_secure_mode_docs_pin_same_descriptor_secret_file_boundary() -> None:
    """Secure-mode guidance must match the fail-closed POSIX loader contract."""
    prose = _single_spaced(_read_repo_text("docs/secure-mode.md"))

    assert "effective hub service user" in prose
    assert "`O_NOFOLLOW`" in prose
    assert "same descriptor" in prose
    assert "oversized content" in prose
    assert "cannot prove POSIX ownership and mode invariants" in prose
    assert "root-owned" not in prose


def test_file_scope_docs_describe_literal_prefix_overlap_not_glob() -> None:
    # Legacy file/directory-prefix scopes do not expand wildcards. Keep that
    # boundary separate from the canonical path-identity profile and never
    # regress to the stale "glob overlap" wording.
    prose = _single_spaced(_read_repo_text("SECURITY.md"))

    assert "Legacy paths use literal file/directory-prefix overlap" in prose
    assert "without wildcard expansion" in prose
    assert "glob overlap" not in prose


def test_provider_claim_wording_stays_within_enforced_boundaries() -> None:
    """Public guidance must not turn scoped authority into sandbox claims."""
    public_paths = (
        "ARCHITECTURE.md",
        "CHANGELOG.md",
        "README.md",
        "TEAM_PROTOCOL.md",
        "clients/vscode/README.md",
        "docs/agent-air-traffic-control.md",
        "docs/api.md",
        "docs/claim-guard-hooks.md",
        "docs/cli.md",
        "docs/comparison.md",
        "docs/coordination-model.md",
        "docs/examples.md",
        "docs/faq.md",
        "docs/glossary.md",
        "docs/index.md",
        "docs/multi-hub-sync.md",
        "docs/quickstart.md",
        "docs/recipes.md",
        "docs/tutorial.md",
        "docs/use-cases.md",
        "docs/why-synapse.md",
        "examples/README.md",
        "notebooks/getting-started.ipynb",
        "src/synapse_channel/coding_fleet_template.py",
        "src/synapse_channel/git/gitinit.py",
    )
    combined = _single_spaced("\n".join(_read_repo_text(path) for path in public_paths)).casefold()

    forbidden = (
        "parallel agents never edit the same files",
        "two sessions never touch the same files",
        "two agents never edit the same files",
        "two agents never edit the same file at once",
        "two agents never work the same files",
        "agents never collide",
        "working sets never intersect",
        "file-scope claims never overlap on disk",
        "keep the agents in any one repository off each other's files",
        "stop parallel ai coding agents from clobbering",
        "before two agents edit the same file",
        "neither collide nor duplicate effort",
        "without colliding",
        "without editing the same file",
        "without clobbering each other",
        "stay off each other's files",
        "before agents collide",
    )
    assert not any(claim in combined for claim in forbidden)

    readme = _single_spaced(_read_repo_text("README.md"))
    cli = _single_spaced(_read_repo_text("docs/cli.md"))
    comparison = _single_spaced(_read_repo_text("docs/comparison.md"))
    index = _single_spaced(_read_repo_text("docs/index.md"))
    quickstart = _single_spaced(_read_repo_text("docs/quickstart.md"))
    current_claim_surfaces = " ".join((readme, cli, comparison, index, quickstart)).casefold()
    absolute_claims = (
        "no-collision",
        "collision-free editing",
        "before the second agent edits",
    )
    assert not any(claim in current_claim_surfaces for claim in absolute_claims)

    generated_demo = _single_spaced(_read_repo_text("src/synapse_channel/coding_fleet_template.py"))
    generated_guide = _single_spaced(_read_repo_text("src/synapse_channel/git/gitinit.py"))
    assert "covered provider hooks and the staged Git gate enforce only" in readme
    assert "Live claim admission" in readme
    assert "This refusal governs claim admission" in readme
    assert "live overlapping-claim refusal demo" in cli
    assert "File-scope work claims (live overlap refusal)" in comparison
    assert "covered provider hooks and the staged Git gate enforce only" in index
    assert "live overlapping-claim refusal demo" in quickstart
    assert "A claim alone does not block direct working-tree edits" in generated_demo
    assert "a claim alone does not block direct" in generated_guide

    guard_contract = _single_spaced(_read_repo_text("docs/claim-guard-hooks.md"))
    assert "provider hooks cover only the native tools and host behaviours" in guard_contract
    assert "staged Git check covers only the index at commit time" in guard_contract
    assert "Unsupported, custom, MCP, or direct filesystem writers" in guard_contract
    assert "alter the working tree outside those hooks" in guard_contract
    assert "hosts fail open when a hook crashes or times out" in guard_contract
    assert "data exfiltration" in guard_contract
    assert "network or service mutations" in guard_contract
    assert "external side effects" in guard_contract


def test_metrics_token_docs_keep_query_tokens_opt_in() -> None:
    combined = "\n".join(
        [
            _read_repo_text("README.md"),
            _read_repo_text("SECURITY.md"),
            _read_repo_text("docs/cli.md"),
        ]
    )

    assert "Authorization: Bearer <token>" in combined
    assert "--metrics-query-token-ok" in combined
    assert "query token" in combined


def test_update_check_docs_keep_network_access_opt_in() -> None:
    combined = _single_spaced(
        "\n".join(
            [
                _read_repo_text("README.md"),
                _read_repo_text("docs/installation.md"),
                _read_repo_text("docs/faq.md"),
            ]
        )
    )

    assert "`synapse --version` is network-silent by default" in combined
    assert "SYNAPSE_UPDATE_CHECK=1" in combined
    assert "disabled unless `SYNAPSE_UPDATE_CHECK` is nonempty" in combined
    assert "a nonempty `SYNAPSE_NO_UPDATE_CHECK` suppresses it" in combined


def test_takeover_docs_describe_payload_free_audit_logs() -> None:
    combined = _single_spaced(
        "\n".join(
            [
                _read_repo_text("README.md"),
                _read_repo_text("docs/cli.md"),
                _read_repo_text("docs/deployment.md"),
                _read_repo_text("docs/troubleshooting.md"),
            ]
        )
    )

    assert "logs takeover/conflict outcomes with sender, remote host, and close reason" in combined
    assert "without message payloads" in combined or "without chat or task payloads" in combined
    assert "cooldown refusals" in combined


def test_federation_proxy_docs_keep_pinning_boundary_explicit() -> None:
    """Public security docs must distinguish proxy TLS from hub mTLS."""
    combined = _single_spaced(
        "\n".join(
            [
                _read_repo_text("docs/deployment.md"),
                _read_repo_text("docs/federated-trust-model.md"),
                _read_repo_text("docs/signed-events-mtls.md"),
                _read_repo_text("docs/cli.md"),
            ]
        )
    )

    assert "TLS-terminating reverse proxy" in combined
    assert "not the hub certificate" in combined
    assert "not a hub mTLS path" in combined
    assert "`direct-mtls`, `tls-passthrough`, `tailnet`, and `tls-terminating-proxy`" in combined


def test_benchmark_docs_describe_heap_expiry_not_stale_linear_sweeper() -> None:
    benchmarks = _read_repo_text("docs/benchmarks.md")

    assert "min-heap" in benchmarks
    assert "now-stale expiry model" in benchmarks
    assert "future heap" not in benchmarks.lower()
    assert "multi-replica behaviour" in benchmarks
    assert "behavior" not in benchmarks


def test_benchmark_docs_pin_scope_scan_indexing_decision() -> None:
    benchmarks = _single_spaced(_read_repo_text("docs/benchmarks.md"))

    assert "keep the scope-conflict scan linear inside the local-first envelope" in benchmarks
    assert "local-first ceiling of 100 active claims" in benchmarks
    assert "Loaded workstation evidence" in benchmarks


def test_capability_card_history_security_boundary_matches_runtime() -> None:
    """Security prose must describe both history modes without granting authority."""
    prose = _single_spaced(_read_repo_text("SECURITY.md"))

    assert "bounded in-memory default" in prose
    assert "owner-only SQLite store" in prose
    assert "`--capability-card-history-db`" in prose
    assert "persists replay and downgrade floors across hub restarts" in prose
    assert "runtime persistence failure reports `history_unavailable`" in prose
    assert "no enforcement flag exists" in prose
    assert "a verified card does not authorize tools" in prose
    assert "currently in memory" not in prose


def test_container_bind_posture_documents_the_fail_closed_refusal() -> None:
    """Container docs must state the startup refusal, never a mere warning."""
    prose = _single_spaced(_read_repo_text("SECURITY.md"))

    assert "Container image bind posture" in prose
    assert "`InsecureBindError` and refuses to start" in prose
    assert "`--insecure-off-loopback`" in prose
    assert "127.0.0.1:8876:8876" in prose
    assert "0.98.27, 0.99.2, 0.99.3, and 0.99.4, made by AI models" in prose
    assert "external security audit" not in prose
    assert "No outside firm has audited this project yet." in prose
    # A refused start must leave no artefact: the guard runs before the durable
    # store is constructed (pinned behaviourally in test_cli_processes_hub_config.py).
    assert "leaves no database file behind" in prose

    dockerfile = _single_spaced(_read_repo_text("Dockerfile"))

    assert "InsecureBindError" in dockerfile
    assert "refuses to start" in dockerfile
    assert "warns when bound off-loopback" not in dockerfile


def test_container_reachability_prose_distinguishes_both_audiences() -> None:
    """SECURITY.md must never again claim the publish flags alone decide reachability.

    Same-network containers reach the hub container-to-container regardless of the
    host publish, so the prose must name both audiences — host ingress and
    container-network peers — and tie the shipped compose opt-out to bounding both.
    """
    prose = _single_spaced(_read_repo_text("SECURITY.md"))

    assert "reachability is decided by the publish flags" not in prose
    assert "Host ingress" in prose
    assert "Container-network peers" in prose
    assert "regardless of what the host publishes" in prose
    assert "dedicated compose network that carries no other service" in prose
    assert "attaching any container they do not fully trust" in prose
