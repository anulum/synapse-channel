// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — deterministic evidence-ranked fleet attention queue

import type { PendingApprovalView } from "./approvals";
import type { AttentionReport, StoredAttentionKind } from "./attentionFeed";
import { unknownDependency, type BoardTask } from "./board";
import type { BranchConflictView, ClaimView } from "./claims";
import type { CommunicationModel } from "./communications";
import type { DeadLetterView } from "./deadLetters";
import type { OperationRow } from "./operations";
import type { WaitRow } from "./waits";

export type AttentionLevel = "critical" | "warning" | "info";
export type AttentionKind =
  | "branch_conflict"
  | "dead_letter"
  | "failed_route"
  | "stale_claim"
  | "missing_waiter"
  | "operation_silent"
  | "operation_contradiction"
  | "blocked_task"
  | "deferred_route"
  | "pending_approval"
  | "operation_refused"
  | "coordination_wait"
  | "approval_request"
  | "review_feedback"
  | "approval_fast_decision"
  | "approval_batch_oversized"
  | "failed_delivery"
  | "unacked_request"
  | "delivery_recovery"
  | "stale_data"
  | "quota_reset";

export type AttentionAction =
  | { readonly kind: "agent"; readonly id: string }
  | { readonly kind: "task"; readonly id: string }
  | { readonly kind: "route"; readonly source: string; readonly target: string }
  | { readonly kind: "operation"; readonly id: string };

export interface AttentionItem {
  readonly id: string;
  readonly level: AttentionLevel;
  readonly kind: AttentionKind;
  readonly subject: string;
  readonly evidence: string;
  /** Exact evidence timestamp in epoch seconds, null when the source has none. */
  readonly observedAt: number | null;
  readonly action: AttentionAction | null;
}

export interface AttentionInputs {
  readonly conflicts: readonly BranchConflictView[];
  readonly deadLetters: readonly DeadLetterView[];
  readonly communication: CommunicationModel;
  readonly claims: readonly ClaimView[];
  readonly missingWaiters: readonly string[];
  readonly board: readonly BoardTask[];
  readonly approvals: readonly PendingApprovalView[];
  readonly waits: readonly WaitRow[];
  /** The newest declared operations, as `/operations.json` lists them; absent before the feed answers. */
  readonly operations?: readonly OperationRow[];
}

const KIND_RANK: Record<AttentionKind, number> = {
  branch_conflict: 0,
  dead_letter: 1,
  failed_route: 2,
  stale_claim: 3,
  missing_waiter: 4,
  operation_silent: 5,
  operation_contradiction: 6,
  blocked_task: 7,
  deferred_route: 8,
  pending_approval: 9,
  operation_refused: 10,
  coordination_wait: 11,
  approval_request: 12,
  review_feedback: 13,
  approval_fast_decision: 14,
  approval_batch_oversized: 15,
  failed_delivery: 16,
  unacked_request: 17,
  delivery_recovery: 18,
  stale_data: 19,
  quota_reset: 20,
};

/** The state the operation report gives an attempt open past its deadline. */
export const SILENT_ATTEMPT = "attempt open, silent";

/** What a silent attempt's item says, so that it is never read as ended. */
export const SILENT_ATTEMPT_MEANING =
  "an open attempt ends only by its report, an observed effect or a seal";

const REFUSED_PREFIX = "refused: ";

/**
 * Turn the operations the hub refused, and the attempts that fell silent, into
 * queue items. A refusal names the hub's answer exactly as the report gives it;
 * a silent attempt says what alone can end it. Any other state gives no item.
 */
export function operationAttention(rows: readonly OperationRow[]): AttentionItem[] {
  const items: AttentionItem[] = [];
  for (const row of rows) {
    const action: AttentionAction = { kind: "operation", id: row.operationId };
    const base = { subject: row.operationId, observedAt: row.latestAt, action };
    if (row.state.startsWith(REFUSED_PREFIX) && row.state.length > REFUSED_PREFIX.length) {
      const answer = row.state.slice(REFUSED_PREFIX.length);
      const task = row.taskId === "" ? "" : ` on task ${row.taskId}`;
      items.push({ ...base, id: `operation:refused:${row.operationId}`, level: "warning", kind: "operation_refused", evidence: `${REFUSED_PREFIX}${answer}${task}` });
    } else if (row.state === SILENT_ATTEMPT) {
      items.push({ ...base, id: `operation:silent:${row.operationId}`, level: "critical", kind: "operation_silent", evidence: `${SILENT_ATTEMPT}: ${SILENT_ATTEMPT_MEANING}` });
    }
  }
  return items;
}

