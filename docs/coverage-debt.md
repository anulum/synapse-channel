<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — files below 100 % real coverage
-->

# SYNAPSE CHANNEL main at d79bee7a: files below 100 % real coverage

This page lists every file of SYNAPSE CHANNEL main below 100 % real coverage, as measured by the hosted coverage report.

- **Source:** `d79bee7a5135683aaaa00b2b39a1ad3772d403f9`.
- **Measured by:** the hosted combined Linux and Windows coverage report. [CI run 49019385374](https://github.com/anulum/synapse-channel/actions/runs/49019385374)
- **Report SHA-256:** `e1059820752bc34ed41735d8c16c695e7a8335116b6124a194ef10cda19d8472` for `coverage.json`.
- **Totals:** 99.89587 % covered.
  - Statements: 119462, of which 95 are missing.
  - Branches: 33234, of which 64 are missing and 50 are partial.
- **Files below 100 %:** 56.

Each publication updates this list from the complete hosted report. The
coverage floor rises through tests that exercise real behavior.

| Missing (lines + branches) | Covered % | File | Missing lines | Missing branches | Partial branches |
|---:|---:|---|---:|---:|---:|
| 25 | 80.92 | `src/synapse_channel/core/protected_write_mount_attributes.py` | 19 | 6 | 0 |
| 17 | 84.68 | `src/synapse_channel/core/protected_write_operator_socket.py` | 13 | 4 | 0 |
| 16 | 73.77 | `src/synapse_channel/core/protected_write_authority.py` | 15 | 1 | 1 |
| 13 | 80.00 | `src/synapse_channel/core/protected_write_listener.py` | 6 | 7 | 3 |
| 4 | 97.47 | `src/synapse_channel/adapter_custody_files.py` | 2 | 2 | 2 |
| 4 | 98.25 | `src/synapse_channel/core/handlers/operator_relay.py` | 2 | 2 | 2 |
| 4 | 97.69 | `src/synapse_channel/core/protected_write_kernel_boundary.py` | 3 | 1 | 1 |
| 4 | 96.64 | `src/synapse_channel/core/wasm_sandbox.py` | 3 | 1 | 1 |
| 3 | 99.28 | `src/synapse_channel/git/semantic_diff.py` | 1 | 2 | 2 |
| 2 | 99.08 | `src/synapse_channel/agent_tmux.py` | 1 | 1 | 1 |
| 2 | 97.50 | `src/synapse_channel/benchmark/scorecard.py` | 1 | 1 | 1 |
| 2 | 96.23 | `src/synapse_channel/cli_a2a_interop.py` | 1 | 1 | 1 |
| 2 | 98.68 | `src/synapse_channel/cli_participants.py` | 1 | 1 | 1 |
| 2 | 99.07 | `src/synapse_channel/cli_sandbox.py` | 1 | 1 | 1 |
| 2 | 98.36 | `src/synapse_channel/cli_service.py` | 2 | 0 | 0 |
| 2 | 99.51 | `src/synapse_channel/client/diagnostics.py` | 1 | 1 | 1 |
| 2 | 99.61 | `src/synapse_channel/core/aef_verification.py` | 1 | 1 | 1 |
| 2 | 99.31 | `src/synapse_channel/core/handlers/planning.py` | 1 | 1 | 1 |
| 2 | 97.50 | `src/synapse_channel/core/handlers/release_receipt_binding.py` | 0 | 2 | 2 |
| 2 | 99.19 | `src/synapse_channel/core/hub_identity_gate.py` | 2 | 0 | 0 |
| 2 | 98.90 | `src/synapse_channel/core/message_auth_durable.py` | 2 | 0 | 0 |
| 2 | 98.55 | `src/synapse_channel/core/private_dir.py` | 1 | 1 | 1 |
| 2 | 96.08 | `src/synapse_channel/core/protected_write_subtree_stop.py` | 1 | 1 | 1 |
| 2 | 99.10 | `src/synapse_channel/core/review_feedback.py` | 1 | 1 | 1 |
| 2 | 99.10 | `src/synapse_channel/core/tls.py` | 1 | 1 | 1 |
| 2 | 99.57 | `src/synapse_channel/host_sessions_accounting.py` | 2 | 0 | 0 |
| 2 | 99.26 | `src/synapse_channel/kimi_hook_config_file.py` | 2 | 0 | 0 |
| 2 | 98.85 | `src/synapse_channel/opencode_composer_startup.py` | 1 | 1 | 1 |
| 2 | 99.25 | `src/synapse_channel/participants/provider_route.py` | 1 | 1 | 1 |
| 2 | 97.18 | `src/synapse_channel/setup_inspector.py` | 1 | 1 | 1 |
| 2 | 98.91 | `src/synapse_channel/waker_service.py` | 1 | 1 | 1 |
| 1 | 99.34 | `src/synapse_channel/a2a_client.py` | 0 | 1 | 1 |
| 1 | 99.26 | `src/synapse_channel/a2a_events.py` | 0 | 1 | 1 |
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
| 1 | 99.56 | `src/synapse_channel/opencode_composer_probe.py` | 1 | 0 | 0 |
| 1 | 96.00 | `src/synapse_channel/parent_binding.py` | 0 | 1 | 1 |
| 1 | 99.32 | `src/synapse_channel/participants/pi_rpc.py` | 0 | 1 | 1 |
| 1 | 98.31 | `src/synapse_channel/participants/routing_journal.py` | 0 | 1 | 1 |
| 1 | 99.45 | `src/synapse_channel/safe_webhook_transport.py` | 1 | 0 | 0 |
