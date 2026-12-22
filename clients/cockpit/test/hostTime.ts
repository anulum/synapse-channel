// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — how long a test waits, taken from the host that runs it

import { availableParallelism, loadavg } from "node:os";

/** Runnable tasks per processor, and never less than one. */
export function loadFactor(load: number, processors: number): number {
  return Math.max(1, load / Math.max(1, processors));
}

const FACTOR = loadFactor(loadavg()[0] ?? 0, availableParallelism());

/**
 * Lengthen a wait that is enough on an idle host by this host's load at the start
 * of the run. It is for a wait that ends as soon as its condition holds. A time
 * that is itself the subject of a test, such as how long the network is watched,
 * stays as it is. Windows reports no load, so there the wait keeps its length.
 */
export function onThisHost(idleHostMs: number): number {
  return Math.ceil(idleHostMs * FACTOR);
}

/** The guard for a process that must start, answer or end; `tests/hang_guard.py` has the same. */
export const HANG_GUARD_MS = onThisHost(60_000);
