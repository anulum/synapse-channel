// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — the board as a Markdown report, stated scope included

// A standup or a handover wants the board as text. The report renders the
// SHOWN board — whatever query or focus narrowed it — and says so in its
// header, with counts per bucket and each task's dependency verdicts, so a
// pasted report can never masquerade as the whole plan when it is a slice.

import { unknownDependency, type BoardTask, type BoardTruncation } from "./board";
import { BOARD_GROUPS, boardGroup } from "./boardFilter";
import type { SnapshotStatus } from "./snapshotStore";
import type { ScopeSummary } from "../types";

/** Attribute the rows to the received snapshot or the actual replay position, never the URL alone. */
export function boardReportSource(
  scope: Pick<ScopeSummary, "scope" | "applied"> | null,
  advisory: boolean,
  status: SnapshotStatus,
  replaySequence?: number,
): string {
  if (replaySequence !== undefined) return `whole hub replay at sequence ${replaySequence}`;
  const name = scope === null ? "scope unavailable" :
    scope.applied || scope.scope === "all" ? scope.scope : "requested scope not applied";
  return `${advisory ? "advisory" : "snapshot"} ${name} · ${status}`;
}

/** Keep the limits of the source separate from the user's local board filters. */
export function boardReportScope(
  source: string, limits: BoardTruncation | undefined, lens: string, constrained: boolean, folded: number,
): string {
  const parts = [source];
  if (limits?.truncated) {
    parts.push(limits.totalTasks === null ? "capped reply" : `capped reply from ${limits.totalTasks} tasks`);
  }
  if (limits && limits.closedOmitted > 0) {
    const count = limits.closedOmitted;
    parts.push(`${count} closed ${count === 1 ? "task" : "tasks"} omitted`);
  }
  if (lens !== "") parts.push(`focus ${lens}`);
  if (constrained) parts.push("board query applied");
  if (folded > 0) parts.push(`includes ${folded} collapsed ${folded === 1 ? "row" : "rows"}`);
  return parts.join(" · ");
}

function taskLine(task: BoardTask): string {
  const deps =
    task.dependsOn.length === 0
      ? ""
      : ` — depends on ${task.dependsOn
          .map((chip) => `${chip.taskId} (${chip.missing ? "missing" : chip.satisfied ? "satisfied" : unknownDependency(chip) ? "not loaded" : "waiting"})`)
          .join(", ")}`;
  const relation = task.bucket === "done" ? "satisfied prerequisite for" : "gates";
  const unblocks = task.unblocks.length === 0 ? "" : ` — ${relation} ${task.unblocks.join(", ")}`;
  const title = task.title === "" ? "" : ` — ${task.title}`;
  return `- \`${task.taskId}\` [${task.status}]${title}${deps}${unblocks}`.replace(/[\r\n]+/gu, " ");
}

/**
 * Render the shown board as Markdown. `scope` names what the reader holds
 * ("snapshot all", "query …", "focus …"); `generatedAt` is injected for
 * reproducibility.
 */
export function renderBoardReport(
  tasks: readonly BoardTask[],
  scope: string,
  generatedAt: string,
): string {
  const lines: string[] = [
    "# Task board report",
    "",
    `- generated: ${generatedAt}`,
    `- scope: ${scope.replace(/[\r\n]+/gu, " ")}`,
    `- tasks: ${tasks.length}`,
    "",
  ];
  for (const bucket of BOARD_GROUPS) {
    const inBucket = tasks.filter((task) => boardGroup(task) === bucket);
    if (inBucket.length === 0) continue;
    lines.push(`## ${bucket} · ${inBucket.length}`, "");
    for (const task of inBucket) lines.push(taskLine(task));
    lines.push("");
  }
  if (tasks.length === 0) lines.push("The shown board is empty.", "");
  return lines.join("\n");
}
