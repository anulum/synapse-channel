// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — the task board: the shared plan with hub-verdicted dependency edges

import type { JSX } from "react";
import { memo, useEffect, useRef, useState } from "react";

import { unknownDependency, type BoardBucket, type BoardTask, type BoardTruncation, type DependencyChip } from "../lib/board";
import { boardReportScope, renderBoardReport } from "../lib/boardReport";
import { taskMatchesSelection } from "../lib/selection";
import { Ident } from "./Ident";
import type { CockpitSelection } from "../lib/workspace";
import {
  BOARD_GROUPS,
  boardQueryConstrained,
  bucketCounts,
  filterBoard,
  OPEN_BOARD_QUERY,
  toggleBucket,
  type BoardQuery,
} from "../lib/boardFilter";
import { useCockpitI18n } from "../context/CockpitI18n";
import type { MessageKey } from "../lib/i18n";
import { ScopeTag } from "./ScopeTag";

const GROUP_LABEL_KEYS: Readonly<Record<(typeof BOARD_GROUPS)[number], MessageKey>> = {
  blocked: "board.group.blocked",
  in_progress: "overview.working",
  ready: "board.group.ready",
  open: "board.group.open",
  done: "board.group.done",
};

/** Glyph per bucket — redundant with colour and order, never colour alone. */
const BUCKET_GLYPH: Record<BoardBucket, string> = {
  blocked: "◼",
  ready: "▶",
  open: "○",
  done: "✓",
};

/** How many done tasks show before the tail collapses into a count. */
const DONE_SHOWN = 6;

function chipClass(chip: DependencyChip): string {
  if (unknownDependency(chip)) return "dep-chip";
  if (chip.missing) return "dep-chip dep-chip--missing";
  if (chip.satisfied) return "dep-chip dep-chip--satisfied";
  return "dep-chip dep-chip--waiting";
}

function chipTitle(
  chip: DependencyChip,
  t: ReturnType<typeof useCockpitI18n>["t"],
): string {
  if (chip.missing) return t("board.depMissingTitle", { id: chip.taskId });
  return `${chip.taskId}: ${chip.status}`;
}

interface TaskRowProps {
  readonly task: BoardTask;
  /** Opens the task detail drawer. */
  readonly onInspect?: ((taskId: string) => void) | undefined;
  readonly selected: boolean;
}

function TaskRow({ task, onInspect, selected }: TaskRowProps): JSX.Element {
  const Subject = onInspect === undefined ? "span" : "button";
  const { t } = useCockpitI18n();
  return (
    <li
      className={`board-row board-row--${task.bucket}${onInspect !== undefined ? " board-row--link" : ""}${selected ? " context-match" : ""}`}
      onClick={onInspect === undefined ? undefined : (event) => {
        // Row clicks outside the button must restore focus to the same task too.
        event.currentTarget.querySelector<HTMLButtonElement>("button.board-row__id")?.focus({ preventScroll: true });
        onInspect(task.taskId);
      }}
      aria-current={selected ? "true" : undefined}
    >
      <span className="board-row__glyph" aria-hidden="true">
        {BUCKET_GLYPH[task.bucket]}
      </span>
      <Subject className="board-row__id" type={onInspect === undefined ? undefined : "button"}
        aria-label={onInspect === undefined ? undefined : [task.taskId, task.title].filter(Boolean).join(" ")}
        aria-haspopup={onInspect === undefined ? undefined : "dialog"}>
        <Ident className="board-row__task" value={task.taskId} />
        {task.title !== "" && (
          <>
            {/* A real space, so the visible text is contained in the label, "id title". */}
            {" "}
            <span className="board-row__title" title={task.title}>
              {task.title}
            </span>
          </>
        )}
      </Subject>
      <span className="board-row__status">{task.status}</span>
      {(task.dependsOn.length > 0 || (task.bucket === "done" && task.unblocks.length > 0)) && (
        <span className="board-row__edges">
          {task.dependsOn.map((chip) => (
            <span key={chip.taskId} className={chipClass(chip)} title={chip.status === "not_loaded" ? chip.taskId + " · " + t("board.notLoaded") : chipTitle(chip, t)}>
              <span aria-hidden="true">{chip.missing ? "✕" : chip.satisfied ? "✓" : unknownDependency(chip) ? "?" : "…"}</span>
              <Ident value={chip.taskId} />
            </span>
          ))}
          {task.bucket === "done" &&
            task.unblocks.map((dependent) => (
              <span
                key={dependent}
                className="dep-chip dep-chip--unblocks"
                title={t("board.edgeSatisfied", { id: task.taskId, status: task.status, dependent })}
              >
                <span aria-hidden="true">↳</span>
                <Ident value={dependent} />
              </span>
            ))}
        </span>
      )}
    </li>
  );
}

