// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — deterministic fleet attention queue tests

import { describe, expect, it } from "vitest";

import {
  SILENT_ATTEMPT,
  SILENT_ATTEMPT_MEANING,
  deriveAttentionQueue,
  mergeStoredAttention,
  operationAttention,
  type AttentionInputs,
} from "../src/lib/attention";
import type { OperationRow } from "../src/lib/operations";

const EMPTY: AttentionInputs = {
  conflicts: [],
  deadLetters: [],
  communication: { nodes: [], edges: [], projects: [], messages: 0 },
  claims: [],
  missingWaiters: [],
  board: [],
  approvals: [],
  waits: [],
};

describe("deriveAttentionQueue", () => {
  it("keeps an empty evidence set empty", () => {
    expect(deriveAttentionQueue(EMPTY)).toEqual([]);
  });

  it("merges every supported source in documented categorical order", () => {
    const items = deriveAttentionQueue({
      conflicts: [
        {
          ownerA: "alpha/one",
          branchA: "a",
          baseA: "main",
          ownerB: "beta/two",
          branchB: "b",
          baseB: "main",
          paths: ["src/shared.ts"],
          description: "",
        },
      ],
      deadLetters: [
        { target: "quiet/peer", count: 2, lastSender: "alpha/one", lastTs: 40 },
        { target: "ignored", count: 0, lastSender: "", lastTs: null },
      ],
      communication: {
        nodes: [],
        projects: [],
        messages: 5,
        edges: [
          {
            id: "alpha\0beta",
            source: "alpha/one",
            target: "beta/two",
            messages: 3,
            delivered: 0,
            deferred: 0,
            failed: 2,
            lastTs: 50,
            health: "failed",
          },
          {
            id: "beta\0gamma",
            source: "beta/two",
            target: "gamma/three",
            messages: 1,
            delivered: 0,
            deferred: 1,
            failed: 0,
            lastTs: 60,
            health: "deferred",
          },
          {
            id: "healthy",
            source: "gamma/three",
            target: "alpha/one",
            messages: 1,
            delivered: 1,
            deferred: 0,
            failed: 0,
            lastTs: 70,
            health: "healthy",
          },
        ],
      },
      claims: [
        {
          claim: {
            task_id: "claim-stale",
            owner: "alpha/one",
            lease_expires_at: 1,
            paths: ["src/a.ts"],
            stale: true,
            git: null,
          },
          urgency: "stale",
          inConflict: false,
          secondsToExpiry: -1,
        },
        {
          claim: {
            task_id: "claim-held",
            owner: "beta/two",
            lease_expires_at: null,
            paths: [],
            stale: false,
            git: null,
          },
          urgency: "held",
          inConflict: false,
          secondsToExpiry: null,
        },
      ],
      missingWaiters: ["alpha/one-rx", "  "],
      board: [
        {
          taskId: "blocked-a",
          title: "Blocked",
          status: "blocked",
          bucket: "blocked",
          dependsOn: [{ taskId: "gate-a", satisfied: false, missing: false, status: "open" }],
          unblocks: [],
        },
        {
          taskId: "ready-a",
          title: "Ready",
          status: "open",
          bucket: "ready",
          dependsOn: [],
          unblocks: [],
        },
      ],
      approvals: [
        { action: "task_update", namespace: "SYNAPSE-CHANNEL", taskId: "approve-a", requester: "operator-a" },
      ],
      waits: [
        {
          taskId: "wait-a",
          title: "Wait",
          who: "alpha/one",
          onWhat: ["gate-b"],
          since: 10,
          status: "blocked",
        },
      ],
    });

    expect(items.map((item) => item.kind)).toEqual([
      "branch_conflict",
      "dead_letter",
      "failed_route",
      "stale_claim",
      "missing_waiter",
      "blocked_task",
      "deferred_route",
      "pending_approval",
      "coordination_wait",
    ]);
    expect(items[0]?.evidence).toBe("1 overlapping path");
    expect(items[2]?.action).toEqual({
      kind: "route",
      source: "alpha/one",
      target: "beta/two",
    });
    expect(items.at(-1)?.observedAt).toBe(10);
  });

  it("uses oldest evidence and stable ids within one kind", () => {
    const items = deriveAttentionQueue({
      ...EMPTY,
      deadLetters: [
        { target: "zeta", count: 1, lastSender: "", lastTs: null },
        { target: "beta", count: 1, lastSender: "", lastTs: 20 },
        { target: "alpha", count: 1, lastSender: "", lastTs: 20 },
      ],
    });
    expect(items.map((item) => item.subject)).toEqual(["alpha", "beta", "zeta"]);
  });

  it("preserves evidence-safe fallbacks and nullable actions", () => {
    const items = deriveAttentionQueue({
      ...EMPTY,
      conflicts: [
        {
          ownerA: "",
          branchA: "",
          baseA: "",
          ownerB: "",
          branchB: "",
          baseB: "",
          paths: [],
          description: "hub conflict",
        },
        {
          ownerA: "",
          branchA: "",
          baseA: "",
          ownerB: "",
          branchB: "",
          baseB: "",
          paths: [],
          description: "",
        },
      ],
      deadLetters: [{ target: "", count: 1, lastSender: "", lastTs: null }],
      claims: [
        {
          claim: {
            task_id: "",
            owner: "",
            lease_expires_at: null,
            paths: [],
            stale: true,
            git: null,
          },
          urgency: "stale",
          inConflict: false,
          secondsToExpiry: null,
        },
      ],
      board: [
        {
          taskId: "",
          title: "",
          status: "blocked",
          bucket: "blocked",
          dependsOn: [],
          unblocks: [],
        },
      ],
      approvals: [{ action: "", namespace: "", taskId: "", requester: "" }],
      waits: [{ taskId: "", title: "", who: "", onWhat: [], since: null, status: "" }],
    });
    expect(items.every((item) => item.action === null)).toBe(true);
    expect(items.map((item) => item.evidence)).toContain("hub status: blocked");
    expect(items.map((item) => item.evidence)).toContain("0 overlapping paths");
    expect(items.map((item) => item.evidence)).toContain("unowned waits on unrecorded dependency");
    expect(items.map((item) => item.subject)).toContain("unnamed claim");
    expect(items.map((item) => item.evidence)).toContain("stale hold by unknown owner");
  });

  it("does not attribute a block to an unseen prerequisite", () => {
    const items = deriveAttentionQueue({ ...EMPTY, board: [{
      taskId: "publish", title: "Release", status: "open", bucket: "blocked", unblocks: [],
      dependsOn: [
        { taskId: "known", status: "open", satisfied: false, missing: false },
        { taskId: "omitted", status: "not_loaded", satisfied: false, missing: false },
        { taskId: "closed", status: "done", satisfied: true, missing: false },
      ],
    }] });
    expect(items.map((item) => item.evidence)).toEqual(["unmet: known · not loaded: omitted"]);
  });

  it("states singular and plural receipt evidence without inventing timestamps", () => {
    const items = deriveAttentionQueue({
      ...EMPTY,
      communication: {
        nodes: [],
        projects: [],
        messages: 3,
        edges: [
          {
            id: "failed-one",
            source: "a",
            target: "b",
            messages: 1,
            delivered: 0,
            deferred: 0,
            failed: 1,
            lastTs: 0,
            health: "failed",
          },
          {
            id: "deferred-two",
            source: "b",
            target: "c",
            messages: 2,
            delivered: 0,
            deferred: 2,
            failed: 0,
            lastTs: 0,
            health: "deferred",
          },
        ],
      },
      approvals: [
        { action: "relay", namespace: "fleet", taskId: "", requester: "operator" },
      ],
    });
    expect(items[0]?.evidence).toBe("1 failed receipt across 1 retained message");
    expect(items[0]?.observedAt).toBeNull();
    expect(items[1]?.evidence).toBe("2 deferred receipts across 2 retained messages");
    expect(items[2]?.subject).toBe("fleet");
  });
});

