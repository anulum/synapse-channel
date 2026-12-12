// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — dependency evidence from the board being inspected

import type { JSX } from "react";
import { useCockpitI18n } from "../context/CockpitI18n";
import { unknownDependency, type BoardTask } from "../lib/board";
import type { TaskDetail } from "../lib/detail";

/** Count pending edges independently of manual blocks and the task's own status. */
function Unmet({ row }: { readonly row: BoardTask }): JSX.Element {
  const { t } = useCockpitI18n();
  const unknown = row.dependsOn.filter(unknownDependency).length;
  const count = row.dependsOn.filter((edge) => !edge.satisfied).length - unknown;
  return <span>{unknown > 0
    ? t("board.unresolved", { count, unknown })
    : t("board.unmet", { count, total: row.dependsOn.length })}</span>;
}

/** Show both directions of the graph without inferring readiness from a single edge. */
export function TaskDependencies({ detail }: { readonly detail: TaskDetail }): JSX.Element | null {
  const { t } = useCockpitI18n();
  const { task, dependents } = detail;
  if (task === null) return null;
  return <>
    {task.dependsOn.length > 0 && <>
      <span className="drawer__section">{t("board.prerequisites")}</span>
      <p className="drawer__note"><Unmet row={task} /></p>
      <ul className="drawer__list" aria-label={t("board.prerequisites")}>
        {task.dependsOn.map((chip) => (
          <li key={chip.taskId} className="drawer__item">
            <span className="drawer__item-id">{chip.taskId}</span>
            <span className="drawer__item-note">
              {unknownDependency(chip) ? t("board.notLoaded") : <>
                <span>{t(chip.missing ? "board.missing" : chip.satisfied ? "board.satisfied" : "board.waiting")}</span>
                {!chip.missing && chip.status !== "" && " · " + (
                  chip.status === "not_loaded" ? t("board.notLoaded") : chip.status
                )}
              </>}
            </span>
          </li>
        ))}
      </ul>
    </>}
    {dependents.length > 0 && <>
      <span className="drawer__section">{t("board.dependents")}</span>
      <ul className="drawer__list" aria-label={t("board.dependents")}>
        {dependents.map(({ taskId, row }) => (
          <li key={taskId} className="drawer__item">
            <span className="drawer__item-id">{taskId}</span>
            <span className="drawer__item-note">
              {row === null ? t("board.notLoaded") : <>
                {row.bucket === row.status ? row.status : row.bucket + " · " + row.status}
                {" · "}<Unmet row={row} />
              </>}
            </span>
          </li>
        ))}
      </ul>
    </>}
  </>;
}