interface TaskBoardProps {
  /** One-shot navigation from the summary, replacing any narrower local query. */
  readonly requestedGroup?: "in_progress" | "blocked" | null;
  /** Board rows, already bucket-ranked by the board lib. */
  readonly tasks: readonly BoardTask[];
  /** Whether a snapshot has arrived at all (drives the honest empty state). */
  readonly connected: boolean;
  /** The hub's own board-cap statement; drives the "N of M" count. */
  readonly truncation?: BoardTruncation | undefined;
  /** Source of the rows at the instant the user downloads them. */
  readonly reportSource?: string;
  /** Opens the task detail drawer. */
  readonly onInspect?: ((taskId: string) => void) | undefined;
  /** The active focus lens ("" = off), stated in the head. */
  readonly lens?: string;
  /** Shared cockpit entity selected in the URL. */
  readonly selection?: CockpitSelection | null;
}

function TaskBoardView({
  requestedGroup = null,
  tasks,
  connected,
  truncation,
  onInspect,
  lens = "",
  reportSource = "scope unavailable",
  selection = null,
}: TaskBoardProps): JSX.Element {
  const { t } = useCockpitI18n();
  // The board query is panel-local: a fifty-task board needs finding, not
  // sharing, so it does not ride the URL the way the log's query does.
  const [query, setQuery] = useState<BoardQuery>(OPEN_BOARD_QUERY);
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (requestedGroup === null) return;
    setQuery({ text: "", buckets: [requestedGroup] });
    if (body.current?.scrollTop) body.current.scrollTop = 0;
  }, [requestedGroup]);
  const constrained = boardQueryConstrained(query);
  const counts = bucketCounts(tasks);
  const shown = filterBoard(tasks, query);
  const done = shown.filter((task) => task.bucket === "done");
  const active = shown.filter((task) => task.bucket !== "done");
  // A constrained board is being searched: show every match, no done-cap.
  const doneShown = constrained ? done : done.slice(0, DONE_SHOWN);
  const doneOverflow = done.length - doneShown.length;
  // The headline describes the served snapshot. A focus or replay has its
  // own board, counted before the panel-local search, just like the chips.
  const blocked = lens === "" ? truncation?.blocked ?? counts.blocked : counts.blocked;
  const capped = truncation?.truncated === true;
  // Headroom against the hub's own applied cap — plain arithmetic on two
  // hub facts, no prediction. Loud from nine tenths full.
  const taskCap = truncation?.taskCap ?? null;
  const nearCap =
    taskCap !== null &&
    truncation?.totalTasks != null &&
    truncation.totalTasks >= Math.ceil(taskCap * 0.9);

  return (
    <section className="panel" aria-label={t("board.aria")}>
      <div className="panel__head">
        <span>{t("board.title")}</span>
        <ScopeTag snapshot replayed />
        <span
          className="panel__count"
          title={capped ? t("board.cappedTitle") : undefined}
        >
          {capped && lens === "" && truncation.totalTasks !== null ? t("board.countOf", { shown: tasks.length, total: truncation.totalTasks }) : tasks.length}
        </span>
        {lens !== "" && <span className="panel__sub panel__sub--warn">{t("board.lens", { lens })}</span>}
        {constrained && (
          <span className="panel__sub">{t("board.shownOf", { shown: shown.length, total: tasks.length })}</span>
        )}
        {blocked > 0 && <span className="panel__sub panel__sub--warn">{t("board.blockedCount", { count: blocked })}</span>}
        {nearCap && truncation?.totalTasks != null && (
          <span
            className="panel__sub panel__sub--warn"
            title={t("board.nearCapTitle")}
          >
            {t("board.nearCap", { total: truncation.totalTasks, cap: taskCap })}
          </span>
        )}
        {taskCap !== null && !nearCap && (
          <span className="panel__sub" title={t("board.capTitle")}>
            {t("board.cap", { cap: taskCap })}
          </span>
        )}
        {capped && <span className="panel__sub">{t("board.cappedReply")}</span>}
        {truncation !== undefined && truncation.closedOmitted > 0 && (
          <span
            className="panel__sub"
            title={t("board.closedOmittedTitle")}
          >
            {t("board.closedOmitted", { count: truncation.closedOmitted })}
          </span>
        )}
      </div>
      <div className="board-controls">
        <input
          className="log-controls__search"
          value={query.text}
          onChange={(change) => setQuery({ ...query, text: change.target.value })}
          placeholder={t("board.searchPlaceholder")}
          aria-label={t("board.searchAria")}
        />
        {BOARD_GROUPS.map((bucket) => (
          <button
            key={bucket}
            type="button"
            className={`board-chip board-chip--${bucket}${
              query.buckets?.includes(bucket) === true ? " board-chip--active" : ""
            }`}
            onClick={() => setQuery(toggleBucket(query, bucket))}
            aria-pressed={query.buckets?.includes(bucket) === true}
          >
            {`${t(GROUP_LABEL_KEYS[bucket])} ${counts[bucket]}`}
          </button>
        ))}
        {constrained && (
          <button
            type="button"
            className="panel__clear"
            onClick={() => setQuery(OPEN_BOARD_QUERY)}
            title={t("board.resetTitle")}
          >
            {t("board.reset")}
          </button>
        )}
        <button
          type="button"
          className="board-chip"
          disabled={!connected || shown.length === 0}
          onClick={() => {
            const scope = boardReportScope(reportSource, truncation, lens, constrained, doneOverflow);
            const report = renderBoardReport(shown, scope, new Date().toISOString());
            const blob = new Blob([report], { type: "text/markdown" });
            const url = URL.createObjectURL(blob);
            const anchor = document.createElement("a");
            anchor.href = url;
            anchor.download = "board-report.md";
            anchor.click();
            URL.revokeObjectURL(url);
          }}
          title={t("board.reportTitle")}
        >
          {t("board.report")}
        </button>
      </div>
      <div ref={body} className="panel__body" tabIndex={0}>
        {!connected ? (
          <p className="panel__placeholder">{t("board.waitingHub")}</p>
        ) : tasks.length === 0 ? (
          <p className="panel__placeholder">{lens === "" ? t("board.empty") : t("board.noFocusTasks")}</p>
        ) : shown.length === 0 ? (
          <p className="panel__placeholder">{t("board.noMatch")}</p>
        ) : (
          <ul className="board">
            {active.map((task) => (
              <TaskRow
                key={task.taskId}
                task={task}
                onInspect={onInspect}
                selected={taskMatchesSelection(task.taskId, selection)}
              />
            ))}
            {doneShown.map((task) => (
              <TaskRow
                key={task.taskId}
                task={task}
                onInspect={onInspect}
                selected={taskMatchesSelection(task.taskId, selection)}
              />
            ))}
            {doneOverflow > 0 && (
              <li className="board-row board-row--more">{t("board.moreDone", { count: doneOverflow })}</li>
            )}
          </ul>
        )}
      </div>
    </section>
  );
}

/** Memoised: re-renders only when its own data changes, not on the 1 s clock. */
export const TaskBoard = memo(TaskBoardView);
