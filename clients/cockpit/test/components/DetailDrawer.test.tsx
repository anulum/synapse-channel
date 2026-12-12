// @vitest-environment jsdom
// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — detail drawer behaviour tests

import { cleanup, render, screen } from "@testing-library/react";
import { createPortal } from "react-dom";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DetailDrawer } from "../../src/components/DetailDrawer";
import { taskDetail, type AgentDetail, type TaskDetail } from "../../src/lib/detail";
import { CockpitI18nProvider } from "../../src/context/CockpitI18n";
import { formatMessage, SUPPORTED_LOCALES } from "../../src/lib/i18n";
import { parseStateAt } from "../../src/lib/stateAt";
import type { ClaimView } from "../../src/lib/claims";
import type { CockpitEvent } from "../../src/types";

afterEach(cleanup);

function claimView(taskId: string, options: { stale?: boolean; paths?: string[] } = {}): ClaimView {
  return {
    claim: {
      task_id: taskId,
      owner: "quantum/claude",
      lease_expires_at: null,
      paths: options.paths ?? [],
      stale: options.stale ?? false,
      git: null,
    },
    urgency: options.stale === true ? "stale" : "held",
    inConflict: false,
    secondsToExpiry: null,
  };
}

function eventOf(seq: number, label: string): CockpitEvent {
  return {
    seq,
    ts: 1_751_800_000 + seq,
    kind: "claim",
    lane: "claims",
    severity: 0.5,
    actor: "quantum/claude",
    label,
    taskId: "t-1",
  };
}

const AGENT: AgentDetail = {
  name: "quantum/claude",
  entry: {
    agent: "quantum/claude",
    status: "holding",
    seat: "listening",
    deaf: null,
    activeClaims: [],
    staleClaims: [],
    paths: [],
    inConflict: true,
    roles: ["reviewer"],
  },
  claims: [claimView("t-1", { paths: ["src/a.py"] }), claimView("t-2", { stale: true })],
  deadLetters: [
    { target: "quantum/claude", count: 3, lastSender: "CEO", lastTs: 1 },
    { target: "quantum/claude-tx", count: 2, lastSender: "", lastTs: null },
  ],
  recentEvents: [eventOf(9, "claimed t-1")],
  moreEvents: 4,
};

const TASK: TaskDetail = {
  asOfSeq: null,
  taskId: "t-1",
  task: {
    taskId: "t-1",
    title: "wire the approvals surface",
    status: "doing",
    bucket: "blocked",
    dependsOn: [
      { taskId: "t-0", satisfied: true, missing: false, status: "done" },
      { taskId: "t-ghost", satisfied: false, missing: true, status: "missing" },
    ],
    unblocks: ["t-2", "t-3"],
  },
  dependents: [{ taskId: "t-2", row: null }, { taskId: "t-3", row: null }],
  claim: claimView("t-1"),
  recentEvents: [],
  moreEvents: 0,
};

