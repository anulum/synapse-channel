// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — a test's waits follow the load of its host

import { describe, expect, it } from "vitest";
import { HANG_GUARD_MS, loadFactor, onThisHost } from "./hostTime";

describe("waits taken from the host", () => {
  it.each([
    ["an idle host", 0, 12, 1],
    ["a host with a task for every processor", 12, 12, 1],
    ["a host with three tasks for every processor", 36, 12, 3],
    ["a host that reports no processor", 2, 0, 2],
  ])("%s", (_host, load, processors, factor) => {
    expect(loadFactor(load, processors)).toBe(factor);
  });

  it("never shortens a wait and keeps the order of two waits", () => {
    expect(onThisHost(1_000)).toBeGreaterThanOrEqual(1_000);
    expect(onThisHost(2_000)).toBeGreaterThan(onThisHost(1_000));
    expect(HANG_GUARD_MS).toBe(onThisHost(60_000));
  });
});