const LEVEL_RANK: Record<AttentionLevel, number> = { critical: 0, warning: 1, info: 2 };

function conflictEvidence(conflict: BranchConflictView): string {
  if (conflict.description !== "") return conflict.description;
  const paths = conflict.paths.length;
  return `${paths} overlapping ${paths === 1 ? "path" : "paths"}`;
}

function blockedEvidence(task: BoardTask): string {
  const unmet = task.dependsOn.filter((edge) => !edge.satisfied && !unknownDependency(edge));
  const unseen = task.dependsOn.filter(unknownDependency);
  const evidence = unmet.length === 0
    ? `hub status: ${task.status}`
    : `unmet: ${unmet.map((edge) => edge.taskId).join(", ")}`;
  return unseen.length === 0 ? evidence : `${evidence} · not loaded: ${unseen.map((edge) => edge.taskId).join(", ")}`;
}

function taskAction(taskId: string): AttentionAction | null {
  return taskId === "" ? null : { kind: "task", id: taskId };
}

/**
 * Merge current fleet evidence into one stable queue. Ordering is categorical,
 * never an opaque score: critical before warning, then a documented kind rank,
 * oldest available evidence, and finally stable id.
 */
export function deriveAttentionQueue(input: AttentionInputs): AttentionItem[] {
  const items: AttentionItem[] = [];

  for (const conflict of input.conflicts) {
    const owners = [conflict.ownerA, conflict.ownerB].sort((a, b) => a.localeCompare(b));
    items.push({
      id: `conflict:${owners.join(":")}:${conflict.paths.join("|")}`,
      level: "critical",
      kind: "branch_conflict",
      subject: `${conflict.ownerA || "unknown"} ↔ ${conflict.ownerB || "unknown"}`,
      evidence: conflictEvidence(conflict),
      observedAt: null,
      action: conflict.ownerA === "" ? null : { kind: "agent", id: conflict.ownerA },
    });
  }

  for (const letter of input.deadLetters) {
    if (letter.count <= 0) continue;
    items.push({
      id: `dead-letter:${letter.target}`,
      level: "critical",
      kind: "dead_letter",
      subject: letter.target || "unknown target",
      evidence: `${letter.count} unread; last sender ${letter.lastSender || "unrecorded"}`,
      observedAt: letter.lastTs,
      action: letter.target === "" ? null : { kind: "agent", id: letter.target },
    });
  }

  for (const edge of input.communication.edges) {
    if (edge.failed > 0) {
      items.push({
        id: `failed-route:${edge.id}`,
        level: "critical",
        kind: "failed_route",
        subject: `${edge.source} → ${edge.target}`,
        evidence: `${edge.failed} failed receipt${edge.failed === 1 ? "" : "s"} across ${edge.messages} retained message${edge.messages === 1 ? "" : "s"}`,
        observedAt: edge.lastTs || null,
        action: { kind: "route", source: edge.source, target: edge.target },
      });
    } else if (edge.deferred > 0) {
      items.push({
        id: `deferred-route:${edge.id}`,
        level: "warning",
        kind: "deferred_route",
        subject: `${edge.source} → ${edge.target}`,
        evidence: `${edge.deferred} deferred receipt${edge.deferred === 1 ? "" : "s"} across ${edge.messages} retained message${edge.messages === 1 ? "" : "s"}`,
        observedAt: edge.lastTs || null,
        action: { kind: "route", source: edge.source, target: edge.target },
      });
    }
  }

  for (const claim of input.claims) {
    if (claim.urgency !== "stale") continue;
    items.push({
      id: `stale-claim:${claim.claim.task_id}:${claim.claim.owner}`,
      level: "warning",
      kind: "stale_claim",
      subject: claim.claim.task_id || "unnamed claim",
      evidence: `stale hold by ${claim.claim.owner || "unknown owner"}`,
      observedAt: null,
      action:
        claim.claim.owner === ""
          ? taskAction(claim.claim.task_id)
          : { kind: "agent", id: claim.claim.owner },
    });
  }

  for (const identity of input.missingWaiters) {
    const trimmed = identity.trim();
    if (trimmed === "") continue;
    items.push({
      id: `missing-waiter:${trimmed}`,
      level: "warning",
      kind: "missing_waiter",
      subject: trimmed,
      evidence: "snapshot reports no live waiter",
      observedAt: null,
      action: { kind: "agent", id: trimmed },
    });
  }

  for (const task of input.board) {
    if (task.bucket !== "blocked") continue;
    items.push({
      id: `blocked-task:${task.taskId}`,
      level: "warning",
      kind: "blocked_task",
      subject: task.taskId,
      evidence: blockedEvidence(task),
      observedAt: null,
      action: taskAction(task.taskId),
    });
  }

  input.approvals.forEach((approval, index) => {
    items.push({
      id: `approval:${approval.action}:${approval.namespace}:${approval.taskId}:${index}`,
      level: "warning",
      kind: "pending_approval",
      subject: approval.taskId || approval.namespace || "relay approval",
      evidence: `${approval.action || "relay"}; requested by ${approval.requester || "unrecorded"}`,
      observedAt: null,
      action: taskAction(approval.taskId),
    });
  });

  items.push(...operationAttention(input.operations ?? []));

  for (const wait of input.waits) {
    items.push({
      id: `wait:${wait.taskId}:${wait.since ?? "unknown"}`,
      level: "warning",
      kind: "coordination_wait",
      subject: wait.taskId || "unnamed task",
      evidence: `${wait.who || "unowned"} waits on ${wait.onWhat.join(", ") || "unrecorded dependency"}`,
      observedAt: wait.since,
      action: taskAction(wait.taskId),
    });
  }

  return items.sort(
    (a, b) =>
      LEVEL_RANK[a.level] - LEVEL_RANK[b.level] ||
      KIND_RANK[a.kind] - KIND_RANK[b.kind] ||
      (a.observedAt ?? Number.POSITIVE_INFINITY) -
        (b.observedAt ?? Number.POSITIVE_INFINITY) ||
      a.id.localeCompare(b.id),
  );
}

