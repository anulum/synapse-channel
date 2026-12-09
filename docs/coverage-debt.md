<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — files below 100 % real coverage
-->

# SYNAPSE CHANNEL main at eddd00b0: files below 100 % real coverage

This page lists every file of SYNAPSE CHANNEL main below 100 % real coverage, as measured by the hosted coverage report.

- **Source:** `eddd00b09b4fdb9e4d7756805ed384a4efa9aad2`.
- **Measured by:** the hosted combined Linux and Windows coverage report. [CI run 48333913098](https://github.com/anulum/synapse-channel/actions/runs/48333913098)
- **Report SHA-256:** `b5a1953e96994355fa0b9fdcd8c5c0e9fdcb79eb29be6a8a306710aefee327a4` for `coverage.json`.
- **Totals:** 99.75781 % covered.
  - Statements: 118782, of which 211 are missing.
  - Branches: 33166, of which 157 are missing and 141 are partial.
- **Files below 100 %:** 97.

Each publication updates this list from the complete hosted report. The
coverage floor rises through tests that exercise real behavior.

| Missing (lines + branches) | Covered % | File | Missing lines | Missing branches | Partial branches |
|---:|---:|---|---:|---:|---:|
| 25 | 80.92 | `src/synapse_channel/core/protected_write_mount_attributes.py` | 19 | 6 | 0 |
| 17 | 84.68 | `src/synapse_channel/core/protected_write_operator_socket.py` | 13 | 4 | 0 |
| 16 | 94.12 | `src/synapse_channel/a2a_grpc.py` | 11 | 5 | 5 |
| 16 | 73.77 | `src/synapse_channel/core/protected_write_authority.py` | 15 | 1 | 1 |
| 13 | 94.84 | `src/synapse_channel/cli_integration_catalog.py` | 9 | 4 | 4 |
| 13 | 80.00 | `src/synapse_channel/core/protected_write_listener.py` | 6 | 7 | 3 |
| 11 | 92.52 | `src/synapse_channel/cli_claude_plugin.py` | 5 | 6 | 6 |
| 11 | 97.37 | `src/synapse_channel/client/provider_http.py` | 4 | 7 | 7 |
| 10 | 97.33 | `src/synapse_channel/core/delivery_replay.py` | 6 | 4 | 4 |
| 10 | 95.69 | `src/synapse_channel/opencode_adapter_files.py` | 4 | 6 | 4 |
| 10 | 94.85 | `src/synapse_channel/participants/opencode_api.py` | 6 | 4 | 4 |
| 9 | 97.90 | `src/synapse_channel/core/delivery_persistence.py` | 3 | 6 | 6 |
| 8 | 94.70 | `src/synapse_channel/adapter_custody_files.py` | 4 | 4 | 4 |
| 7 | 97.35 | `src/synapse_channel/core/aef_emission.py` | 3 | 4 | 4 |
| 7 | 96.98 | `src/synapse_channel/core/hub_connection.py` | 5 | 2 | 2 |
| 6 | 89.47 | `src/synapse_channel/pane_bridge_wait.py` | 6 | 0 | 0 |
| 5 | 97.52 | `src/synapse_channel/core/attention_store.py` | 2 | 3 | 3 |
| 5 | 95.65 | `src/synapse_channel/hub_inbox.py` | 2 | 3 | 3 |
| 5 | 97.54 | `src/synapse_channel/kimi_hook_config_file.py` | 4 | 1 | 1 |
| 4 | 98.67 | `src/synapse_channel/agent_tmux_wait.py` | 3 | 1 | 1 |
| 4 | 93.65 | `src/synapse_channel/client/agent_delivery.py` | 2 | 2 | 2 |
| 4 | 98.02 | `src/synapse_channel/core/aef_legacy_mapping.py` | 1 | 3 | 3 |
| 4 | 98.25 | `src/synapse_channel/core/handlers/operator_relay.py` | 2 | 2 | 2 |
| 4 | 97.69 | `src/synapse_channel/core/protected_write_kernel_boundary.py` | 3 | 1 | 1 |
| 4 | 96.49 | `src/synapse_channel/core/wasm_sandbox.py` | 3 | 1 | 1 |
| 4 | 97.93 | `src/synapse_channel/file_claim_guard.py` | 3 | 1 | 1 |
| 4 | 96.52 | `src/synapse_channel/opencode_composer.py` | 3 | 1 | 1 |
| 4 | 96.85 | `src/synapse_channel/opencode_composer_files.py` | 2 | 2 | 2 |
| 4 | 96.77 | `src/synapse_channel/participants/headless_opencode.py` | 4 | 0 | 0 |
| 4 | 97.18 | `src/synapse_channel/participants/opencode_stream.py` | 1 | 3 | 3 |
| 4 | 96.67 | `src/synapse_channel/shell_integration.py` | 3 | 1 | 1 |
| 3 | 97.46 | `src/synapse_channel/a2a_outbound_response.py` | 2 | 1 | 1 |
| 3 | 98.85 | `src/synapse_channel/cli_git.py` | 3 | 0 | 0 |
| 3 | 98.49 | `src/synapse_channel/cli_opencode_adapter.py` | 1 | 2 | 2 |
| 3 | 96.94 | `src/synapse_channel/core/delivery_ownership.py` | 1 | 2 | 2 |
| 3 | 99.44 | `src/synapse_channel/core/handlers/delivery_modes.py` | 0 | 3 | 3 |
| 3 | 98.96 | `src/synapse_channel/core/handlers/planning.py` | 1 | 2 | 2 |
| 3 | 99.17 | `src/synapse_channel/core/multihub_fold.py` | 1 | 2 | 2 |
| 3 | 99.28 | `src/synapse_channel/git/semantic_diff.py` | 1 | 2 | 2 |
| 3 | 98.68 | `src/synapse_channel/opencode_composer_probe.py` | 2 | 1 | 1 |
| 2 | 99.08 | `src/synapse_channel/agent_tmux.py` | 1 | 1 | 1 |
| 2 | 97.50 | `src/synapse_channel/benchmark/scorecard.py` | 1 | 1 | 1 |
| 2 | 99.16 | `src/synapse_channel/cli.py` | 2 | 0 | 0 |
| 2 | 96.15 | `src/synapse_channel/cli_a2a_interop.py` | 1 | 1 | 1 |
| 2 | 99.47 | `src/synapse_channel/cli_causality.py` | 1 | 1 | 1 |
| 2 | 98.68 | `src/synapse_channel/cli_participants.py` | 1 | 1 | 1 |
| 2 | 99.06 | `src/synapse_channel/cli_sandbox.py` | 1 | 1 | 1 |
| 2 | 98.35 | `src/synapse_channel/cli_service.py` | 2 | 0 | 0 |
| 2 | 99.51 | `src/synapse_channel/client/diagnostics.py` | 1 | 1 | 1 |
| 2 | 99.61 | `src/synapse_channel/core/aef_verification.py` | 1 | 1 | 1 |
| 2 | 98.68 | `src/synapse_channel/core/compute_credit.py` | 1 | 1 | 1 |
| 2 | 98.82 | `src/synapse_channel/core/entitlement_store.py` | 2 | 0 | 0 |
| 2 | 98.41 | `src/synapse_channel/core/handlers/inbox.py` | 1 | 1 | 1 |
| 2 | 97.50 | `src/synapse_channel/core/handlers/release_receipt_binding.py` | 0 | 2 | 2 |
| 2 | 99.19 | `src/synapse_channel/core/hub_identity_gate.py` | 2 | 0 | 0 |
| 2 | 98.76 | `src/synapse_channel/core/mailbox_layout_schema.py` | 1 | 1 | 1 |
| 2 | 98.90 | `src/synapse_channel/core/message_auth_durable.py` | 2 | 0 | 0 |
| 2 | 98.55 | `src/synapse_channel/core/private_dir.py` | 1 | 1 | 1 |
| 2 | 96.08 | `src/synapse_channel/core/protected_write_subtree_stop.py` | 1 | 1 | 1 |
| 2 | 99.10 | `src/synapse_channel/core/review_feedback.py` | 1 | 1 | 1 |
| 2 | 99.10 | `src/synapse_channel/core/tls.py` | 1 | 1 | 1 |
| 2 | 99.44 | `src/synapse_channel/ergonomics.py` | 1 | 1 | 1 |
| 2 | 99.03 | `src/synapse_channel/git/semantic_claim_suggest.py` | 1 | 1 | 1 |
| 2 | 99.57 | `src/synapse_channel/host_sessions_accounting.py` | 2 | 0 | 0 |
| 2 | 99.12 | `src/synapse_channel/host_sessions_proc.py` | 2 | 0 | 0 |
| 2 | 96.72 | `src/synapse_channel/machine_identity.py` | 1 | 1 | 1 |
| 2 | 95.45 | `src/synapse_channel/mcp/inbox_page.py` | 1 | 1 | 1 |
| 2 | 98.85 | `src/synapse_channel/opencode_composer_startup.py` | 1 | 1 | 1 |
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
| 1 | 98.78 | `src/synapse_channel/core/allowance_alert_receipts.py` | 0 | 1 | 1 |
| 1 | 98.77 | `src/synapse_channel/core/feed_retention.py` | 0 | 1 | 1 |
| 1 | 98.98 | `src/synapse_channel/core/handlers/attachments.py` | 0 | 1 | 1 |
| 1 | 99.62 | `src/synapse_channel/core/hub_clients.py` | 0 | 1 | 1 |
| 1 | 99.74 | `src/synapse_channel/core/ledger.py` | 0 | 1 | 1 |
| 1 | 99.79 | `src/synapse_channel/core/message_auth.py` | 0 | 1 | 1 |
| 1 | 99.60 | `src/synapse_channel/core/outbound_send.py` | 0 | 1 | 1 |
| 1 | 99.44 | `src/synapse_channel/core/persistence_event_reads.py` | 0 | 1 | 1 |
| 1 | 99.69 | `src/synapse_channel/core/spend_pool.py` | 1 | 0 | 0 |
| 1 | 99.77 | `src/synapse_channel/dashboard.py` | 0 | 1 | 1 |
| 1 | 99.63 | `src/synapse_channel/git/githook.py` | 0 | 1 | 1 |
| 1 | 98.68 | `src/synapse_channel/hub_identity_paths.py` | 0 | 1 | 1 |
| 1 | 98.90 | `src/synapse_channel/mcp/wake_http.py` | 1 | 0 | 0 |
| 1 | 96.00 | `src/synapse_channel/parent_binding.py` | 0 | 1 | 1 |
| 1 | 99.32 | `src/synapse_channel/participants/pi_rpc.py` | 0 | 1 | 1 |
| 1 | 98.31 | `src/synapse_channel/participants/routing_journal.py` | 0 | 1 | 1 |
| 1 | 99.45 | `src/synapse_channel/safe_webhook_transport.py` | 1 | 0 | 0 |