describe("mergeStoredAttention", () => {
  it("preserves unknown observation times and stable order when the stored feed is quiet", () => {
    const live = deriveAttentionQueue({
      ...EMPTY,
      deadLetters: [
        { target: "z", count: 1, lastSender: "peer", lastTs: null },
        { target: "recent", count: 1, lastSender: "peer", lastTs: 20 },
        { target: "a", count: 1, lastSender: "peer", lastTs: null },
        { target: "old", count: 1, lastSender: "peer", lastTs: 10 },
      ],
    });
    const merged = mergeStoredAttention(live, {
      state: "quiet", alerts: [], remaining: 0, snoozedCount: 0,
    });
    expect(merged.map((item) => [item.subject, item.observedAt])).toEqual([
      ["old", 10], ["recent", 20], ["a", null], ["z", null],
    ]);
    expect(merged).toEqual(live);
  });

  it("shows the owner-local approval and recovery in one severity-ranked queue", () => {
    const merged = mergeStoredAttention([], {
      state: "active",
      remaining: 0,
      snoozedCount: 0,
      alerts: [
        { key: "delivery:2", kind: "recovery", subject: "2", severity: "info", state: "open", action: "Inspect acknowledgement", observedAt: 5, expiresAt: null },
        { key: "approval:TASK-1", kind: "approval", subject: "TASK-1", severity: "critical", state: "expired", action: "Review approval", observedAt: 4, expiresAt: 10 },
      ],
    });
    expect(merged.map((item) => item.id)).toEqual(["stored:approval:TASK-1", "stored:delivery:2"]);
    expect(merged[0]?.evidence).toContain("Review overdue");
    expect(merged[0]?.action).toEqual({ kind: "task", id: "TASK-1" });
  });

  it("orders all stored alert kinds by severity, kind, age and stable key", () => {
    const report = {
      state: "active" as const,
      remaining: 0,
      snoozedCount: 0,
      alerts: [
        { key: "z", kind: "quota_reset" as const, subject: "z", severity: "warning" as const, state: "open" as const, action: "Reset quota", observedAt: 20, expiresAt: null },
        { key: "a", kind: "quota_reset" as const, subject: "a", severity: "warning" as const, state: "open" as const, action: "Reset quota", observedAt: 20, expiresAt: null },
        { key: "old", kind: "quota_reset" as const, subject: "old", severity: "warning" as const, state: "open" as const, action: "Reset quota", observedAt: 10, expiresAt: null },
        { key: "stale", kind: "stale_data" as const, subject: "stale", severity: "warning" as const, state: "open" as const, action: "Refresh source", observedAt: 30, expiresAt: null },
        { key: "failed", kind: "failed_delivery" as const, subject: "failed", severity: "critical" as const, state: "open" as const, action: "Inspect receipt", observedAt: 30, expiresAt: null },
      ],
    };
    const merged = mergeStoredAttention([], report);
    expect(merged.map((item) => item.id)).toEqual([
      "stored:failed", "stored:stale", "stored:old", "stored:a", "stored:z",
    ]);
    expect(merged[0]?.action).toBeNull();
    expect(mergeStoredAttention(merged, null)).toEqual(merged);
  });

  it("maps all 10 stored kinds without quota_reset fallback and routes actions safely", () => {
    const merged = mergeStoredAttention([], {
      state: "active",
      remaining: 0,
      snoozedCount: 0,
      alerts: [
        { key: "k-batch", kind: "approval_batch_oversized", subject: "T-batch", severity: "warning", state: "open", action: "Audit batch", observedAt: 10, expiresAt: null },
        { key: "k-fast", kind: "approval_fast_decision", subject: "T-fast", severity: "warning", state: "open", action: "Audit speed", observedAt: 10, expiresAt: null },
        { key: "k-rev", kind: "review_feedback", subject: "review-feedback:deadbeef", severity: "warning", state: "open", action: "Bind review", observedAt: 10, expiresAt: null },
        { key: "k-fail", kind: "failed_delivery", subject: "42", severity: "critical", state: "open", action: "Inspect delivery", observedAt: 10, expiresAt: null },
        { key: "k-unacked", kind: "unacked_request", subject: "77", severity: "warning", state: "open", action: "Escalate", observedAt: 10, expiresAt: null },
        { key: "k-contra", kind: "operation_contradiction", subject: "op-9", severity: "critical", state: "open", action: "Inspect chain", observedAt: 10, expiresAt: null },
        { key: "k-contra-empty", kind: "operation_contradiction", subject: "", severity: "critical", state: "open", action: "Inspect chain", observedAt: 11, expiresAt: null },
      ],
    });
    expect(merged.map((item) => [item.kind, item.level, item.action])).toEqual([
      ["operation_contradiction", "critical", { kind: "operation", id: "op-9" }],
      ["operation_contradiction", "critical", null],
      ["failed_delivery", "critical", null],
      ["review_feedback", "warning", null],
      ["approval_fast_decision", "warning", { kind: "task", id: "T-fast" }],
      ["approval_batch_oversized", "warning", { kind: "task", id: "T-batch" }],
      ["unacked_request", "warning", null],
    ]);
  });
});

