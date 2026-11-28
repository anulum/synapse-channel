// @vitest-environment jsdom
// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — toast stack behaviour tests

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastStack } from "../../src/components/ToastStack";
import type { Toast } from "../../src/lib/toasts";

afterEach(cleanup);

function toast(id: string, severity: Toast["severity"], text: string): Toast {
  return { id, severity, text };
}

describe("ToastStack", () => {
  it("renders nothing at all when there are no toasts", () => {
    const { container } = render(<ToastStack toasts={[]} onDismiss={() => {}} />);
    expect(container.innerHTML).toBe("");
  });

  it("announces politely, glyphs each severity, and dismisses on click", async () => {
    const onDismiss = vi.fn();
    render(
      <ToastStack
        toasts={[
          toast("a", "crit", "epoch drifted"),
          toast("b", "warn", "task t-1 blocked"),
          toast("c", "ok", "task t-2 done"),
        ]}
        onDismiss={onDismiss}
      />,
    );
    const alertRegion = screen.getByRole("alert");
    expect(alertRegion.getAttribute("aria-live")).toBe("assertive");
    expect(alertRegion.textContent).toContain("epoch drifted");
    const region = screen.getByRole("status");
    expect(region.getAttribute("aria-live")).toBe("polite");
    expect(screen.getByText("epoch drifted").textContent).toContain("●");
    expect(screen.getByText("task t-1 blocked").textContent).toContain("!");
    expect(screen.getByText("task t-2 done").textContent).toContain("✓");
    await userEvent.click(screen.getByText("task t-1 blocked"));
    expect(onDismiss).toHaveBeenCalledWith("b");
  });

  it("prioritises critical alerts ahead of lower-severity toasts across the 4-toast cap", () => {
    render(
      <ToastStack
        toasts={[
          toast("o1", "ok", "ok one"),
          toast("o2", "ok", "ok two"),
          toast("o3", "ok", "ok three"),
          toast("o4", "ok", "ok four"),
          toast("c1", "crit", "critical alert"),
        ]}
        onDismiss={() => {}}
      />,
    );
    const alertRegion = screen.getByRole("alert");
    expect(alertRegion.textContent).toContain("critical alert");
    expect(screen.getAllByRole("button")).toHaveLength(4);
    expect(screen.getByText("+1 more")).toBeTruthy();
  });

  it("caps at four shown and states the queue honestly", () => {
    render(
      <ToastStack
        toasts={["a", "b", "c", "d", "e", "f"].map((id) => toast(id, "ok", `toast ${id}`))}
        onDismiss={() => {}}
      />,
    );
    expect(screen.getAllByRole("button")).toHaveLength(4);
    expect(screen.getByText("+2 more")).toBeTruthy();
  });
});
