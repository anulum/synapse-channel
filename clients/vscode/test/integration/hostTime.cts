// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — waits of the Extension Host acceptance, taken from the host that runs it

import { availableParallelism, loadavg } from "node:os";

/** Runnable tasks per processor, and never less than one; Windows reports no load. */
const FACTOR = Math.max(1, (loadavg()[0] ?? 0) / Math.max(1, availableParallelism()));

/**
 * Lengthen a wait that is enough on an idle host by the load of this one.
 * `clients/cockpit/test/hostTime.ts` holds the same rule for the tests that Vitest runs;
 * these files are compiled on their own and cannot import it.
 */
export function onThisHost(idleHostMs: number): number {
  return Math.ceil(idleHostMs * FACTOR);
}

/** The guard for something that must start, answer or appear. It ends the wait only on a hang. */
export const HANG_GUARD_MS = onThisHost(60_000);