function mapStoredKind(kind: StoredAttentionKind): AttentionKind {
  switch (kind) {
    case "operation_contradiction":
      return "operation_contradiction";
    case "failed_delivery":
      return "failed_delivery";
    case "unacked_request":
      return "unacked_request";
    case "approval":
      return "approval_request";
    case "review_feedback":
      return "review_feedback";
    case "approval_fast_decision":
      return "approval_fast_decision";
    case "approval_batch_oversized":
      return "approval_batch_oversized";
    case "recovery":
      return "delivery_recovery";
    case "stale_data":
      return "stale_data";
    case "quota_reset":
      return "quota_reset";
  }
}

function mapStoredAction(kind: StoredAttentionKind, subject: string): AttentionAction | null {
  switch (kind) {
    case "operation_contradiction":
      return subject === "" ? null : { kind: "operation", id: subject };
    case "approval":
    case "approval_fast_decision":
    case "approval_batch_oversized":
      return taskAction(subject);
    case "review_feedback":
    case "failed_delivery":
    case "unacked_request":
    case "recovery":
    case "stale_data":
    case "quota_reset":
      return null;
  }
}

/** Place persisted owner-local alerts in the same categorical queue as live fleet evidence. */
export function mergeStoredAttention(
  live: readonly AttentionItem[],
  report: AttentionReport | null,
): AttentionItem[] {
  if (report === null) return [...live];
  const items = [...live];
  for (const alert of report.alerts) {
    const kind = mapStoredKind(alert.kind);
    items.push({
      id: `stored:${alert.key}`,
      level: alert.severity,
      kind,
      subject: alert.subject,
      evidence: `${alert.state === "expired" ? "Review overdue. " : ""}${alert.action}`,
      observedAt: alert.observedAt,
      action: mapStoredAction(alert.kind, alert.subject),
    });
  }
  return items.sort((a, b) =>
    LEVEL_RANK[a.level] - LEVEL_RANK[b.level] ||
    KIND_RANK[a.kind] - KIND_RANK[b.kind] ||
    (a.observedAt ?? Number.POSITIVE_INFINITY) - (b.observedAt ?? Number.POSITIVE_INFINITY) ||
    a.id.localeCompare(b.id),
  );
}
