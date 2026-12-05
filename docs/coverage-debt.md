<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — files below 100 % real coverage
-->

# SYNAPSE CHANNEL main at 6c93d8db: files below 100 % real coverage

- **Source:** `6c93d8db6e4221dda13f9e9dda94f21ecc18f308`.
- **Measured by:** hosted CI, the combined Linux and Windows report of https://github.com/anulum/synapse-channel/actions/runs/47489347736.
- **Report:** `coverage.json`, SHA-256 `8994ca47b41971b24cb647ad6586fb523fdf11743553663862885b5efe9272e8`.
- **Totals:** 99.738 % covered.
  - Statements: 117010, of which 222 are missing.
  - Branches: 32724, of which 170 are missing and 154 are partial.
- **Files below 100 %:** 101.

The ecosystem rule is a coverage gate that equals the real measured coverage, is never lowered and rises to 100 % through real tests.
Each publication updates this list. The quality ratchet works from it, starting with the top rows.

| Missing (lines + branches) | Covered % | File | Missing lines | Missing branches | Partial branches |
|---:|---:|---|---:|---:|---:|
| 25 | 80.92 | `src/synapse_channel/core/protected_write_mount_attributes.py` | 19 | 6 | 0 |
| 17 | 93.17 | `src/synapse_channel/cli_integration_catalog.py` | 11 | 6 | 6 |
| 17 | 84.55 | `src/synapse_channel/core/protected_write_operator_socket.py` | 13 | 4 | 0 |
| 16 | 94.12 | `src/synapse_channel/a2a_grpc.py` | 11 | 5 | 5 |
| 16 | 73.77 | `src/synapse_channel/core/protected_write_authority.py` | 15 | 1 | 1 |
| 13 | 80.00 | `src/synapse_channel/core/protected_write_listener.py` | 6 | 7 | 3 |
| 11 | 92.52 | `src/synapse_channel/cli_claude_plugin.py` | 5 | 6 | 6 |
| 11 | 97.37 | `src/synapse_channel/client/provider_http.py` | 4 | 7 | 7 |
| 10 | 97.33 | `src/synapse_channel/core/delivery_replay.py` | 6 | 4 | 4 |
| 10 | 95.63 | `src/synapse_channel/opencode_adapter_files.py` | 4 | 6 | 4 |
| 10 | 94.82 | `src/synapse_channel/participants/opencode_api.py` | 6 | 4 | 4 |
| 9 | 97.90 | `src/synapse_channel/core/delivery_persistence.py` | 3 | 6 | 6 |
| 7 | 97.35 | `src/synapse_channel/core/aef_emission.py` | 3 | 4 | 4 |
| 7 | 96.98 | `src/synapse_channel/core/hub_connection.py` | 5 | 2 | 2 |
| 6 | 89.47 | `src/synapse_channel/pane_bridge_wait.py` | 6 | 0 | 0 |
| 5 | 95.87 | `src/synapse_channel/a2a_scenario_responses.py` | 1 | 4 | 4 |
| 5 | 97.52 | `src/synapse_channel/core/attention_store.py` | 2 | 3 | 3 |
| 5 | 95.65 | `src/synapse_channel/hub_inbox.py` | 2 | 3 | 3 |
| 5 | 97.54 | `src/synapse_channel/kimi_hook_config_file.py` | 4 | 1 | 1 |
| 5 | 93.15 | `src/synapse_channel/operations/allowance_clock_transport.py` | 3 | 2 | 2 |
| 4 | 96.83 | `src/synapse_channel/adapter_custody_files.py` | 2 | 2 | 2 |
| 4 | 96.80 | `src/synapse_channel/allowance_alert_delivery.py` | 2 | 2 | 2 |
| 4 | 93.65 | `src/synapse_channel/client/agent_delivery.py` | 2 | 2 | 2 |
| 4 | 98.02 | `src/synapse_channel/core/aef_legacy_mapping.py` | 1 | 3 | 3 |
| 4 | 97.65 | `src/synapse_channel/core/entitlement_store.py` | 4 | 0 | 0 |
| 4 | 98.25 | `src/synapse_channel/core/handlers/operator_relay.py` | 2 | 2 | 2 |
| 4 | 97.69 | `src/synapse_channel/core/protected_write_kernel_boundary.py` | 3 | 1 | 1 |
| 4 | 96.49 | `src/synapse_channel/core/wasm_sandbox.py` | 3 | 1 | 1 |
| 4 | 97.93 | `src/synapse_channel/file_claim_guard.py` | 3 | 1 | 1 |
| 4 | 96.52 | `src/synapse_channel/opencode_composer.py` | 3 | 1 | 1 |
| 4 | 96.85 | `src/synapse_channel/opencode_composer_files.py` | 2 | 2 | 2 |
| 4 | 96.77 | `src/synapse_channel/participants/headless_opencode.py` | 4 | 0 | 0 |
| 4 | 97.16 | `src/synapse_channel/participants/opencode_stream.py` | 1 | 3 | 3 |
| 4 | 96.67 | `src/synapse_channel/shell_integration.py` | 3 | 1 | 1 |
| 3 | 97.46 | `src/synapse_channel/a2a_outbound_response.py` | 2 | 1 | 1 |
| 3 | 96.34 | `src/synapse_channel/cli_allowance_alerts.py` | 3 | 0 | 0 |
| 3 | 98.85 | `src/synapse_channel/cli_git.py` | 3 | 0 | 0 |
| 3 | 98.49 | `src/synapse_channel/cli_opencode_adapter.py` | 1 | 2 | 2 |
| 3 | 96.34 | `src/synapse_channel/core/allowance_alert_receipts.py` | 1 | 2 | 2 |
| 3 | 98.83 | `src/synapse_channel/core/allowance_ledger.py` | 2 | 1 | 1 |
| 3 | 96.94 | `src/synapse_channel/core/delivery_ownership.py` | 1 | 2 | 2 |
| 3 | 99.44 | `src/synapse_channel/core/handlers/delivery_modes.py` | 0 | 3 | 3 |
| 3 | 98.96 | `src/synapse_channel/core/handlers/planning.py` | 1 | 2 | 2 |
| 3 | 99.17 | `src/synapse_channel/core/multihub_fold.py` | 1 | 2 | 2 |
| 3 | 99.28 | `src/synapse_channel/git/semantic_diff.py` | 1 | 2 | 2 |
| 3 | 98.68 | `src/synapse_channel/opencode_composer_probe.py` | 2 | 1 | 1 |
| 3 | 94.92 | `src/synapse_channel/participants/routing_journal.py` | 1 | 2 | 2 |
| 2 | 97.47 | `src/synapse_channel/a2a.py` | 1 | 1 | 1 |
| 2 | 99.08 | `src/synapse_channel/agent_tmux.py` | 1 | 1 | 1 |
| 2 | 97.50 | `src/synapse_channel/benchmark/scorecard.py` | 1 | 1 | 1 |
| 2 | 99.27 | `src/synapse_channel/build_identity.py` | 1 | 1 | 1 |
| 2 | 96.15 | `src/synapse_channel/cli_a2a_interop.py` | 1 | 1 | 1 |
| 2 | 99.47 | `src/synapse_channel/cli_causality.py` | 1 | 1 | 1 |
| 2 | 96.08 | `src/synapse_channel/cli_ops_allowance.py` | 1 | 1 | 1 |
| 2 | 98.68 | `src/synapse_channel/cli_participants.py` | 1 | 1 | 1 |
| 2 | 99.06 | `src/synapse_channel/cli_sandbox.py` | 1 | 1 | 1 |
| 2 | 98.35 | `src/synapse_channel/cli_service.py` | 2 | 0 | 0 |
| 2 | 99.51 | `src/synapse_channel/client/diagnostics.py` | 1 | 1 | 1 |
| 2 | 98.68 | `src/synapse_channel/core/compute_credit.py` | 1 | 1 | 1 |
| 2 | 98.41 | `src/synapse_channel/core/handlers/inbox.py` | 1 | 1 | 1 |
| 2 | 97.50 | `src/synapse_channel/core/handlers/release_receipt_binding.py` | 0 | 2 | 2 |
| 2 | 99.19 | `src/synapse_channel/core/hub_identity_gate.py` | 2 | 0 | 0 |
| 2 | 98.76 | `src/synapse_channel/core/mailbox_layout_schema.py` | 1 | 1 | 1 |
| 2 | 98.55 | `src/synapse_channel/core/private_dir.py` | 1 | 1 | 1 |
| 2 | 96.08 | `src/synapse_channel/core/protected_write_subtree_stop.py` | 1 | 1 | 1 |
| 2 | 99.10 | `src/synapse_channel/core/review_feedback.py` | 1 | 1 | 1 |
| 2 | 99.10 | `src/synapse_channel/core/tls.py` | 1 | 1 | 1 |
| 2 | 99.44 | `src/synapse_channel/ergonomics.py` | 1 | 1 | 1 |
| 2 | 99.03 | `src/synapse_channel/git/semantic_claim_suggest.py` | 1 | 1 | 1 |
| 2 | 99.57 | `src/synapse_channel/host_sessions_accounting.py` | 2 | 0 | 0 |
| 2 | 96.72 | `src/synapse_channel/machine_identity.py` | 1 | 1 | 1 |
| 2 | 90.00 | `src/synapse_channel/mcp/app_task_actions.py` | 1 | 1 | 1 |
| 2 | 95.45 | `src/synapse_channel/mcp/inbox_page.py` | 1 | 1 | 1 |
| 2 | 98.85 | `src/synapse_channel/opencode_composer_startup.py` | 1 | 1 | 1 |
| 2 | 98.26 | `src/synapse_channel/operations/allowance_clock.py` | 2 | 0 | 0 |
| 2 | 98.50 | `src/synapse_channel/participants/allowance_read.py` | 1 | 1 | 1 |
| 2 | 99.25 | `src/synapse_channel/participants/provider_route.py` | 1 | 1 | 1 |
| 2 | 97.62 | `src/synapse_channel/participants/provider_route_policy.py` | 1 | 1 | 1 |
| 2 | 97.22 | `src/synapse_channel/setup_inspector.py` | 1 | 1 | 1 |
| 2 | 98.91 | `src/synapse_channel/waker_service.py` | 1 | 1 | 1 |
| 1 | 99.34 | `src/synapse_channel/a2a_client.py` | 0 | 1 | 1 |
| 1 | 99.26 | `src/synapse_channel/a2a_events.py` | 0 | 1 | 1 |
| 1 | 98.67 | `src/synapse_channel/claude_plugin_recipe.py` | 0 | 1 | 1 |
| 1 | 99.31 | `src/synapse_channel/cli_messaging_listen.py` | 0 | 1 | 1 |
| 1 | 99.33 | `src/synapse_channel/cli_multihub.py` | 0 | 1 | 1 |
| 1 | 96.97 | `src/synapse_channel/cli_participants_opencode.py` | 1 | 0 | 0 |
| 1 | 99.54 | `src/synapse_channel/cli_policy_check.py` | 0 | 1 | 1 |
| 1 | 96.88 | `src/synapse_channel/cli_query_who.py` | 0 | 1 | 1 |
| 1 | 98.77 | `src/synapse_channel/core/feed_retention.py` | 0 | 1 | 1 |
| 1 | 98.98 | `src/synapse_channel/core/handlers/attachments.py` | 0 | 1 | 1 |
| 1 | 99.62 | `src/synapse_channel/core/hub_clients.py` | 0 | 1 | 1 |
| 1 | 99.74 | `src/synapse_channel/core/ledger.py` | 0 | 1 | 1 |
| 1 | 99.79 | `src/synapse_channel/core/message_auth.py` | 0 | 1 | 1 |
| 1 | 99.60 | `src/synapse_channel/core/outbound_send.py` | 0 | 1 | 1 |
| 1 | 99.44 | `src/synapse_channel/core/persistence_event_reads.py` | 0 | 1 | 1 |
| 1 | 99.69 | `src/synapse_channel/core/spend_pool.py` | 1 | 0 | 0 |
| 1 | 99.63 | `src/synapse_channel/git/githook.py` | 0 | 1 | 1 |
| 1 | 98.68 | `src/synapse_channel/hub_identity_paths.py` | 0 | 1 | 1 |
| 1 | 98.90 | `src/synapse_channel/mcp/wake_http.py` | 1 | 0 | 0 |
| 1 | 96.00 | `src/synapse_channel/parent_binding.py` | 0 | 1 | 1 |
| 1 | 99.32 | `src/synapse_channel/participants/pi_rpc.py` | 0 | 1 | 1 |
