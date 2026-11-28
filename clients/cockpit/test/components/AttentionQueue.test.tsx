// @vitest-environment jsdom
// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — attention queue expansion and server truncation tests

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AttentionQueue } from "../../src/components/AttentionQueue";
import type { AttentionItem } from "../../src/lib/attention";
import type { AttentionFeedState } from "../../src/lib/attentionFeed";

afterEach(() => {
  cleanup();
});

function makeItems(count: number, level: "critical" | "warning" = "warning"): AttentionItem[] {
  return Array.from({ length: count }, (_, idx) => ({
    id: `item:${level}:${idx}`,
    level,
    kind: "blocked_task",
    subject: `task-${idx}`,
    evidence: `evidence ${idx}`,
    observedAt: 1000 + idx,
    action: null,
  }));
}

describe("AttentionQueue", () => {
  it("expands progressively past 50 items and resets on filter change", async () => {
    const user = userEvent.setup();
    const items = [...makeItems(5, "critical"), ...makeItems(65, "warning")];
    render(<AttentionQueue items={items} connected />);

    expect(screen.getAllByRole("listitem")).toHaveLength(50);
    expect(screen.getByText("+20 more signals")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Show more" }));
    expect(screen.getAllByRole("listitem")).toHaveLength(70);
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();

    await user.click(screen.getByRole("button", { name: /warning/ }));
    expect(screen.getAllByRole("listitem")).toHaveLength(50);
    expect(screen.getByText("+15 more signals")).toBeTruthy();
  });

  it("displays server-side truncation notice and routes operation_contradiction to Operations", async () => {
    const user = userEvent.setup();
    const onInspectOperation = vi.fn();
    const stored: AttentionFeedState = {
      status: "live",
      fetchedAt: 2000,
      error: null,
      data: {
        state: "active",
        remaining: 17,
        snoozedCount: 0,
        alerts: [
          {
            key: "operation-contradiction:op-77",
            kind: "operation_contradiction",
            subject: "op-77",
            severity: "critical",
            state: "open",
            action: "Inspect the operation chain",
            observedAt: 1999,
            expiresAt: null,
          },
        ],
      },
    };
    render(
      <AttentionQueue
        items={[]}
        stored={stored}
        connected
        onInspectOperation={onInspectOperation}
      />,
    );
    expect(screen.getByText("+17 more in owner-local store (showing top 200)")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "open operation" }));
    expect(onInspectOperation).toHaveBeenCalledWith("op-77");
  });
});
