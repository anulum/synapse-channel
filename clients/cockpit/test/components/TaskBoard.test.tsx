// @vitest-environment jsdom
// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — task board behaviour tests

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TaskBoard } from "../../src/components/TaskBoard";
import type { BoardBucket, BoardTask } from "../../src/lib/board";
import { identText } from "../identText";

/** The one dependency chip that names `taskId`. */
function chip(taskId: string): HTMLElement {
  const chips = screen
    .getAllByText(identText(taskId))
    .map((element) => element.closest<HTMLElement>(".dep-chip"))
    .filter((element): element is HTMLElement => element !== null);
  expect(chips).toHaveLength(1);
  return chips[0]!;
}

afterEach(cleanup);

function task(taskId: string, bucket: BoardBucket, overrides: Partial<BoardTask> = {}): BoardTask {
  return {
    taskId,
    title: "",
    status: bucket === "done" ? "done" : bucket === "blocked" ? "blocked" : "declared",
    bucket,
    dependsOn: [],
    unblocks: [],
    ...overrides,
  };
}

describe("TaskBoard", () => {
  it("reopens the whole requested group and leaves subsequent local queries editable", async () => {
    const tasks = [
      task("WAIT-1", "blocked"), task("WAIT-2", "blocked", { status: "open" }),
      task("BUILD-1", "open", { status: "in_progress" }),
    ];
    const view = render(<TaskBoard connected tasks={tasks} />);
    const search = screen.getByRole<HTMLInputElement>("textbox");
    const user = userEvent.setup();
    for (const group of ["blocked", "blocked", "in_progress"] as const) {
      await user.type(search, "absent");
      expect(screen.queryByRole("listitem")).toBeNull();
      const body = view.container.querySelector<HTMLDivElement>(".panel__body")!;
      if (group === "blocked") body.scrollTop = 90;
      view.rerender(<TaskBoard connected tasks={tasks} requestedGroup={group} />);
      expect(body.scrollTop).toBe(0);
      view.rerender(<TaskBoard connected tasks={tasks} />);
      expect(search.value).toBe("");
      expect(screen.getAllByRole("listitem")).toHaveLength(group === "blocked" ? 2 : 1);
      expect(screen.getByText(identText(group === "blocked" ? "WAIT-2" : "BUILD-1"))).toBeTruthy();
    }
  });

  it("names split identifiers exactly and focuses the subject on a status click", async () => {
    const inspect = vi.fn();
    render(<TaskBoard connected tasks={[
      task("LIGHT-204", "open", { title: "Review" }), task("LIGHT-205", "blocked"),
    ]} onInspect={inspect} />);
    const button = screen.getByRole("button", { name: "LIGHT-204 Review" });
    expect(screen.getByRole("button", { name: "LIGHT-205" }).getAttribute("aria-haspopup")).toBe("dialog");
    await userEvent.click(screen.getByText("declared"));
    expect(document.activeElement).toBe(button);
    expect(inspect).toHaveBeenCalledExactlyOnceWith("LIGHT-204");
  });

  it("distinguishes waiting, empty board, and no-match states", async () => {
    render(<TaskBoard tasks={[]} connected={false} />);
    expect(screen.getByText("Waiting for the hub.")).toBeTruthy();
    cleanup();
    render(<TaskBoard tasks={[]} connected />);
    expect(screen.getByText("The board is empty — no tasks declared.")).toBeTruthy();
    cleanup();
    render(<TaskBoard tasks={[task("t-1", "open")]} connected />);
    await userEvent.type(screen.getByLabelText("Find a task by id or title"), "nothing-matches");
    // Typed input lands keystroke by keystroke; wait out the last render.
    await waitFor(() => expect(screen.getByText("No task matches the query.")).toBeTruthy());
    expect(screen.getByText("0 of 1 shown")).toBeTruthy();
    await userEvent.click(screen.getByText("reset"));
    expect(screen.queryByText("No task matches the query.")).toBeNull();
  });

  it("counts blocked loudly, verdicts dependency edges, and shows unblocks on done rows", () => {
    render(
      <TaskBoard
        connected
        tasks={[
          task("t-blocked", "blocked", {
            title: "wire it",
            dependsOn: [
              { taskId: "t-done", satisfied: true, missing: false, status: "done" },
              { taskId: "t-ghost", satisfied: false, missing: true, status: "missing" },
              { taskId: "t-wip", satisfied: false, missing: false, status: "doing" },
            ],
          }),
          task("t-done", "done", { unblocks: ["t-blocked"] }),
        ]}
      />,
    );
    expect(screen.getByText("1 blocked")).toBeTruthy();
    expect(chip("t-done").textContent).toBe("✓t-done");
    expect(chip("t-done").className).toContain("dep-chip--satisfied");
    expect(chip("t-ghost").textContent).toBe("✕t-ghost");
    expect(chip("t-ghost").className).toContain("dep-chip--missing");
    expect(chip("t-wip").textContent).toBe("…t-wip");
    expect(chip("t-wip").className).toContain("dep-chip--waiting");
    expect(chip("t-blocked").title).toBe("t-done (done) satisfies one prerequisite for t-blocked.");
    expect(chip("t-blocked").textContent).toBe("↳t-blocked");
    expect(chip("t-blocked").className).toContain("dep-chip--unblocks");
    expect(screen.getByText("wire it")).toBeTruthy();
  });

  it("keeps blockers scoped to the focus and stable through local search and replay", async () => {
    const tasks = [task("manual", "blocked"), task("running", "open")];
    const truncation = { totalTasks: 50, truncated: true, taskCap: 10, closedOmitted: 0, blocked: 9 };
    const { rerender } = render(<TaskBoard connected lens="P/worker" tasks={tasks} truncation={truncation} />);
    expect(screen.getByText("1 blocked")).toBeTruthy();
    expect(screen.queryByText("9 blocked")).toBeNull();
    await userEvent.type(screen.getByLabelText("Find a task by id or title"), "running");
    expect(screen.getByText("1 of 2 shown")).toBeTruthy();
    rerender(<TaskBoard connected tasks={tasks} />);
    expect(screen.getByText("1 blocked")).toBeTruthy();
    expect(screen.queryByText("manual")).toBeNull();
    rerender(<TaskBoard connected lens="P/no-claims" tasks={[]} truncation={truncation} />);
    expect(screen.getByText("No tasks match this focus.")).toBeTruthy();
    expect(screen.queryByText("9 blocked")).toBeNull();
  });

  it("filters by bucket chips and finds by text", async () => {
    render(
      <TaskBoard
        connected
        tasks={[task("t-a", "open", { title: "alpha work" }), task("t-b", "ready"), task("t-c", "done")]}
      />,
    );
    expect(screen.getByText("open 1")).toBeTruthy();
    await userEvent.click(screen.getByText("ready 1"));
    expect(screen.queryByText("t-a")).toBeNull();
    expect(screen.getByText("t-b")).toBeTruthy();
    await userEvent.click(screen.getByText("ready 1"));
    await userEvent.type(screen.getByLabelText("Find a task by id or title"), "alpha");
    expect(screen.getByText("t-a")).toBeTruthy();
    expect(screen.queryByText("t-b")).toBeNull();
  });

  it("collapses the done tail unless the board is being searched", async () => {
    const tasks = [
      task("t-open", "open"),
      ...Array.from({ length: 9 }, (_, index) => task(`t-done-${index}`, "done")),
    ];
    render(<TaskBoard connected tasks={tasks} />);
    expect(screen.getByText("+3 more done")).toBeTruthy();
    await userEvent.click(screen.getByText("done 9"));
    expect(screen.queryByText("+3 more done")).toBeNull();
  });

  it("labels a cap without treating the global total as the size of one person's work", () => {
    const tasks = [task("inspect", "blocked", { dependsOn: [
      { taskId: "unseen", missing: false, satisfied: false, status: "not_loaded" },
    ] })];
    const limits = { totalTasks: 500, truncated: true, taskCap: 20, closedOmitted: 0, blocked: 9 };
    const view = render(<TaskBoard connected lens="P/a" tasks={tasks} truncation={limits} />);
    expect(screen.queryByText("1 of 500")).toBeNull();
    expect(screen.getByText("capped reply")).toBeTruthy();
    expect(chip("unseen").textContent).toBe("?unseen");
    expect(chip("unseen").title).toContain("Not loaded");
    view.rerender(<TaskBoard connected tasks={tasks} truncation={{ ...limits, totalTasks: null }} />);
    expect(screen.getByText("capped reply")).toBeTruthy();
  });

  it("states the hub's cap signal in the head count", () => {
    render(
      <TaskBoard
        connected
        tasks={[task("t-1", "open")]}
        truncation={{ totalTasks: 500, truncated: true, taskCap: null, closedOmitted: 0, blocked: null }}
      />,
    );
    expect(screen.getByText("1 of 500")).toBeTruthy();
    expect(screen.getByText("capped reply")).toBeTruthy();
  });

  it("heads the board with the hub's blocked count, not the rows it happens to show", () => {
    const { rerender } = render(
      <TaskBoard
        connected
        tasks={[task("t-1", "blocked"), task("t-2", "open")]}
        truncation={{ totalTasks: null, truncated: false, taskCap: null, closedOmitted: 0, blocked: 9 }}
      />,
    );
    expect(screen.getByText("9 blocked")).toBeTruthy();
    // A replayed moment has no headline: its own rows, counted by the same rule.
    rerender(<TaskBoard connected tasks={[task("t-1", "blocked"), task("t-2", "open")]} />);
    expect(screen.getByText("1 blocked")).toBeTruthy();
  });

  it("says how many closed tasks the bounded snapshot counted but did not load", () => {
    const { rerender } = render(
      <TaskBoard
        connected
        tasks={[task("t-1", "open")]}
        truncation={{ totalTasks: null, truncated: false, taskCap: null, closedOmitted: 415, blocked: null }}
      />,
    );
    expect(screen.getByText("415 closed not loaded")).toBeTruthy();
    rerender(
      <TaskBoard
        connected
        tasks={[task("t-1", "open")]}
        truncation={{ totalTasks: null, truncated: false, taskCap: null, closedOmitted: 0, blocked: null }}
      />,
    );
    expect(screen.queryByText(/closed not loaded/)).toBeNull();
  });

  it("opens the task drawer on row click and downloads the shown board as a report", async () => {
    const onInspect = vi.fn();
    // jsdom ships no createObjectURL at all, so these are installed, not spied.
    const objectUrl = vi.fn().mockReturnValue("blob:report");
    const revoke = vi.fn();
    Object.assign(URL, { createObjectURL: objectUrl, revokeObjectURL: revoke });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<TaskBoard connected tasks={[task("t-1", "open")]} onInspect={onInspect} lens="quantum/claude" />);
    await userEvent.click(screen.getByText("t-1"));
    expect(onInspect).toHaveBeenCalledWith("t-1");
    await userEvent.click(screen.getByText("report"));
    expect(objectUrl).toHaveBeenCalledTimes(1);
    expect(click).toHaveBeenCalledTimes(1);
    expect(revoke).toHaveBeenCalledWith("blob:report");
    click.mockRestore();
  });

  it("highlights only the task carried by the shared selection", () => {
    render(
      <TaskBoard
        connected
        tasks={[task("t-selected", "ready"), task("t-other", "open")]}
        selection={{ kind: "task", id: "t-selected" }}
      />,
    );
    expect(screen.getByText(identText("t-selected")).closest("li")?.className).toContain("context-match");
    expect(screen.getByText(identText("t-selected")).closest("li")?.getAttribute("aria-current")).toBe("true");
    expect(screen.getByText("t-other").closest("li")?.className).not.toContain("context-match");
  });
});

describe("TaskBoard cap headroom", () => {
  it("states the active cap quietly and turns loud from nine tenths full", () => {
    render(
      <TaskBoard
        connected
        tasks={[task("t-1", "open")]}
        truncation={{ totalTasks: 100, truncated: false, taskCap: 500, closedOmitted: 0, blocked: null }}
      />,
    );
    expect(screen.getByText("cap 500")).toBeTruthy();
    expect(screen.queryByText(/near cap/)).toBeNull();
    cleanup();
    render(
      <TaskBoard
        connected
        tasks={[task("t-1", "open")]}
        truncation={{ totalTasks: 450, truncated: false, taskCap: 500, closedOmitted: 0, blocked: null }}
      />,
    );
    expect(screen.getByText("near cap · 450/500").className).toContain("panel__sub--warn");
    expect(screen.queryByText("cap 500")).toBeNull();
  });

  it("shows no gauge at all while the board is served uncapped", () => {
    render(
      <TaskBoard connected tasks={[task("t-1", "open")]} truncation={{ totalTasks: null, truncated: false, taskCap: null, closedOmitted: 0, blocked: null }} />,
    );
    expect(screen.queryByText(/cap /)).toBeNull();
  });
});