describe("DetailDrawer", () => {
  it("does not handle Escape while closed", async () => {
    const close = vi.fn();
    render(<DetailDrawer onClose={close} onFilterLog={() => {}} />);
    await userEvent.keyboard("{Escape}");
    expect(close).not.toHaveBeenCalled();
  });

  it("dismisses a portalled detail when the originating graphic leaves the page", async () => {
    const close = vi.fn();
    const view = render(<><svg tabIndex={0} aria-label="activity" /><div data-testid="host" /></>);
    const graphic = view.container.querySelector("svg");
    if (!graphic) throw new Error("Missing activity graphic");
    graphic.focus();
    expect(document.activeElement).toBe(graphic);
    const root = screen.getByTestId("host").attachShadow({ mode: "open" });
    view.rerender(<>
      <svg tabIndex={0} aria-label="activity" />
      <div data-testid="host" />
      {createPortal(<DetailDrawer task={TASK} onClose={close} onFilterLog={() => {}} />, root)}
    </>);
    expect(root.activeElement).toBe(root.querySelector("button"));
    await userEvent.keyboard("{Escape}");
    expect(close).toHaveBeenCalledOnce();
    view.unmount();
    expect(document.activeElement).toBe(document.body);
  });

  it("restores a surviving container when a live roster removes the opener", () => {
    const close = vi.fn();
    const view = render(<>
      <div tabIndex={0} aria-label="roster container"><button>inspect</button></div>
      <div inert>already unavailable</div>
      <DetailDrawer onClose={close} onFilterLog={() => {}} />
    </>);
    const opener = screen.getByRole("button", { name: "inspect" });
    opener.focus();
    view.rerender(<>
      <div tabIndex={0} aria-label="roster container"><button>inspect</button></div>
      <div inert>already unavailable</div>
      <DetailDrawer task={TASK} onClose={close} onFilterLog={() => {}} onTrace={() => {}} />
    </>);
    view.rerender(<>
      <div tabIndex={0} aria-label="roster container" />
      <div inert>already unavailable</div>
      <DetailDrawer onClose={close} onFilterLog={() => {}} />
    </>);
    expect(document.activeElement).toBe(screen.getByLabelText("roster container"));
    expect(screen.getByText("already unavailable").hasAttribute("inert")).toBe(true);
  });

  it("contains focus without resetting it on live updates and restores the opener", async () => {
    const firstClose = vi.fn();
    const nextClose = vi.fn();
    const view = render(<>
      <button>inspect</button>
      <DetailDrawer onClose={firstClose} onFilterLog={() => {}} />
    </>);
    const opener = screen.getByRole("button", { name: "inspect" });
    opener.focus();
    view.rerender(<>
      <button>inspect</button>
      <DetailDrawer agent={AGENT} onClose={firstClose} onFilterLog={() => {}} />
    </>);
    expect(screen.getByRole("dialog", { name: "Agent quantum/claude" })).toBeTruthy();
    const close = screen.getByRole("button", { name: "Close the drawer" });
    const filter = screen.getByRole("button", { name: "filter log" });
    expect(document.activeElement).toBe(close);
    expect(opener.hasAttribute("inert")).toBe(true);
    await userEvent.tab();
    expect(document.activeElement).toBe(filter);
    await userEvent.tab({ shift: true });
    expect(document.activeElement).toBe(close);
    await userEvent.tab({ shift: true });
    const title = screen.getByTitle("quantum/claude");
    expect(document.activeElement).toBe(title);
    await userEvent.tab({ shift: true });
    expect(document.activeElement).toBe(filter);
    view.rerender(<>
      <button>inspect</button>
      <DetailDrawer agent={{ ...AGENT, moreEvents: 8 }} onClose={nextClose} onFilterLog={() => {}} />
    </>);
    expect(document.activeElement).toBe(filter);
    await userEvent.tab();
    expect(document.activeElement).toBe(title);
    await userEvent.tab();
    expect(document.activeElement).toBe(close);
    await userEvent.keyboard("{Escape}");
    expect(nextClose).toHaveBeenCalledOnce();
    expect(firstClose).not.toHaveBeenCalled();
    view.rerender(<>
      <button>inspect</button>
      <DetailDrawer onClose={nextClose} onFilterLog={() => {}} />
    </>);
    expect(opener.hasAttribute("inert")).toBe(false);
    expect(document.activeElement).toBe(opener);
  });

  it("renders nothing when no subject is inspected", () => {
    const { container } = render(
      <DetailDrawer onClose={() => {}} onFilterLog={() => {}} />,
    );
    expect(container.innerHTML).toBe("");
  });

  it("states a seat that is not listening as the hub's projection says, as a warning", () => {
    const entry = { ...AGENT.entry!, seat: "active, not listening" as const };
    render(<DetailDrawer agent={{ ...AGENT, entry }} onClose={() => {}} onFilterLog={() => {}} />);
    expect(screen.getByText("active, not listening").className).toBe("drawer__fact drawer__fact--warn");
    expect(screen.queryByText("listening")).toBeNull();
    expect(screen.queryByText("offline")).toBeNull();
  });

  it("states an observed peer's seat as observed, neither well nor as a warning", () => {
    const entry = { ...AGENT.entry!, seat: "observed" as const };
    render(<DetailDrawer agent={{ ...AGENT, entry }} onClose={() => {}} onFilterLog={() => {}} />);
    expect(screen.getByText("observed").className).toBe("drawer__fact");
  });

  it("states a deaf seat with its last reaction on the hub's clock, or that none was seen", () => {
    const at = 1_783_000_000;
    const heard = { ...AGENT.entry!, deaf: { lastReactionAt: at } };
    const view = render(<DetailDrawer agent={{ ...AGENT, entry: heard }} onClose={() => {}} onFilterLog={() => {}} />);
    const expected = new Date(at * 1000).toLocaleTimeString([], {
      hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
    });
    expect(screen.getByText(`deaf · last reaction ${expected}`).className).toBe("drawer__fact drawer__fact--warn");
    view.unmount();
    const never = { ...AGENT.entry!, deaf: { lastReactionAt: null } };
    render(<DetailDrawer agent={{ ...AGENT, entry: never }} onClose={() => {}} onFilterLog={() => {}} />);
    expect(screen.getByText("deaf · no reaction seen").className).toBe("drawer__fact drawer__fact--warn");
  });

  it("states the agent's condition, claims, unread mailbox, and window overflow", () => {
    render(<DetailDrawer agent={AGENT} onClose={() => {}} onFilterLog={() => {}} />);
    expect(screen.getByLabelText("Agent quantum/claude")).toBeTruthy();
    expect(screen.getByText("listening").className).toBe("drawer__fact drawer__fact--ok");
    expect(screen.queryByText("waker missing")).toBeNull();
    expect(screen.getByText("in conflict")).toBeTruthy();
    expect(screen.getByText("role: reviewer")).toBeTruthy();
    expect(screen.getByText("claims held · 2")).toBeTruthy();
    expect(screen.getByText("held · src/a.py")).toBeTruthy();
    expect(screen.getByText("stale")).toBeTruthy();
    expect(screen.getByText("unread mailbox · 5")).toBeTruthy();
    expect(screen.getByText("3 unread · last from CEO")).toBeTruthy();
    expect(screen.getByText("2 unread · last from —")).toBeTruthy();
    expect(screen.getByText("claimed t-1")).toBeTruthy();
    expect(screen.getByText("+4 more in the window")).toBeTruthy();
  });

  it("states an unknown agent as not in roster with an empty window", () => {
    render(
      <DetailDrawer
        agent={{ name: "ghost", entry: null, claims: [], deadLetters: [], recentEvents: [], moreEvents: 0 }}
        onClose={() => {}}
        onFilterLog={() => {}}
      />,
    );
    expect(screen.getByText("not in roster")).toBeTruthy();
    expect(screen.getByText("Holds nothing right now.")).toBeTruthy();
    expect(screen.getByText("Nothing from it in the observed window.")).toBeTruthy();
  });

  it("shows the task's bucket, holder, dependency verdicts, and unblocks", () => {
    render(<DetailDrawer task={TASK} onClose={() => {}} onFilterLog={() => {}} onTrace={() => {}} />);
    expect(screen.getByText("blocked · doing")).toBeTruthy();
    expect(screen.getByText("held by quantum/claude")).toBeTruthy();
    expect(screen.getByText("wire the approvals surface")).toBeTruthy();
    expect(screen.getByText("satisfied")).toBeTruthy();
    expect(screen.getByText("missing")).toBeTruthy();
    expect(screen.getByText("Unmet prerequisites: 1 of 2")).toBeTruthy();
    expect(screen.getByRole("list", { name: "Dependent tasks" })).toBeTruthy();
    for (const id of ["t-2", "t-3"]) {
      expect(screen.getByText(id).closest("li")?.textContent).toContain("Not loaded");
    }
  });

  it("keeps explicit blocks separate from unmet counts in each locale", () => {
    const state = parseStateAt({ board: {
      tasks: [
        { task_id: "withdrawn", status: "cancelled" },
        { task_id: "review", status: "blocked", depends_on: ["withdrawn"] },
        { task_id: "publish", status: "open", depends_on: ["withdrawn", "review"] },
      ],
    } });
    if (state === null) throw new Error("Expected a replayed board");
    const inspect = (id: string) => <CockpitI18nProvider>
      <DetailDrawer task={taskDetail(id, state.tasks, [], [], 42)} onClose={() => {}} onFilterLog={() => {}} />
    </CockpitI18nProvider>;
    const before = location.href;
    try {
      for (const locale of SUPPORTED_LOCALES) {
        history.replaceState(null, "", "/cockpit/?lang=" + locale);
        const view = render(inspect("withdrawn"));
        expect(screen.getByRole("list", { name: formatMessage(locale, "board.dependents") })).toBeTruthy();
        expect(screen.getByText(formatMessage(locale, "board.historyThrough", { seq: 42 }))).toBeTruthy();
        view.rerender(inspect("review"));
        expect(screen.getByText("blocked", { selector: ".drawer__fact" })).toBeTruthy();
        view.rerender(inspect("withdrawn"));
        const manual = screen.getByText("review").closest("li");
        expect(manual?.textContent).toContain("blocked");
        expect(manual?.textContent).toContain(formatMessage(locale, "board.unmet", { count: 0, total: 1 }));
        expect(screen.getByText("publish").closest("li")?.textContent).toContain(
          formatMessage(locale, "board.unmet", { count: 1, total: 2 }),
        );
        view.rerender(inspect("publish"));
        expect(screen.getByText(formatMessage(locale, "board.waiting")).closest("li")?.textContent).toContain("review");
        expect(screen.getByText(formatMessage(locale, "board.satisfied")).closest("li")?.textContent).toContain("cancelled");
        view.unmount();
      }
    } finally {
      history.replaceState(null, "", before);
    }
  });

  it("counts known unmet edges separately from unavailable evidence under a cap", () => {
    const task = TASK.task;
    if (!task) throw new Error("Missing task fixture");
    const detail = { ...TASK, task: { ...task, dependsOn: [
      ...task.dependsOn,
      { taskId: "unknown", satisfied: false, missing: false, status: "not_loaded" },
      { taskId: "proven", satisfied: true, missing: false, status: "not_loaded" },
    ] } };
    render(<DetailDrawer task={detail} onClose={() => {}} onFilterLog={() => {}} />);
    expect(screen.getByText("Confirmed unmet: 1 · Unknown: 1")).toBeTruthy();
    expect(screen.getByText("unknown").closest("li")?.textContent).toContain("Not loaded");
    expect(screen.getByText("proven").closest("li")?.textContent).toContain("satisfied · Not loaded");
  });

  it("states a task absent from the board", () => {
    render(
      <DetailDrawer
        task={taskDetail("t-x", [], [], [])}
        onClose={() => {}}
        onFilterLog={() => {}}
      />,
    );
    expect(screen.getByText("not on the board")).toBeTruthy();
  });

  it("steers the log and the causality inspector, and closes on Escape and veil", async () => {
    const onClose = vi.fn();
    const onFilterLog = vi.fn();
    const onTrace = vi.fn();
    render(<DetailDrawer task={TASK} onClose={onClose} onFilterLog={onFilterLog} onTrace={onTrace} />);
    await userEvent.click(screen.getByText("filter log"));
    expect(onFilterLog).toHaveBeenCalledWith("t-1");
    await userEvent.click(screen.getByText("trace causality"));
    expect(onTrace).toHaveBeenCalledWith("t-1");
    await userEvent.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(1);
    await userEvent.click(document.querySelector(".drawer-veil") as Element);
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("hides the trace action for agents and without a trace handler", () => {
    render(<DetailDrawer agent={AGENT} onClose={() => {}} onFilterLog={() => {}} onTrace={() => {}} />);
    expect(screen.queryByText("trace causality")).toBeNull();
    cleanup();
    render(<DetailDrawer task={TASK} onClose={() => {}} onFilterLog={() => {}} />);
    expect(screen.queryByText("trace causality")).toBeNull();
  });
});
