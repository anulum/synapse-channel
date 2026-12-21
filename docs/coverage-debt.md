<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — files below 100 % real coverage
-->

# SYNAPSE CHANNEL main at 19c43925: files below 100 % real coverage

This page lists every file of SYNAPSE CHANNEL main below 100 % real coverage, as measured by the hosted coverage report.

- **Source:** `19c43925f97f37f5ef661dc2d1932910b79cabe0`.
- **Measured by:** the hosted combined Linux and Windows coverage report. [CI run 50364100084](https://github.com/anulum/synapse-channel/actions/runs/50364100084)
- **Report SHA-256:** `d14985128cf17ce1856006c7379480d9aff17fcde600dc68fa0ec8717f857982` for `coverage.json`.
- **Totals:** 99.94041 % covered.
  - Statements: 120800, of which 63 are missing.
  - Branches: 33592, of which 29 are missing and 15 are partial.
- **Files below 100 %:** 16.

Each publication updates this list from the complete hosted report. The
coverage floor rises through tests that exercise real behavior.

| Missing (lines + branches) | Covered % | File | Missing lines | Missing branches | Partial branches |
|---:|---:|---|---:|---:|---:|
| 25 | 80.91 | `src/synapse_channel/core/protected_write_mount_attributes.py` | 19 | 6 | 0 |
| 17 | 84.68 | `src/synapse_channel/core/protected_write_operator_socket.py` | 13 | 4 | 0 |
| 16 | 73.77 | `src/synapse_channel/core/protected_write_authority.py` | 15 | 1 | 1 |
| 13 | 80.00 | `src/synapse_channel/core/protected_write_listener.py` | 6 | 7 | 3 |
| 4 | 98.24 | `src/synapse_channel/core/handlers/operator_relay.py` | 2 | 2 | 2 |
| 2 | 98.36 | `src/synapse_channel/cli_service.py` | 2 | 0 | 0 |
| 2 | 99.51 | `src/synapse_channel/client/diagnostics.py` | 1 | 1 | 1 |
| 2 | 99.30 | `src/synapse_channel/core/handlers/planning.py` | 1 | 1 | 1 |
| 2 | 98.55 | `src/synapse_channel/core/private_dir.py` | 1 | 1 | 1 |
| 2 | 99.09 | `src/synapse_channel/core/tls.py` | 1 | 1 | 1 |
| 2 | 98.85 | `src/synapse_channel/opencode_composer_startup.py` | 1 | 1 | 1 |
| 1 | 98.97 | `src/synapse_channel/core/handlers/attachments.py` | 0 | 1 | 1 |
| 1 | 98.68 | `src/synapse_channel/hub_identity_paths.py` | 0 | 1 | 1 |
| 1 | 98.90 | `src/synapse_channel/mcp/wake_http.py` | 1 | 0 | 0 |
| 1 | 96.00 | `src/synapse_channel/parent_binding.py` | 0 | 1 | 1 |
| 1 | 98.30 | `src/synapse_channel/participants/routing_journal.py` | 0 | 1 | 1 |

## Defensive guards excluded with a reason

No real input reaches these guards, because another part of the code already
guarantees what they check. They are kept, never removed for coverage. Each one
carries a `pragma: no cover`, an entry in `tests/test_coverage_exclusion_ledger.py`
(`GUARD_INVARIANTS`, class `invariant-guard`), and a test in
`tests/test_guard_invariants.py` that proves its invariant. The hosted report
above predates them: from the next publication their lines count as excluded,
not missing.

| File | Guard | Why no input reaches it | Invariant test |
|---|---|---|---|
| `src/synapse_channel/cli_service.py` | `except (OSError, ConnectionClosed)` in `hub_answers` | `fetch_doctor_roster` turns refused, closed, non-HTTP and TLS-mismatched connections into `None`. An `OSError` of the event loop itself is a host condition the suite cannot fabricate. | `test_failed_hub_connections_reach_the_service_probe_as_none_not_an_error` |
| `src/synapse_channel/client/diagnostics.py` | `if not encrypted` in `check_sqlcipher_event_store` | With a key file, `connect_event_store` opens the store encrypted or raises; it never returns a plaintext connection. | `test_a_key_file_opens_a_store_encrypted_or_refuses_it` |
| `src/synapse_channel/core/handlers/operator_relay.py` | replayed or conflicting result without a response | A replay answers the stored response and a conflict a built one. The journal refuses to decode a stored response that is not a JSON object. | `test_replayed_and_conflicting_results_always_carry_an_object_response` |
| `src/synapse_channel/core/handlers/operator_relay.py` | mutation of neither application kind | The atomic runner hands back exactly what the mutation returned, and the relay's two atomic mutations are typed to return its two application kinds. | `test_an_inserted_or_uncommitted_result_carries_the_mutation_exactly` |
| `src/synapse_channel/core/handlers/planning.py` | keyed board operation outside atomic mode | The handler enters only with a journal and a non-empty `str(idem_key or "")`. The ledger keys on that same expression, so the atomic runner never answers `None` there. | `test_a_keyed_request_with_a_journal_always_runs_in_atomic_mode` |
| `src/synapse_channel/core/tls.py` | `if context is None` in `build_mutual_tls_server_ssl_context` | `build_server_ssl_context` answers `None` only without any TLS material. The mutual-TLS builder has already refused a missing certificate or key. | `test_a_certificate_and_key_always_give_a_server_context` |
| `src/synapse_channel/opencode_composer_startup.py` | `launch_nonce` that is not a string | `editor_environment` writes a fresh string nonce into `profile.json` just before the read, under the same probe lock. | `test_every_editor_environment_writes_a_fresh_string_launch_nonce` |
