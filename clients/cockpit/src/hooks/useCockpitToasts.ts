// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — live fleet transition-toast lifecycle

import { useCallback, useEffect, useRef, useState } from "react";

import type { BoardTask } from "../lib/board";
import type { BranchConflictView } from "../lib/claims";
import type { DeadLetterView } from "../lib/deadLetters";
import { factsOf, toastsBetween, type FleetFacts, type Toast } from "../lib/toasts";
import type { FleetSnapshot } from "../types";

export interface CockpitToastController {
  readonly toasts: readonly Toast[];
  readonly dismiss: (id: string) => void;
}

interface ToastControllerOptions {
  readonly blocked: boolean;
  readonly snapshot: FleetSnapshot | null;
  readonly board: readonly BoardTask[];
  readonly conflicts: readonly BranchConflictView[];
  readonly deadLetters: readonly DeadLetterView[];
}

const TOAST_SEVERITY_RANK: Readonly<Record<Toast["severity"], number>> = {
  crit: 0,
  warn: 1,
  ok: 2,
};

/** Keep critical alerts ahead of warning/info toasts without reordering ties. */
function orderToastsBySeverity(items: readonly Toast[]): readonly Toast[] {
  return [...items].sort(
    (left, right) => TOAST_SEVERITY_RANK[left.severity] - TOAST_SEVERITY_RANK[right.severity],
  );
}

/** Announce live state transitions once; critical alerts stay sticky until dismissed. */
export function useCockpitToasts({
  blocked,
  snapshot,
  board,
  conflicts,
  deadLetters,
}: ToastControllerOptions): CockpitToastController {
  const [toasts, setToasts] = useState<readonly Toast[]>([]);
  const previousFacts = useRef<FleetFacts | null>(null);
  const timers = useRef<Set<ReturnType<typeof setTimeout>>>(new Set());

  const dismiss = useCallback((id: string) => {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);

  useEffect(() => {
    const activeTimers = timers.current;
    return () => {
      for (const timer of activeTimers) clearTimeout(timer);
    };
  }, []);

  useEffect(() => {
    if (blocked) {
      for (const timer of timers.current) clearTimeout(timer);
      timers.current.clear();
      previousFacts.current = null;
      setToasts((current) => (current.length === 0 ? current : []));
      return;
    }
    if (snapshot === null) return;

    const facts = factsOf(board, conflicts, deadLetters, snapshot.risk, snapshot.config_epoch);
    const fresh = toastsBetween(previousFacts.current, facts);
    previousFacts.current = facts;
    if (fresh.length === 0) return;
    setToasts((current) => {
      const seen = new Set(current.map((toast) => toast.id));
      const added = fresh.filter((toast) => !seen.has(toast.id));
      return orderToastsBySeverity([...current, ...added]);
    });
    const transientIds = fresh
      .filter((toast) => toast.severity !== "crit")
      .map((toast) => toast.id);
    if (transientIds.length === 0) return;
    const timer = setTimeout(() => {
      timers.current.delete(timer);
      setToasts((current) => current.filter((toast) => !transientIds.includes(toast.id)));
    }, 8_000);
    timers.current.add(timer);
  }, [blocked, board, conflicts, deadLetters, snapshot]);

  return { toasts, dismiss };
}
