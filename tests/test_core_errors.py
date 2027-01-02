# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — error-taxonomy base, frozen code registry, and drift gate
"""The error taxonomy: base behaviour, the frozen code registry, and drift.

Three layers of protection:

1. **Base contract** — a subclass must declare its own snake_case ``code`` at
   class-definition time, and :func:`~synapse_channel.core.errors.error_code`
   classifies foreign exceptions as ``""``.
2. **Frozen registry** — the full class-to-code map is pinned here the same
   way the wire-surface freeze pins message fields: a released code never
   changes meaning and is never reused, so renaming or re-coding a class must
   consciously edit this file.
3. **Drift gate** — an AST sweep over ``src/`` (no imports, so optional
   dependencies cannot mask it) refuses any ``*Error`` class that does not
   join the taxonomy, keeping future modules from quietly regressing to bare
   built-in exceptions.

Legacy compatibility is asserted per class: every re-based exception is still
an instance of its historical built-in base, so pre-existing ``except``
clauses keep catching exactly what they caught before the taxonomy landed.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import get_args
from urllib.error import URLError

import pytest

from synapse_channel.core.errors import SynapseError, error_code
from synapse_channel.setup_authorization import SetupAuthorizationError, validate_setup_plan
from synapse_channel.setup_contract import SetupErrorCode
from synapse_channel.setup_executor import SetupExecutionError
from synapse_channel.setup_ledger import SetupLedgerError
from synapse_channel.setup_verification import SetupVerificationError
from synapse_channel.setup_verifier import VerificationProbeError

_SRC = Path(__file__).resolve().parent.parent / "src" / "synapse_channel"

# ---------------------------------------------------------------------------
# The frozen registry: class name -> (module, code, legacy base).
# A row may be ADDED for a new error class; an existing row must never change.
# ---------------------------------------------------------------------------
FROZEN_ERROR_CODES: dict[str, tuple[str, str, type[BaseException]]] = {
    "AllowanceAccountMismatchError": (
        "synapse_channel.core.allowance_ledger",
        "allowance_account_mismatch",
        ValueError,
    ),
    "AllowanceAlertError": ("synapse_channel.core.allowance_alerts", "allowance_alert", ValueError),
    "AllowanceFingerprintError": (
        "synapse_channel.core.allowance_fingerprint",
        "allowance_fingerprint",
        ValueError,
    ),
    "AllowanceSnapshotError": (
        "synapse_channel.core.allowance_snapshot",
        "allowance_snapshot",
        ValueError,
    ),
    "AllowanceReadError": (
        "synapse_channel.participants.allowance_read",
        "allowance_read",
        RuntimeError,
    ),
    "CatalogueError": (
        "synapse_channel.participants.model_catalogue",
        "model_catalogue",
        ValueError,
    ),
    "RoutingError": ("synapse_channel.participants.routing_policy", "model_routing", ValueError),
    "GuardrailRecordError": (
        "synapse_channel.core.guardrail_record",
        "guardrail_record",
        ValueError,
    ),
    "GuardrailError": ("synapse_channel.guardrail_text", "guardrail_input", ValueError),
    "CheckError": ("synapse_channel.guardrail_text", "guardrail_check", ValueError),
    "InvalidSeatReferenceError": (
        "synapse_channel.operations.seat_model_policy",
        "invalid_seat_model_reference",
        ValueError,
    ),
    "SeatModelRefusalError": (
        "synapse_channel.operations.seat_model_policy",
        "seat_model_refusal",
        ValueError,
    ),
    "RegistryForkError": (
        "synapse_channel.mcp_registry_state",
        "mcp_registry_fork",
        ValueError,
    ),
    "AdapterCustodyError": (
        "synapse_channel.adapter_custody_files",
        "adapter_custody",
        ValueError,
    ),
    "ComposerError": (
        "synapse_channel.opencode_composer_files",
        "native_composer",
        ValueError,
    ),
    "WakeLedgerError": ("synapse_channel.mcp.wake_pointer", "mcp_wake_ledger", RuntimeError),
    "NativeSessionError": (
        "synapse_channel.mcp.native_session",
        "mcp_native_session",
        ValueError,
    ),
    "AuthorisationIntentError": (
        "synapse_channel.core.authorisation_intent",
        "authorisation_intent",
        ValueError,
    ),
    "PriorReleaseUnconfirmedError": (
        "synapse_channel.mcp.release_confirmation",
        "mcp_prior_release_unconfirmed",
        RuntimeError,
    ),
    "LaunchRecordError": ("synapse_channel.launch_record", "launch_record", ValueError),
    "ReceiptProjectionError": (
        "synapse_channel.core.persistence_receipt_view",
        "receipt_projection",
        RuntimeError,
    ),
    "DashboardCausalityInputError": (
        "synapse_channel.dashboard_store_feeds",
        "dashboard_causality_input",
        ValueError,
    ),
    "DashboardCausalityTaskNotFoundError": (
        "synapse_channel.dashboard_store_feeds",
        "dashboard_causality_task_not_found",
        ValueError,
    ),
    "AttachmentError": (
        "synapse_channel.core.attachment_store",
        "attachment",
        ValueError,
    ),
    "TokenSetError": ("synapse_channel.core.token_set", "token_set_invalid", ValueError),
    "ServiceGrantsError": (
        "synapse_channel.core.service_grants",
        "service_grants_invalid",
        ValueError,
    ),
    "BackupError": (
        "synapse_channel.core.backup_manifest",
        "backup_manifest",
        ValueError,
    ),
    "CellIdentityError": (
        "synapse_channel.core.cell_identity",
        "cell_identity",
        ValueError,
    ),
    "MessageAuthKeySetError": (
        "synapse_channel.core.message_auth_key_set",
        "message_auth_key_set_invalid",
        ValueError,
    ),
    "MissingClassifiedTableError": (
        "synapse_channel.core.hub_store_classification",
        "missing_classified_table",
        ValueError,
    ),
    "FrameCanonicalError": (
        "synapse_channel.core.frame_canonical",
        "frame_canonical_invalid",
        ValueError,
    ),
    "UnclassifiedTableError": (
        "synapse_channel.core.hub_store_classification",
        "unclassified_table",
        ValueError,
    ),
    "UnsupportedProtectedWriteHistoryError": (
        "synapse_channel.core.journal",
        "unsupported_protected_write_history",
        RuntimeError,
    ),
    "ProtectedWriteJsonError": (
        "synapse_channel.core.protected_write_json",
        "protected_write_json",
        ValueError,
    ),
    "ProtectedWriteOperationsError": (
        "synapse_channel.core.protected_write_operations",
        "protected_write_operations",
        ValueError,
    ),
    "ProtectedWriteProposalError": (
        "synapse_channel.core.protected_write_proposal",
        "protected_write_proposal",
        ValueError,
    ),
    "ProtectedWriteRequestError": (
        "synapse_channel.core.protected_write_request",
        "protected_write_request",
        ValueError,
    ),
    "ProtectedWriteRefusalError": (
        "synapse_channel.core.protected_write_refusal",
        "protected_write_refusal",
        ValueError,
    ),
    "ProtectedWriteResultError": (
        "synapse_channel.core.protected_write_result",
        "protected_write_result",
        ValueError,
    ),
    "HttpConfigError": (
        "synapse_channel.mcp.http_config",
        "mcp_http_config",
        ValueError,
    ),
    "AppTaskError": ("synapse_channel.core.app_tasks", "app_task", ValueError),
    "AttentionStoreError": ("synapse_channel.core.attention_store", "attention_store", ValueError),
    "CodexPackageError": ("synapse_channel.codex_mcp_package", "codex_package", ValueError),
    "ComputeCreditError": ("synapse_channel.core.compute_credit", "compute_credit", ValueError),
    "EntitlementError": ("synapse_channel.core.entitlements", "entitlement", ValueError),
    "EntitlementStoreError": (
        "synapse_channel.core.entitlement_store",
        "entitlement_store",
        ValueError,
    ),
    "PiRpcError": ("synapse_channel.participants.pi_rpc", "pi_rpc", ValueError),
    "JSONDepthError": ("synapse_channel.core.protocol", "json_depth", ValueError),
    "ProviderHTTPError": ("synapse_channel.client.provider_http", "provider_http", RuntimeError),
    "ReviewFeedbackError": ("synapse_channel.core.review_feedback", "review_feedback", ValueError),
    "VerdictRecordError": ("synapse_channel.core.verdict_records", "verdict_record", ValueError),
    "ClaudePluginInstallError": (
        "synapse_channel.claude_plugin_install",
        "claude_plugin_install",
        ValueError,
    ),
    "ProposalError": (
        "synapse_channel.participants.claim_parse",
        "claim_proposal",
        ValueError,
    ),
    "MirrorVersionError": ("synapse_channel.fleet_mirror_contract", "mirror_version", ValueError),
    "SetupAuthorizationError": (
        "synapse_channel.setup_authorization",
        "authorization_failed",
        ValueError,
    ),
    "SetupExecutionError": (
        "synapse_channel.setup_executor",
        "application_effect_failed",
        ValueError,
    ),
    "SetupLedgerError": (
        "synapse_channel.setup_ledger",
        "authorization_ledger_unavailable",
        ValueError,
    ),
    "SetupVerificationError": (
        "synapse_channel.setup_verification",
        "verification_planning_failed",
        ValueError,
    ),
    "VerificationProbeError": (
        "synapse_channel.setup_verifier",
        "verification_probe",
        RuntimeError,
    ),
    "OperationRefusedError": (
        "synapse_channel.operations.catalogue",
        "operation_refused",
        LookupError,
    ),
    "OperationSpecError": (
        "synapse_channel.operations.spec",
        "operation_spec",
        ValueError,
    ),
    "OwnSessionError": (
        "synapse_channel.terminal_label_tmux",
        "terminal_label_own_session",
        RuntimeError,
    ),
    "ProfileError": (
        "synapse_channel.terminal_label",
        "terminal_label_profile",
        ValueError,
    ),
    "ProjectionError": (
        "synapse_channel.operations.projection",
        "projection_failed",
        ValueError,
    ),
    "SeatRegisterError": (
        "synapse_channel.native_seat_register",
        "native_seat_register",
        ValueError,
    ),
    "ServiceCommandTimeoutError": (
        "synapse_channel.service_setup",
        "service_command_timeout",
        RuntimeError,
    ),
    "ServiceQueryError": (
        "synapse_channel.service_dependencies",
        "service_query",
        RuntimeError,
    ),
    "WakeMarkError": ("synapse_channel.wake_marks", "wake_mark", ValueError),
    "WakerConfigError": ("synapse_channel.waker_config", "waker_config", ValueError),
    "WakerLockError": ("synapse_channel.waker_lock", "waker_lock", ValueError),
    "HubWriterLockError": (
        "synapse_channel.hub_writer_lock",
        "hub_writer_lock",
        RuntimeError,
    ),
    "ContractError": ("synapse_channel.git.contract_conflicts", "contract", ValueError),
    "QualificationBundleError": (
        "synapse_channel.operations.qualification_bundle",
        "qualification_bundle",
        ValueError,
    ),
    "RunJournalError": ("synapse_channel.operations.runner_journal", "run_journal", ValueError),
    "WorkStateError": ("synapse_channel.work_state", "work_state", ValueError),
    "WakerTransitionError": ("synapse_channel.waker_transition", "waker_transition", ValueError),
    "A2AClientError": (
        "synapse_channel.a2a_client",
        "a2a_client",
        RuntimeError,
    ),
    "A2AConflictError": (
        "synapse_channel.a2a_errors",
        "a2a_conflict",
        ValueError,
    ),
    "A2AError": ("synapse_channel.a2a_errors", "a2a", ValueError),
    "A2AInteropTraceError": (
        "synapse_channel.a2a_interop_trace",
        "a2a_interop_trace",
        RuntimeError,
    ),
    "A2ANotFoundError": (
        "synapse_channel.a2a_errors",
        "a2a_not_found",
        ValueError,
    ),
    "A2APlaintextBearerError": (
        "synapse_channel.a2a_credentials",
        "a2a_plaintext_bearer",
        ValueError,
    ),
    "A2AReceiptWriteError": (
        "synapse_channel.a2a_outbound_response",
        "a2a_receipt_write",
        RuntimeError,
    ),
    "A2AResponseShapeError": (
        "synapse_channel.a2a_outbound_response",
        "a2a_response_shape",
        ValueError,
    ),
    "A2AQuotaError": ("synapse_channel.a2a_errors", "a2a_quota", ValueError),
    "A2AStoreError": ("synapse_channel.a2a_errors", "a2a_store", ValueError),
    "A2AValidationError": (
        "synapse_channel.a2a_errors",
        "a2a_validation",
        ValueError,
    ),
    "AefCanonicalizationError": (
        "synapse_channel.core.aef_canonical",
        "aef_canonicalization",
        ValueError,
    ),
    "AefDomainError": (
        "synapse_channel.core.aef_domain",
        "aef_domain",
        ValueError,
    ),
    "AefEmissionError": (
        "synapse_channel.core.aef_emission",
        "aef_emission",
        ValueError,
    ),
    "AefInputError": ("synapse_channel.cli_aef", "aef_input", ValueError),
    "AefTrustFileError": (
        "synapse_channel.core.aef_trust_file",
        "aef_trust_file",
        ValueError,
    ),
    "AefLegacyMappingError": (
        "synapse_channel.core.aef_legacy_mapping",
        "aef_legacy_mapping",
        ValueError,
    ),
    "AefOutboxError": (
        "synapse_channel.core.aef_outbox",
        "aef_outbox",
        RuntimeError,
    ),
    "AefTimestampError": (
        "synapse_channel.core.aef_time",
        "aef_timestamp",
        ValueError,
    ),
    "AclError": ("synapse_channel.core.acl", "acl", ValueError),
    "ApprovalLoadPolicyError": (
        "synapse_channel.core.approval_load_policy",
        "approval_load_policy",
        ValueError,
    ),
    "AgyClaimGuardError": (
        "synapse_channel.agy_claim_guard",
        "agy_claim_guard",
        RuntimeError,
    ),
    "AntiRollbackError": ("synapse_channel.core.merkle_checkpoint", "anti_rollback", Exception),
    "CheckpointAnchorBlockedError": (
        "synapse_channel.core.merkle_checkpoint",
        "checkpoint_anchor_blocked",
        RuntimeError,
    ),
    "ChildSetupError": ("synapse_channel.seat_hold", "seat_child_setup", RuntimeError),
    "CollectError": ("synapse_channel.session_ledger_collect", "ledger_collect", Exception),
    "HubGraceError": ("synapse_channel.restore_grace", "restore_hub_grace", Exception),
    "LedgerError": ("synapse_channel.session_ledger", "session_ledger", Exception),
    "RestoreBusyError": ("synapse_channel.restore_run", "restore_busy", Exception),
    "ApplyPatchPathError": ("synapse_channel.apply_patch_paths", "apply_patch_path", ValueError),
    "AtRestBindError": ("synapse_channel.core.at_rest_guard", "at_rest_bind", RuntimeError),
    "AutoActionStoreError": (
        "synapse_channel.participants.auto_action_store",
        "auto_action_store",
        Exception,
    ),
    "BoundedReadError": ("synapse_channel.core.http_response", "bounded_read", ValueError),
    "CapabilityCardSigningError": (
        "synapse_channel.core.capability_card_signing",
        "capability_card_signing",
        ValueError,
    ),
    "CapabilityCardTrustError": (
        "synapse_channel.core.capability_card_trust",
        "capability_card_trust",
        ValueError,
    ),
    "ClaimCoverageError": (
        "synapse_channel.git.claim_coverage",
        "claim_coverage",
        RuntimeError,
    ),
    "ClaimCheckConfigError": (
        "synapse_channel.git.claim_check_context",
        "claim_check_config",
        RuntimeError,
    ),
    "ClaimForwardError": (
        "synapse_channel.core.multihub_claim_transport",
        "claim_forward",
        RuntimeError,
    ),
    "ClaimForwardTimeoutError": (
        "synapse_channel.core.multihub_claim_transport",
        "claim_forward_timeout",
        RuntimeError,
    ),
    "ClaimGuardError": (
        "synapse_channel.claude_claim_guard",
        "claude_claim_guard",
        RuntimeError,
    ),
    "ClaimStateError": (
        "synapse_channel.claim_state",
        "claim_state",
        RuntimeError,
    ),
    "ClaimWireError": ("synapse_channel.core.multihub_claim_wire", "claim_wire", ValueError),
    "CodexClaimGuardError": (
        "synapse_channel.codex_claim_guard",
        "codex_claim_guard",
        RuntimeError,
    ),
    "DeadLetterForwardError": (
        "synapse_channel.core.dead_letter_forwarding",
        "dead_letter_forward",
        RuntimeError,
    ),
    "DeadLetterForwardingWireError": (
        "synapse_channel.core.dead_letter_forwarding",
        "dead_letter_forwarding_wire",
        ValueError,
    ),
    "DeliberationError": (
        "synapse_channel.core.deliberation",
        "deliberation",
        ValueError,
    ),
    "FederationDoctorError": (
        "synapse_channel.cli_doctor_federation",
        "federation_doctor",
        RuntimeError,
    ),
    "FederationFetchError": (
        "synapse_channel.core.federation_fetch",
        "federation_fetch",
        RuntimeError,
    ),
    "FederationRotationError": (
        "synapse_channel.core.federation_rotation",
        "federation_rotation",
        ValueError,
    ),
    "FederationStoreError": (
        "synapse_channel.core.federation_store",
        "federation_store",
        ValueError,
    ),
    "FederationWireError": ("synapse_channel.core.federation_wire", "federation_wire", ValueError),
    "FileClaimGuardError": (
        "synapse_channel.file_claim_guard",
        "file_claim_guard",
        RuntimeError,
    ),
    "GeminiClaimGuardError": (
        "synapse_channel.gemini_claim_guard",
        "gemini_claim_guard",
        RuntimeError,
    ),
    "GitError": ("synapse_channel.git.gitclaim", "git", RuntimeError),
    "GrokClaimGuardError": (
        "synapse_channel.grok_claim_guard",
        "grok_claim_guard",
        RuntimeError,
    ),
    "GuardEvidenceError": (
        "synapse_channel.core.guard_evidence",
        "guard_evidence",
        ValueError,
    ),
    "NativeMessageError": (
        "synapse_channel.core.native_message",
        "native_message",
        ValueError,
    ),
    "HubTLSConfigError": ("synapse_channel.core.tls", "hub_tls_config", ValueError),
    "HybridKeyError": ("synapse_channel.core.hybrid_keys", "hybrid_key_invalid", ValueError),
    "IdentityBindingError": (
        "synapse_channel.core.identity_binding",
        "identity_binding",
        ValueError,
    ),
    "IdentityError": ("synapse_channel.core.identity", "identity", ValueError),
    "IdentityKeyError": ("synapse_channel.core.identity_keys", "identity_key", ValueError),
    "GitSigningKeyError": (
        "synapse_channel.core.git_signing_keys",
        "git_signing_key",
        ValueError,
    ),
    "InsecureBindError": ("synapse_channel.core.hub_exposure", "insecure_bind", RuntimeError),
    "KimiClaimGuardError": (
        "synapse_channel.kimi_claim_guard",
        "kimi_claim_guard",
        RuntimeError,
    ),
    "KimiHookConfigFileError": (
        "synapse_channel.kimi_hook_config_file",
        "kimi_hook_config_file",
        ValueError,
    ),
    "KimiHookInstallerError": (
        "synapse_channel.kimi_hook_installer",
        "kimi_hook_installer",
        ValueError,
    ),
    "MailboxHandoverError": (
        "synapse_channel.core.mailbox_handover",
        "mailbox_handover",
        ValueError,
    ),
    "MailboxCustodianError": (
        "synapse_channel.core.mailbox_custodians",
        "mailbox_custodian",
        ValueError,
    ),
    "McpAccessError": ("synapse_channel.core.mcp_outbound", "mcp_access", PermissionError),
    "McpToolDescriptorError": (
        "synapse_channel.core.mcp_outbound",
        "mcp_tool_descriptor",
        PermissionError,
    ),
    "McpInputRequiredError": (
        "synapse_channel.core.mcp_outbound",
        "mcp_input_required",
        PermissionError,
    ),
    "AttemptMarkerError": (
        "synapse_channel.core.attempt_markers",
        "attempt_marker",
        ValueError,
    ),
    "OperationAttemptError": (
        "synapse_channel.core.operation_attempts",
        "operation_attempt",
        ValueError,
    ),
    "OperationStopError": (
        "synapse_channel.core.operation_stops",
        "operation_stop",
        ValueError,
    ),
    "OperationLevelError": (
        "synapse_channel.core.operation_levels",
        "operation_level",
        ValueError,
    ),
    "LevelCriteriaError": (
        "synapse_channel.core.operation_level_criteria",
        "level_criteria",
        ValueError,
    ),
    "LocalEndpointError": (
        "synapse_channel.client.local_endpoints",
        "local_endpoint",
        ValueError,
    ),
    "GateConfigError": ("synapse_channel.mcp.gate_config", "mcp_gate_config", ValueError),
    "SeatTokenError": (
        "synapse_channel.mcp.gate_config",
        "mcp_gate_seat_token",
        RuntimeError,
    ),
    "EffectSuiteKeyError": (
        "synapse_channel.effect_suite.record",
        "effect_suite_key",
        ValueError,
    ),
    "SuiteSessionError": (
        "synapse_channel.effect_suite.session",
        "effect_suite_session",
        RuntimeError,
    ),
    "OperationRecordError": (
        "synapse_channel.core.operation_records",
        "operation_record",
        ValueError,
    ),
    "GenerationChainError": (
        "synapse_channel.core.generation_chain",
        "generation_chain",
        ValueError,
    ),
    "GenerationChainCorruptionError": (
        "synapse_channel.core.generation_chain",
        "generation_chain_corrupt",
        ValueError,
    ),
    "McpConfigError": ("synapse_channel.core.mcp_outbound", "mcp_config", ValueError),
    "McpDependencyError": (
        "synapse_channel.core.mcp_outbound",
        "mcp_dependency",
        RuntimeError,
    ),
    "McpGitClaimError": ("synapse_channel.mcp.git_claim", "mcp_git_claim", RuntimeError),
    "McpToolError": ("synapse_channel.core.mcp_outbound", "mcp_tool", RuntimeError),
    "MemoryRecallInputError": (
        "synapse_channel.core.memory_projection",
        "memory_recall_input",
        ValueError,
    ),
    "NoHubReplyError": ("synapse_channel.mcp.reply_exchange", "mcp_no_hub_reply", RuntimeError),
    "ObservedCapabilityInputError": (
        "synapse_channel.core.capability_observations",
        "observed_capability_input",
        ValueError,
    ),
    "MessageForwardRejectedError": (
        "synapse_channel.core.message_forward_transport",
        "message_forward_rejected",
        RuntimeError,
    ),
    "MessageForwardTransportError": (
        "synapse_channel.core.message_forward_transport",
        "message_forward_transport",
        RuntimeError,
    ),
    "MessageForwardWireError": (
        "synapse_channel.core.message_forward_wire",
        "message_forward_wire",
        ValueError,
    ),
    "MultiHubEquivocationError": (
        "synapse_channel.core.multihub_equivocation",
        "multihub_equivocation",
        Exception,
    ),
    "MultiHubFetchError": (
        "synapse_channel.core.multihub_transport",
        "multihub_fetch",
        RuntimeError,
    ),
    "MultiHubIntegrityError": (
        "synapse_channel.core.multihub_equivocation",
        "multihub_integrity",
        Exception,
    ),
    "MultiHubJournalInstanceChangedError": (
        "synapse_channel.core.multihub_equivocation",
        "multihub_journal_instance_changed",
        Exception,
    ),
    "MultiHubPeerQuarantinedError": (
        "synapse_channel.core.multihub_equivocation",
        "multihub_peer_quarantined",
        Exception,
    ),
    "MultiHubSequenceError": (
        "synapse_channel.core.multihub_equivocation",
        "multihub_sequence",
        Exception,
    ),
    "MultiHubServingConfigError": (
        "synapse_channel.core.multihub_serving_config",
        "multihub_serving_config",
        ValueError,
    ),
    "MultiHubWireError": ("synapse_channel.core.multihub_wire", "multihub_wire", ValueError),
    "OpenCodeAdapterError": ("synapse_channel.opencode_adapter", "opencode_adapter", ValueError),
    "OpenCodeAdapterFileError": (
        "synapse_channel.opencode_adapter_files",
        "opencode_adapter_file",
        OSError,
    ),
    "OpenCodeApiError": ("synapse_channel.participants.opencode_api", "opencode_api", RuntimeError),
    "OpenCodeAuthError": (
        "synapse_channel.participants.opencode_auth",
        "opencode_auth",
        ValueError,
    ),
    "OpenCodeClaimGuardError": (
        "synapse_channel.opencode_claim_guard",
        "opencode_claim_guard",
        RuntimeError,
    ),
    "OrdinaryClaimScopeError": (
        "synapse_channel.git.ordinary_claim",
        "ordinary_claim_scope",
        RuntimeError,
    ),
    "PlanningEventError": (
        "synapse_channel.contracts.planning_event",
        "planning_event",
        ValueError,
    ),
    "ParanoidModeError": ("synapse_channel.core.paranoid", "paranoid_mode", ValueError),
    "PayloadCryptoError": ("synapse_channel.core.payload_crypto", "payload_crypto", ValueError),
    "PayloadReplayError": ("synapse_channel.core.payload_replay", "payload_replay", ValueError),
    "EntitlementAdvertError": (
        "synapse_channel.core.entitlement_advert",
        "entitlement_advert",
        ValueError,
    ),
    "EventStoreBusyError": (
        "synapse_channel.core.persistence_sqlcipher",
        "event_store_busy",
        ValueError,
    ),
    "SpendPoolError": ("synapse_channel.core.spend_pool", "spend_pool", ValueError),
    "SpendLedgerError": ("synapse_channel.core.spend_ledger", "spend_ledger", ValueError),
    "SpendWireError": ("synapse_channel.core.spend_wire", "spend_wire", ValueError),
    "SpendEpochError": ("synapse_channel.core.spend_epoch", "spend_epoch", ValueError),
    "SpendTransportError": (
        "synapse_channel.core.spend_transport",
        "spend_transport",
        RuntimeError,
    ),
    "SpendTransportTimeoutError": (
        "synapse_channel.core.spend_transport",
        "spend_transport_timeout",
        RuntimeError,
    ),
    "IdentityEnrollmentError": (
        "synapse_channel.core.identity_enrollments",
        "identity_enrollment",
        ValueError,
    ),
    "PathResolutionError": (
        "synapse_channel.path_resolution",
        "path_resolution",
        OSError,
    ),
    "PathIdentityError": (
        "synapse_channel.core.path_identity",
        "path_identity",
        ValueError,
    ),
    "ExportError": ("synapse_channel.core.journal_export", "journal_export", ValueError),
    "AefCountersignError": (
        "synapse_channel.core.aef_countersign",
        "aef_countersign",
        ValueError,
    ),
    "SignatureSuiteError": (
        "synapse_channel.core.signature_suite",
        "signature_suite",
        ValueError,
    ),
    "PolicyError": ("synapse_channel.core.policy_engine", "policy", ValueError),
    "PolicySigningError": (
        "synapse_channel.core.policy_signing",
        "policy_signature",
        ValueError,
    ),
    "PrivateDirError": ("synapse_channel.core.private_dir", "private_dir", ValueError),
    "ReceiptSigningError": ("synapse_channel.core.receipt_signing", "receipt_signing", ValueError),
    "RedirectRefusedError": (
        "synapse_channel.safe_webhook_transport",
        "redirect_refused",
        URLError,
    ),
    "RelayTransportError": (
        "synapse_channel.core.operator_relay_transport",
        "relay_transport",
        RuntimeError,
    ),
    "RelayWireError": ("synapse_channel.core.operator_relay_wire", "relay_wire", ValueError),
    "RequestSupersededError": (
        "synapse_channel.core.request_standing",
        "request_superseded",
        RuntimeError,
    ),
    "RoleGrantError": ("synapse_channel.core.role_grants", "role_grant", ValueError),
    "RootCeremonyError": (
        "synapse_channel.core.root_ceremony",
        "root_ceremony_refused",
        ValueError,
    ),
    "RootShareError": ("synapse_channel.core.root_shares", "root_share_invalid", ValueError),
    "RowMacError": ("synapse_channel.core.event_row_mac", "row_mac", ValueError),
    "UnboundIdentityError": (
        "synapse_channel.core.unbound_identity_guard",
        "unbound_identity",
        RuntimeError,
    ),
    "SandboxManifestError": ("synapse_channel.core.sandbox_policy", "sandbox_manifest", ValueError),
    "SandboxPathError": ("synapse_channel.core.sandbox_paths", "sandbox_path", RuntimeError),
    "SecretFileError": ("synapse_channel.core.secret_files", "secret_file", ValueError),
    "SecureModeError": ("synapse_channel.core.secure", "secure_mode", ValueError),
    "SecurePathCreateError": ("synapse_channel.core.secure_path", "secure_path_create", OSError),
    "SecurePathNotClosedError": (
        "synapse_channel.core.secure_path",
        "secure_path_not_closed",
        OSError,
    ),
    "SecurePathError": ("synapse_channel.core.secure_path", "secure_path", ValueError),
    "SemanticEnforcementError": (
        "synapse_channel.git.semantic_enforcement",
        "semantic_enforcement",
        RuntimeError,
    ),
    "_SemanticGitReadError": (
        "synapse_channel.git.semantic_diff",
        "semantic_git_read",
        ValueError,
    ),
    "SetupReceiptIntegrityError": (
        "synapse_channel.dashboard_setup_receipts",
        "setup_receipt_integrity",
        ValueError,
    ),
    "SetupReceiptPersistenceError": (
        "synapse_channel.dashboard_setup_receipts",
        "setup_receipt_persistence",
        ValueError,
    ),
    "SetupReceiptStoreError": (
        "synapse_channel.dashboard_setup_receipts",
        "setup_receipt_store",
        ValueError,
    ),
    "SharedPortError": (
        "synapse_channel.core.hub_connection",
        "shared_port",
        OSError,
    ),
    "ShellClaimGuardError": (
        "synapse_channel.shell_claim_guard",
        "shell_claim_guard",
        RuntimeError,
    ),
    "SqlCipherKeyError": (
        "synapse_channel.core.persistence_sqlcipher",
        "sqlcipher_key",
        ValueError,
    ),
    "SqlCipherUnavailableError": (
        "synapse_channel.core.persistence_sqlcipher",
        "sqlcipher_unavailable",
        RuntimeError,
    ),
    "StateSnapshotError": (
        "synapse_channel.claude_claim_state",
        "claude_claim_state",
        RuntimeError,
    ),
    "StreamError": ("synapse_channel.core.streaming", "stream", ValueError),
    "TaskCausalParentInputError": (
        "synapse_channel.core.task_causality",
        "task_causal_parent_input",
        ValueError,
    ),
    "TeamSecureModeError": ("synapse_channel.core.team_secure", "team_secure_mode", ValueError),
    "WorkflowError": ("synapse_channel.core.workflow", "workflow", ValueError),
    "EscrowIntegrityError": (
        "synapse_channel.core.at_rest_escrow",
        "escrow_integrity",
        ValueError,
    ),
    "ReceiptLogBindingError": (
        "synapse_channel.core.receipt_log_binding",
        "receipt_log_binding",
        ValueError,
    ),
    "AeadEnvelopeError": (
        "synapse_channel.core.aead_envelope",
        "aead_envelope",
        ValueError,
    ),
    "AeadEnvelopeFormatError": (
        "synapse_channel.core.aead_envelope",
        "aead_envelope_format",
        ValueError,
    ),
    "AeadAuthenticationError": (
        "synapse_channel.core.aead_envelope",
        "aead_authentication_failed",
        ValueError,
    ),
    "AeadKeyRingError": (
        "synapse_channel.core.aead_envelope",
        "aead_key_ring",
        ValueError,
    ),
    "AeadKeyRetiredError": (
        "synapse_channel.core.aead_envelope",
        "aead_key_retired",
        ValueError,
    ),
    "AeadKeyExhaustedError": (
        "synapse_channel.core.aead_envelope_counter",
        "aead_key_exhausted",
        RuntimeError,
    ),
    "PrincipalError": (
        "synapse_channel.core.principal",
        "principal",
        ValueError,
    ),
    "WaistCompatibilityError": (
        "synapse_channel.core.waist_compatibility",
        "waist_compatibility",
        ValueError,
    ),
    "ApprovalEnvelopeError": (
        "synapse_channel.core.approval_envelope",
        "approval_envelope",
        ValueError,
    ),
    "SettlementError": (
        "synapse_channel.core.coordination_settlement",
        "coordination_settlement",
        ValueError,
    ),
    "SettlementRequestError": (
        "synapse_channel.core.settlement_requests",
        "settlement_request",
        ValueError,
    ),
    "ForensicBundleError": (
        "synapse_channel.core.forensic_bundle",
        "forensic_bundle",
        ValueError,
    ),
}


def _load(name: str) -> type[SynapseError]:
    module_name, _, _ = FROZEN_ERROR_CODES[name]
    module = __import__(module_name, fromlist=[name])
    loaded = getattr(module, name)
    assert isinstance(loaded, type) and issubclass(loaded, SynapseError)
    return loaded


def _uninitialised_exception(cls: type[SynapseError]) -> SynapseError:
    """Create a taxonomy instance without assuming a domain constructor shape."""
    instance = cls.__new__(cls)
    BaseException.__init__(instance, "probe")
    return instance


# ---------------------------------------------------------------------------
# Base contract
# ---------------------------------------------------------------------------


def test_base_code_is_synapse() -> None:
    assert SynapseError.code == "synapse"


def test_subclass_must_declare_its_own_code() -> None:
    with pytest.raises(TypeError, match="must declare its own class-level 'code'"):

        class _Inherited(SynapseError):
            """Missing an explicit code."""


def test_subclass_code_must_be_snake_case() -> None:
    with pytest.raises(TypeError, match="not snake_case"):

        class _Bad(SynapseError):
            """Uppercase code is refused."""

            code = "NotSnake"

    with pytest.raises(TypeError, match="not snake_case"):

        class _LineBreak(SynapseError):
            """A code that ends with a line break is refused."""

            code = "snake_case\n"


def test_deep_subclass_must_also_declare_a_code() -> None:
    class _Parent(SynapseError):
        """A well-formed intermediate."""

        code = "parent_ok"

    with pytest.raises(TypeError, match="must declare its own class-level 'code'"):

        class _Child(_Parent):
            """Inherits the parent code, which is refused."""


def test_error_code_reads_the_taxonomy() -> None:
    class _Local(SynapseError):
        """A local taxonomy member."""

        code = "local_member"

    assert error_code(_Local("boom")) == "local_member"


def test_error_code_is_empty_for_foreign_exceptions() -> None:
    assert error_code(ValueError("plain")) == ""
    assert error_code(KeyboardInterrupt()) == ""


# ---------------------------------------------------------------------------
# Frozen registry
# ---------------------------------------------------------------------------


def test_registry_codes_are_unique() -> None:
    codes = [code for _, code, _ in FROZEN_ERROR_CODES.values()]
    assert len(codes) == len(set(codes)), "two error classes share a code"


@pytest.mark.parametrize("name", sorted(FROZEN_ERROR_CODES))
def test_frozen_class_matches_registry(name: str) -> None:
    cls = _load(name)
    _, code, legacy_base = FROZEN_ERROR_CODES[name]
    assert issubclass(cls, SynapseError)
    assert cls.code == code
    assert "code" in cls.__dict__, f"{name} inherits its code instead of declaring it"
    assert issubclass(cls, legacy_base), (
        f"{name} lost its historical {legacy_base.__name__} base; pre-existing "
        "except clauses would stop catching it"
    )
    instance = _uninitialised_exception(cls)
    assert error_code(instance) == code
    assert isinstance(instance, legacy_base)


def test_claim_forward_timeout_still_narrows_to_its_parent() -> None:
    timeout_cls = _load("ClaimForwardTimeoutError")
    parent_cls = _load("ClaimForwardError")
    assert issubclass(timeout_cls, parent_cls)
    assert timeout_cls.code != parent_cls.code


@pytest.mark.parametrize(
    "cls",
    [SetupAuthorizationError, SetupExecutionError, SetupLedgerError, SetupVerificationError],
)
@pytest.mark.parametrize("reason", get_args(SetupErrorCode))
def test_setup_refusal_preserves_reason_and_classification(
    cls: type[SetupAuthorizationError], reason: SetupErrorCode
) -> None:
    with pytest.raises(SetupAuthorizationError) as caught:
        raise cls(reason)
    exc = caught.value
    assert isinstance(exc, ValueError)
    assert isinstance(exc, SynapseError)
    assert exc.code == reason
    assert exc.args == (reason,)
    assert str(exc) == reason
    assert error_code(exc) == FROZEN_ERROR_CODES[cls.__name__][1]


@pytest.mark.parametrize("cls", [SetupExecutionError, SetupVerificationError])
def test_setup_taxonomy_preserves_receipt(
    cls: type[SetupExecutionError] | type[SetupVerificationError],
) -> None:
    receipt: dict[str, object] = {"status": "failed"}
    exc = cls("application_target_changed", receipt=receipt)
    assert exc.receipt is receipt
    assert exc.code == "application_target_changed"
    assert error_code(exc) == FROZEN_ERROR_CODES[cls.__name__][1]


def test_invalid_setup_plan_is_classifiable_without_losing_cli_reason() -> None:
    with pytest.raises(SynapseError) as caught:
        validate_setup_plan({})
    exc = caught.value
    assert isinstance(exc, SetupAuthorizationError)
    assert isinstance(exc, ValueError)
    assert exc.code == "invalid_plan"
    assert str(exc) == "invalid_plan"
    assert error_code(exc) == "authorization_failed"


def test_verification_probe_keeps_runtime_reason() -> None:
    with pytest.raises(RuntimeError) as caught:
        raise VerificationProbeError("verification_replay_failed")
    exc = caught.value
    assert isinstance(exc, VerificationProbeError)
    assert exc.code == "verification_replay_failed"
    assert exc.args == ("verification_replay_failed",)
    assert str(exc) == "verification_replay_failed"
    assert error_code(exc) == "verification_probe"


# ---------------------------------------------------------------------------
# Drift gate (AST sweep; no imports, so optional extras cannot mask a miss)
# ---------------------------------------------------------------------------


def _error_classes_in_tree() -> dict[str, tuple[str, list[str]]]:
    """Map every ``*Error`` class defined under ``src/`` to (file, base names)."""
    found: dict[str, tuple[str, list[str]]] = {}
    for path in sorted(_SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name.endswith("Error"):
                bases = [b.id for b in node.bases if isinstance(b, ast.Name)]
                found[node.name] = (str(path.relative_to(_SRC)), bases)
    return found


def test_every_error_class_in_the_tree_joins_the_taxonomy() -> None:
    found = _error_classes_in_tree()
    assert "SynapseError" in found, "core/errors.py must define the base"
    registry_parents = set(FROZEN_ERROR_CODES)
    strays = {
        name: (file, bases)
        for name, (file, bases) in found.items()
        if name != "SynapseError"
        and "SynapseError" not in bases
        and not (set(bases) & registry_parents)
    }
    assert not strays, (
        "error classes outside the taxonomy (derive them from SynapseError and "
        f"add a frozen registry row): {strays}"
    )


def test_registry_covers_every_tree_error_class() -> None:
    found = _error_classes_in_tree()
    tree_names = set(found) - {"SynapseError"}
    missing = tree_names - set(FROZEN_ERROR_CODES)
    stale = set(FROZEN_ERROR_CODES) - tree_names
    assert not missing, f"tree error classes without a frozen registry row: {missing}"
    assert not stale, f"frozen registry rows with no class in the tree: {stale}"
