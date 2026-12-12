// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — current team and first items on the scoped task board

import { useMemo, type JSX } from "react";
import { useCockpitI18n } from "../context/CockpitI18n";
import { boardGroup } from "../lib/boardFilter";
import type { BoardTask } from "../lib/board";
import type { RosterEntry } from "../lib/roster";

/** Lists reached from the live summary, within the current scope. */
export type OverviewList = "roster" | "in_progress" | "blocked";

interface OverviewProps {
  readonly showList: (list: OverviewList) => void;
  readonly current: boolean;
  readonly partial: boolean;
  readonly roster: readonly RosterEntry[];
  readonly tasks: readonly BoardTask[];
  readonly inspectAgent: (identity: string) => void;
  readonly inspectTask: (id: string) => void;
}

/** Count the displayed board once, keeping the first row in the board's own order. */
function summarize(tasks: readonly BoardTask[]) {
  let working = 0;
  let blocked = 0;
  let firstWork: BoardTask | undefined;
  let firstBlock: BoardTask | undefined;
  for (const task of tasks) {
    const group = boardGroup(task);
    if (group === "blocked") {
      blocked++;
      firstBlock ??= task;
    } else if (group === "in_progress") {
      working++;
      firstWork ??= task;
    }
  }
  return { working, blocked, firstWork, firstBlock };
}

/** Open the named row directly, without implying an empty or stale view is actionable. */
function Metric({ label, count, name, open, show }: {
  readonly show: () => void;
  readonly label: string;
  readonly count: number;
  readonly name: string | undefined;
  readonly open: () => void;
}): JSX.Element {
  const heading = <><span>{label}</span>{" "}<strong>{count}</strong></>;
  return name === undefined ? <div>{heading}<small>—</small></div> : (
    <div>
      <button type="button" onClick={show}>{heading}</button>
      <button type="button" title={name} data-inspect-id={name} aria-haspopup="dialog"
        aria-label={label + " " + count + " " + name} onClick={open}><small>{name}</small></button>
    </div>
  );
}

/** Show roster membership and work in the current scope, separate from live presence. */
export function WorkOverview({ current, partial, roster, tasks, showList, inspectAgent, inspectTask }: OverviewProps): JSX.Element {
  const { t } = useCockpitI18n();
  const { working, blocked, firstWork, firstBlock } = useMemo(() => summarize(tasks), [tasks]);
  const agent = roster[0]?.agent;
  return (
    <section className="work-overview" tabIndex={-1} aria-label={t("overview.label")}>
      {!current ? <p>{t("overview.unavailable")}</p> : <>
        <div className="work-overview__metrics" data-blocked={blocked > 0}>
          <Metric show={() => showList("roster")} label={t("overview.team")} count={roster.length}
            name={agent}
            open={() => agent !== undefined && inspectAgent(agent)} />
          <Metric show={() => showList("in_progress")} label={t("overview.working")} count={working} name={firstWork?.taskId}
            open={() => firstWork && inspectTask(firstWork.taskId)} />
          <Metric show={() => showList("blocked")} label={t("overview.blocked")} count={blocked} name={firstBlock?.taskId}
            open={() => firstBlock && inspectTask(firstBlock.taskId)} />
        </div>
        {partial && <small>{t("overview.partial")}</small>}
      </>}
    </section>
  );
}
