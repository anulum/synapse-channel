// @vitest-environment jsdom
// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — sticky critical toast lifecycle and severity-priority tests

import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useCockpitToasts } from "../../src/hooks/useCockpitToasts";
import type { BoardTask } from "../../src/lib/board";
import type { BranchConflictView } from "../../src/lib/claims";
import type { DeadLetterView } from "../../src/lib/deadLetters";
import type { FleetSnapshot, RiskView } from "../../src/types";

const GREEN_RISK: RiskView = { level: "green", signals: [], safe_next_work: [] };

function snapshot(epoch: string, risk: RiskView = GREEN_RISK): FleetSnapshot {
  return {
    online_agents: [],
    agent_roles: {},
    hub_version: "0.99.68",
    config_epoch: epoch,
    state: {},
    board: {},
    manifest: [],
    fleet: {
      agents: { live: [], waiters: [], missing_waiters: [] },
      seats: [],
      claims: { active: 0, stale: 0, active_claims: [], stale_claims: [] },
      branch_conflicts: [],
      task_graph: { nodes: [], edges: [] },
      receipts: [],
    },
    risk,
    bounds: null,
    headline: null,
    scope: null,
    advisory: false,
    peer: null,
  };
}

function boardTask(taskId: string, bucket: BoardTask["bucket"]): BoardTask {
  return { taskId, title: taskId, status: bucket, bucket, dependsOn: [], unblocks: [] };
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("useCockpitToasts", () => {
  it("keeps critical toasts sticky past 8 seconds while auto-dismissing warn and ok toasts", () => {
    const emptyConflicts: readonly BranchConflictView[] = [];
    const emptyDeadLetters: readonly DeadLetterView[] = [];
    const { result, rerender } = renderHook(
      ({
        blocked,
        snap,
        board,
      }: {
        blocked: boolean;
        snap: FleetSnapshot | null;
        board: readonly BoardTask[];
      }) =>
        useCockpitToasts({
          blocked,
          snapshot: snap,
          board,
          conflicts: emptyConflicts,
          deadLetters: emptyDeadLetters,
        }),
      {
        initialProps: {
          blocked: false,
          snap: snapshot("epoch-1"),
          board: [boardTask("t-1", "open"), boardTask("t-2", "open")],
        },
      },
    );

    expect(result.current.toasts).toEqual([]);

    // Transition adds one crit (epoch drift), one warn (t-1 blocked), one ok (t-2 done).
    rerender({
      blocked: false,
      snap: snapshot("epoch-2"),
      board: [boardTask("t-1", "blocked"), boardTask("t-2", "done")],
    });

    expect(result.current.toasts.map((toast) => toast.severity)).toEqual(["crit", "warn", "ok"]);
    const critId = result.current.toasts[0]!.id;

    // After 8.5s, warn and ok auto-dismiss, while crit remains sticky until manually dismissed.
    act(() => {
      vi.advanceTimersByTime(8_500);
    });
    expect(result.current.toasts).toHaveLength(1);
    expect(result.current.toasts[0]!.severity).toBe("crit");

    // Manual dismiss clears the sticky critical toast.
    act(() => {
      result.current.dismiss(critId);
    });
    expect(result.current.toasts).toEqual([]);
  });

const EMPTY_BOARD: readonly BoardTask[] = [];
const EMPTY_CONFLICTS: readonly BranchConflictView[] = [];
const EMPTY_DEAD_LETTERS: readonly DeadLetterView[] = [];

  it("clears all toasts and pending timers when the shell locks", () => {
    const { result, rerender } = renderHook(
      ({ blocked, snap }: { blocked: boolean; snap: FleetSnapshot | null }) =>
        useCockpitToasts({
          blocked,
          snapshot: snap,
          board: EMPTY_BOARD,
          conflicts: EMPTY_CONFLICTS,
          deadLetters: EMPTY_DEAD_LETTERS,
        }),
      {
        initialProps: {
          blocked: false,
          snap: snapshot("epoch-1"),
        },
      },
    );

    rerender({ blocked: false, snap: snapshot("epoch-2") });
    expect(result.current.toasts).toHaveLength(1);

    rerender({ blocked: true, snap: snapshot("epoch-2") });
    expect(result.current.toasts).toEqual([]);
  });
});