describe("operationAttention", () => {
  const ANSWERS = [
    "not_claim_holder", "stale_epoch", "unknown", "not_approved", "approval_stale",
    "approval_expired", "approver_unauthorised", "operation_closed", "attempt_exists",
    "earlier_attempt_unreconciled",
  ];
  const row = (operationId: string, state: string, taskId = "T1"): OperationRow => ({
    operationId, taskId, declarer: "P/worker", declaredSeq: 1, state, latestSeq: 2, latestKind: "answer", latestAt: 50,
  });

  it("gives each refusing answer one item with its exact name and a hop to the chain", () => {
    for (const answer of ANSWERS) {
      const items = operationAttention([row(`op-${answer}`, `refused: ${answer}`)]);
      expect(items).toEqual([{
        id: `operation:refused:op-${answer}`,
        level: "warning",
        kind: "operation_refused",
        subject: `op-${answer}`,
        evidence: `refused: ${answer} on task T1`,
        observedAt: 50,
        action: { kind: "operation", id: `op-${answer}` },
      }]);
    }
    expect(operationAttention([row("op-x", "refused: not_approved", "")])[0]?.evidence).toBe("refused: not_approved");
  });

  it("gives a silent attempt one critical item that never reads it as ended", () => {
    const [item] = operationAttention([row("op-silent", SILENT_ATTEMPT)]);
    expect(item).toMatchObject({ kind: "operation_silent", level: "critical", subject: "op-silent" });
    expect(item?.evidence).toBe(`attempt open, silent: ${SILENT_ATTEMPT_MEANING}`);
    expect(item?.evidence).not.toMatch(/\bended\b|\bclosed\b|\bdone\b/u);
  });

  it("gives no item for any other state, a verified operation among them", () => {
    const quiet = [
      "verified", "sealed", "ended, unreconciled", "outcome reported, unknown", "attempt open",
      "reconciled", "awaiting approval", "approved, no attempt", "approval rejected", "declared",
      "not recorded", "refused: ", "refusedish", "",
    ];
    expect(operationAttention(quiet.map((state, index) => row(`op-${index}`, state)))).toEqual([]);
  });

  it("ranks a silent attempt with the claims and a refusal after the pending approvals", () => {
    const items = deriveAttentionQueue({
      ...EMPTY,
      operations: [row("op-r", "refused: stale_epoch"), row("op-s", SILENT_ATTEMPT)],
    });
    expect(items.map((item) => item.kind)).toEqual(["operation_silent", "operation_refused"]);
    expect(deriveAttentionQueue({ ...EMPTY }).some((item) => item.kind.startsWith("operation"))).toBe(false);
  });
});
