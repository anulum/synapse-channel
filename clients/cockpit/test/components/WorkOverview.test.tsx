// @vitest-environment jsdom
// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — scoped overview behaviour

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it } from "vitest";
import { WorkOverview } from "../../src/components/WorkOverview";
import type { BoardTask } from "../../src/lib/board";
import type { RosterEntry } from "../../src/lib/roster";

afterEach(cleanup);

const member: RosterEntry = {
  agent: "P/worker", status: "holding", seat: "listening", deaf: null,
  activeClaims: [], staleClaims: [], paths: [], inConflict: false, roles: [],
};

/** Rows use the board's classification, including unresolved prerequisites. */
function row(taskId: string, status: string, bucket: BoardTask["bucket"]): BoardTask {
  return { taskId, status, bucket, title: "", dependsOn: [], unblocks: [] };
}

it("shows the first subject in board order and passes its complete identity to inspection", async () => {
  const actions: string[] = [];
  const inspect = (id: string) => { actions.push(id); };
  const tasks = [
    row("dependency", "open", "blocked"), row("manual", "blocked", "blocked"),
    row("ready", "open", "ready"), row("unassigned", "open", "open"),
    row("design", "in_progress", "open"), row("build", "in_progress", "open"),
    row("finished", "done", "done"),
  ];
  const user = userEvent.setup();
  render(<WorkOverview current partial showList={inspect} roster={[member]} tasks={tasks} inspectAgent={inspect} inspectTask={inspect} />);
  expect(screen.getByText("Shown tasks only")).toBeTruthy();
  for (const name of ["Team 1", "In progress 2", "Blocked 2"]) {
    await user.click(screen.getByRole("button", { name }));
  }
  expect(actions.splice(0)).toEqual(["roster", "in_progress", "blocked"]);
  for (const name of ["Team 1 P/worker", "In progress 2 design", "Blocked 2 dependency"]) {
    await user.click(screen.getByRole("button", { name }));
  }
  expect(actions).toEqual(["P/worker", "design", "dependency"]);
});

it("withdraws previous names and counts while stale and shows real zeros on recovery", () => {
  const unexpected = () => { throw new Error("No subject to open"); };
  const props = { showList: unexpected, inspectAgent: unexpected, inspectTask: unexpected, partial: false };
  const { rerender } = render(<WorkOverview {...props} current roster={[member]} tasks={[row("work", "in_progress", "open")]} />);
  expect(screen.getByText("work")).toBeTruthy();
  rerender(<WorkOverview {...props} current={false} roster={[member]} tasks={[row("work", "in_progress", "open")]} />);
  expect(screen.getByRole("region").textContent).toBe("Waiting for a current snapshot");
  rerender(<WorkOverview {...props} current roster={[]} tasks={[]} />);
  expect(screen.getAllByText("0")).toHaveLength(3);
  expect(screen.queryByRole("button")).toBeNull();
  expect(screen.queryByText("Shown tasks only")).toBeNull();
});
