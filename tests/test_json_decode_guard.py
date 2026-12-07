# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — every JSON decode in Core goes through a depth-bounded reader
"""Keep JSON decoding in ``src/`` at :mod:`synapse_channel.core.protocol`.

Core decodes JSON only through ``loads_bounded`` (wire frames) or ``loads_document``
(every other document), both refusing a nesting depth past their bound before the
decoder runs. The scan below counts every other way to decode: ``json.loads`` and
``json.load`` under any import name, ``from json import loads`` and its aliases,
``json.JSONDecoder`` (and so its ``decode`` and ``raw_decode``), and an import of a
third-party decoder. Modules still migrating are pinned with their exact count of
such sites, so a batch that moves decodes must lower its counts in the same commit,
and no new unbounded decode can appear meanwhile.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "synapse_channel"
BOUNDED_READERS = "src/synapse_channel/core/protocol.py"
_THIRD_PARTY = frozenset({"orjson", "ujson", "simplejson", "msgspec"})
_DECODE_NAMES = frozenset({"loads", "load", "JSONDecoder"})


def decode_sites(tree: ast.AST) -> int:
    """Return how many unbounded JSON decode references a module's syntax tree holds.

    References are counted, not only calls, so ``map(json.loads, ...)``,
    ``partial(json.loads)`` and ``parse = json.loads`` count as well.

    Parameters
    ----------
    tree : ast.AST
        The parsed module.

    Returns
    -------
    int
        Every reference to ``loads``, ``load`` or ``JSONDecoder`` of ``json`` or
        ``json.decoder`` under any name the module binds to them (``import json as j``,
        ``import json.decoder``, ``from json import decoder``, ``from json import loads
        as parse``), every ``from json import *``, and every import of a third-party
        JSON decoder. A name built at run time (``getattr(json, "loads")``) is out of
        scope: the scan reads the syntax, not values.
    """
    json_names = {"json"}
    decoder_modules: set[str] = set()
    imported: set[str] = set()
    sites = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "json":
                    json_names.add(alias.asname or "json")
                elif alias.name == "json.decoder" and alias.asname:
                    decoder_modules.add(alias.asname)
                sites += alias.name.split(".")[0] in _THIRD_PARTY
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            sites += node.module.split(".")[0] in _THIRD_PARTY
            if node.module not in {"json", "json.decoder"}:
                continue
            for alias in node.names:
                if alias.name == "*":
                    sites += 1
                elif alias.name in _DECODE_NAMES:
                    imported.add(alias.asname or alias.name)
                elif node.module == "json" and alias.name == "decoder":
                    decoder_modules.add(alias.asname or "decoder")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in _DECODE_NAMES:
            sites += _names_json_module(node.value, json_names, decoder_modules)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            sites += node.id in imported
    return sites


def _names_json_module(value: ast.expr, json_names: set[str], decoder_modules: set[str]) -> bool:
    """Return whether ``value`` is ``json``, ``json.decoder``, or a name bound to either."""
    if isinstance(value, ast.Name):
        return value.id in json_names or value.id in decoder_modules
    return (
        isinstance(value, ast.Attribute)
        and value.attr == "decoder"
        and isinstance(value.value, ast.Name)
        and value.value.id in json_names
    )


def _observed() -> dict[str, int]:
    observed: dict[str, int] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if relative == BOUNDED_READERS:
            continue
        count = decode_sites(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        if count:
            observed[relative] = count
    return observed


#: Modules still decoding without a bound, with their exact number of such sites.
#: A batch that moves a module's decodes lowers or removes its entry (C159).
MIGRATING = {
    "src/synapse_channel/a2a_store.py": 1,
    "src/synapse_channel/agent_tmux_registry.py": 6,
    "src/synapse_channel/agy_claim_guard.py": 1,
    "src/synapse_channel/benchmark/comparison.py": 1,
    "src/synapse_channel/benchmark/trend.py": 1,
    "src/synapse_channel/build_identity.py": 2,
    "src/synapse_channel/claude_claim_guard.py": 1,
    "src/synapse_channel/claude_plugin_install.py": 1,
    "src/synapse_channel/claude_plugin_recipe.py": 2,
    "src/synapse_channel/cli_accounting.py": 1,
    "src/synapse_channel/cli_acl_shadow.py": 1,
    "src/synapse_channel/cli_aef.py": 2,
    "src/synapse_channel/cli_aef_pq.py": 1,
    "src/synapse_channel/cli_app_tasks.py": 1,
    "src/synapse_channel/cli_bundle.py": 1,
    "src/synapse_channel/cli_deliberate.py": 2,
    "src/synapse_channel/cli_doctor_mcp_hosts.py": 1,
    "src/synapse_channel/cli_effect_suite.py": 1,
    "src/synapse_channel/cli_entitlements.py": 3,
    "src/synapse_channel/cli_federation.py": 3,
    "src/synapse_channel/cli_hub_federation.py": 1,
    "src/synapse_channel/cli_integration_catalog.py": 1,
    "src/synapse_channel/cli_mcp_call.py": 3,
    "src/synapse_channel/cli_mcp_registry.py": 1,
    "src/synapse_channel/cli_merkle.py": 1,
    "src/synapse_channel/cli_messaging_wait.py": 1,
    "src/synapse_channel/cli_native_record.py": 1,
    "src/synapse_channel/cli_operation.py": 2,
    "src/synapse_channel/cli_ops_qualification.py": 1,
    "src/synapse_channel/cli_ops_run.py": 1,
    "src/synapse_channel/cli_pid_monitor.py": 1,
    "src/synapse_channel/cli_policy_check.py": 1,
    "src/synapse_channel/cli_policy_signing.py": 1,
    "src/synapse_channel/cli_qualify.py": 1,
    "src/synapse_channel/cli_release.py": 1,
    "src/synapse_channel/cli_review_feedback.py": 1,
    "src/synapse_channel/cli_sandbox.py": 1,
    "src/synapse_channel/cli_spend.py": 1,
    "src/synapse_channel/cli_workflow.py": 1,
    "src/synapse_channel/client/agent_dispatch.py": 1,
    "src/synapse_channel/client/chat_backends.py": 1,
    "src/synapse_channel/client/diagnostics.py": 1,
    "src/synapse_channel/client/dispatcher.py": 1,
    "src/synapse_channel/client/launcher.py": 1,
    "src/synapse_channel/client/local_endpoints.py": 1,
    "src/synapse_channel/client/provider_budget.py": 1,
    "src/synapse_channel/client/provider_http.py": 1,
    "src/synapse_channel/codex_claim_guard.py": 1,
    "src/synapse_channel/codex_mcp_package.py": 2,
    "src/synapse_channel/core/acl.py": 1,
    "src/synapse_channel/core/aead_envelope.py": 1,
    "src/synapse_channel/core/aef_emission.py": 1,
    "src/synapse_channel/core/aef_trust_file.py": 1,
    "src/synapse_channel/core/allowance_ledger.py": 2,
    "src/synapse_channel/core/app_tasks.py": 10,
    "src/synapse_channel/core/approval_load_policy.py": 1,
    "src/synapse_channel/core/at_rest_attestation.py": 2,
    "src/synapse_channel/core/at_rest_bundle.py": 1,
    "src/synapse_channel/core/at_rest_escrow.py": 2,
    "src/synapse_channel/core/at_rest_keys.py": 1,
    "src/synapse_channel/core/backup_manifest.py": 1,
    "src/synapse_channel/core/capability_card_history.py": 1,
    "src/synapse_channel/core/capability_card_signing.py": 1,
    "src/synapse_channel/core/capability_card_trust.py": 1,
    "src/synapse_channel/core/delivery_ownership.py": 1,
    "src/synapse_channel/core/delivery_persistence.py": 4,
    "src/synapse_channel/core/delivery_replay.py": 1,
    "src/synapse_channel/core/entitlement_store.py": 2,
    "src/synapse_channel/core/execution_progress.py": 1,
    "src/synapse_channel/core/federation_store.py": 1,
    "src/synapse_channel/core/forensic_bundle.py": 1,
    "src/synapse_channel/core/generation_chain.py": 1,
    "src/synapse_channel/core/handlers/federation_offer.py": 1,
    "src/synapse_channel/core/hub_atomic_operations.py": 1,
    "src/synapse_channel/core/identity.py": 1,
    "src/synapse_channel/core/identity_binding.py": 2,
    "src/synapse_channel/core/identity_enrollments.py": 1,
    "src/synapse_channel/core/identity_pins.py": 1,
    "src/synapse_channel/core/journal_export.py": 4,
    "src/synapse_channel/core/mailbox_custodians.py": 1,
    "src/synapse_channel/core/mailbox_layout_maintenance.py": 1,
    "src/synapse_channel/core/mcp_config_trust.py": 1,
    "src/synapse_channel/core/message_auth_key_set.py": 1,
    "src/synapse_channel/core/message_forward_ledger.py": 1,
    "src/synapse_channel/core/multihub_serving_config.py": 1,
    "src/synapse_channel/core/operation_report.py": 1,
    "src/synapse_channel/core/persistence_event_authentication.py": 1,
    "src/synapse_channel/core/persistence_operation_commit.py": 1,
    "src/synapse_channel/core/persistence_operations.py": 2,
    "src/synapse_channel/core/persistence_receipt_codec.py": 1,
    "src/synapse_channel/core/persistence_receipts.py": 1,
    "src/synapse_channel/core/policy_engine.py": 1,
    "src/synapse_channel/core/policy_signing.py": 1,
    "src/synapse_channel/core/principal.py": 2,
    "src/synapse_channel/core/protected_write_admission.py": 3,
    "src/synapse_channel/core/protected_write_admission_journal.py": 2,
    "src/synapse_channel/core/protected_write_admit_handler.py": 1,
    "src/synapse_channel/core/protected_write_content.py": 1,
    "src/synapse_channel/core/protected_write_current.py": 1,
    "src/synapse_channel/core/protected_write_current_status.py": 5,
    "src/synapse_channel/core/protected_write_dispatch.py": 1,
    "src/synapse_channel/core/protected_write_driver.py": 1,
    "src/synapse_channel/core/protected_write_effects.py": 1,
    "src/synapse_channel/core/protected_write_execution_journal.py": 4,
    "src/synapse_channel/core/protected_write_execution_observations.py": 2,
    "src/synapse_channel/core/protected_write_execution_steps.py": 4,
    "src/synapse_channel/core/protected_write_inspection.py": 3,
    "src/synapse_channel/core/protected_write_json.py": 1,
    "src/synapse_channel/core/protected_write_lifecycle.py": 7,
    "src/synapse_channel/core/protected_write_lineage.py": 2,
    "src/synapse_channel/core/protected_write_preparation.py": 4,
    "src/synapse_channel/core/protected_write_prepare_handler.py": 2,
    "src/synapse_channel/core/protected_write_recover_handler.py": 2,
    "src/synapse_channel/core/protected_write_recovery.py": 6,
    "src/synapse_channel/core/protected_write_recovery_admission_inputs.py": 3,
    "src/synapse_channel/core/protected_write_recovery_candidate.py": 3,
    "src/synapse_channel/core/protected_write_recovery_evidence.py": 1,
    "src/synapse_channel/core/protected_write_recovery_journal.py": 2,
    "src/synapse_channel/core/protected_write_recovery_snapshot.py": 3,
    "src/synapse_channel/core/protected_write_request.py": 1,
    "src/synapse_channel/core/protected_write_request_session.py": 1,
    "src/synapse_channel/core/protected_write_result.py": 1,
    "src/synapse_channel/core/protected_write_session_auth.py": 3,
    "src/synapse_channel/core/protected_write_status.py": 4,
    "src/synapse_channel/core/protected_write_transition_handler.py": 3,
    "src/synapse_channel/core/protected_write_transition_journal.py": 5,
    "src/synapse_channel/core/protected_write_transition_response.py": 3,
    "src/synapse_channel/core/receipt_signing.py": 1,
    "src/synapse_channel/core/relay.py": 2,
    "src/synapse_channel/core/repo_manifests.py": 1,
    "src/synapse_channel/core/review_feedback_store.py": 2,
    "src/synapse_channel/core/role_grants.py": 1,
    "src/synapse_channel/core/signature_suite.py": 2,
    "src/synapse_channel/core/spend_ledger.py": 6,
    "src/synapse_channel/core/startup_witness.py": 1,
    "src/synapse_channel/core/token_set.py": 1,
    "src/synapse_channel/core/verdict_records.py": 1,
    "src/synapse_channel/dashboard_access_store.py": 1,
    "src/synapse_channel/dashboard_feed_scope.py": 1,
    "src/synapse_channel/dashboard_fleet_mirror.py": 1,
    "src/synapse_channel/dashboard_host_sessions.py": 1,
    "src/synapse_channel/dashboard_live_transport.py": 1,
    "src/synapse_channel/dashboard_operator_writes.py": 1,
    "src/synapse_channel/dashboard_scope_groups.py": 1,
    "src/synapse_channel/dashboard_setup_contract.py": 1,
    "src/synapse_channel/dashboard_setup_receipts.py": 1,
    "src/synapse_channel/gemini_claim_guard.py": 1,
    "src/synapse_channel/git/contract_conflicts.py": 1,
    "src/synapse_channel/git/githook.py": 1,
    "src/synapse_channel/grok_claim_guard.py": 1,
    "src/synapse_channel/guardrail_policy.py": 1,
    "src/synapse_channel/guardrail_regex.py": 1,
    "src/synapse_channel/guardrail_scan.py": 1,
    "src/synapse_channel/hub_inbox_cursor.py": 1,
    "src/synapse_channel/kimi_claim_guard.py": 1,
    "src/synapse_channel/mcp/gate_config.py": 2,
    "src/synapse_channel/mcp/http_config.py": 1,
    "src/synapse_channel/mcp/http_inbox_bound.py": 1,
    "src/synapse_channel/mcp/inbox.py": 1,
    "src/synapse_channel/mcp/wake_observation.py": 2,
    "src/synapse_channel/mcp/wake_root_archive.py": 1,
    "src/synapse_channel/mcp/wake_streams.py": 1,
    "src/synapse_channel/mcp_registry.py": 1,
    "src/synapse_channel/mcp_registry_envelope.py": 1,
    "src/synapse_channel/mcp_registry_state.py": 2,
    "src/synapse_channel/mutation_governance.py": 1,
    "src/synapse_channel/native_record_hook.py": 1,
    "src/synapse_channel/native_seat_register.py": 1,
    "src/synapse_channel/native_spool.py": 1,
    "src/synapse_channel/opencode_adapter.py": 1,
    "src/synapse_channel/opencode_claim_guard.py": 1,
    "src/synapse_channel/opencode_composer_files.py": 1,
    "src/synapse_channel/operations/component_state.py": 1,
    "src/synapse_channel/operations/projection.py": 1,
    "src/synapse_channel/operations/runner_journal.py": 1,
    "src/synapse_channel/operations/vocabulary.py": 1,
    "src/synapse_channel/participants/agy_stream.py": 1,
    "src/synapse_channel/participants/api_ollama.py": 1,
    "src/synapse_channel/participants/auto_action_store.py": 1,
    "src/synapse_channel/participants/codex_stream.py": 1,
    "src/synapse_channel/participants/envelope.py": 2,
    "src/synapse_channel/participants/gemini_stream.py": 1,
    "src/synapse_channel/participants/grok_stream.py": 1,
    "src/synapse_channel/participants/kimi_stream.py": 1,
    "src/synapse_channel/participants/opencode_api.py": 1,
    "src/synapse_channel/participants/opencode_stream.py": 1,
    "src/synapse_channel/participants/pi_rpc.py": 1,
    "src/synapse_channel/participants/remanentia_http.py": 1,
    "src/synapse_channel/participants/stream_json.py": 1,
    "src/synapse_channel/pi_claim_guard.py": 1,
    "src/synapse_channel/restore_grace.py": 1,
    "src/synapse_channel/restore_pacing.py": 1,
    "src/synapse_channel/result_verification.py": 1,
    "src/synapse_channel/result_verification_effects.py": 2,
    "src/synapse_channel/session_ledger.py": 3,
    "src/synapse_channel/session_ledger_collect.py": 3,
    "src/synapse_channel/setup_authorization.py": 1,
    "src/synapse_channel/setup_contract.py": 1,
    "src/synapse_channel/setup_verification.py": 1,
    "src/synapse_channel/setup_verifier.py": 1,
    "src/synapse_channel/terminal_label.py": 2,
    "src/synapse_channel/terminal_label_tmux.py": 1,
    "src/synapse_channel/token_set_hub_status.py": 1,
    "src/synapse_channel/update_check.py": 2,
    "src/synapse_channel/wake_marks.py": 4,
    "src/synapse_channel/wake_ranking.py": 1,
    "src/synapse_channel/waker_config.py": 1,
    "src/synapse_channel/waker_transition.py": 1,
    "src/synapse_channel/work_state.py": 1,
    "src/synapse_channel/worker_outcome.py": 1,
}


def test_core_decodes_json_only_through_the_bounded_readers() -> None:
    """Every unbounded decode outside the protocol module is a listed, counted one."""
    assert _observed() == MIGRATING


@pytest.mark.parametrize(
    ("source", "sites"),
    [
        ("import json\njson.loads(text)\njson.load(handle)\n", 2),
        ("import json as j\nj.loads(text)\n", 1),
        ("from json import loads\nloads(text)\n", 1),
        ("from json import loads as parse\nparse(text)\n", 1),
        ("from json import JSONDecoder\nJSONDecoder().raw_decode(text)\n", 1),
        ("import json\njson.JSONDecoder().decode(text)\n", 1),
        ("from json.decoder import JSONDecoder as D\nD().decode(text)\n", 1),
        ("import orjson\n", 1),
        ("from msgspec import json as mj\n", 1),
        ("import simplejson as sj\nimport ujson\n", 2),
        ("import json\njson.dumps(value)\nloads(text)\n", 0),
        ("from .json import loads\nloads(text)\n", 0),
        ("import json\nrows = list(map(json.loads, lines))\n", 1),
        ("import json\nfrom functools import partial\nparse = partial(json.loads)\n", 1),
        ("import json\nparse = json.loads\nparse(text)\n", 1),
        ("import json.decoder\njson.decoder.JSONDecoder().decode(text)\n", 1),
        ("import json.decoder as jd\njd.JSONDecoder().decode(text)\n", 1),
        ("from json import decoder\ndecoder.JSONDecoder().decode(text)\n", 1),
        ("from json import *\n", 1),
        ("import json\nraise json.JSONDecodeError('x', '', 0)\n", 0),
        ("import json\ngetattr(json, 'loads')(text)\n", 0),
    ],
    ids=[
        "loads-and-load",
        "module-alias",
        "from-import",
        "from-import-alias",
        "decoder-raw-decode",
        "decoder-decode",
        "decoder-module-alias",
        "orjson",
        "msgspec",
        "simplejson-ujson",
        "encoding-only",
        "relative-import",
        "map-reference",
        "partial-reference",
        "assigned-reference",
        "decoder-submodule",
        "decoder-submodule-alias",
        "decoder-from-json",
        "star-import",
        "error-type-only",
        "getattr-out-of-scope",
    ],
)
def test_every_way_to_decode_is_counted(source: str, sites: int) -> None:
    assert decode_sites(ast.parse(source)) == sites
