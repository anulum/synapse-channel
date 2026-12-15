// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — the detail drawer: one name, everything the fleet knows

import type { JSX } from "react";
import { useEffect, useRef } from "react";

import type { AgentDetail, TaskDetail } from "../lib/detail";
import { COLOUR_OF } from "../lib/events";
import { useCockpitI18n } from "../context/CockpitI18n";
import { formatCockpitTime, type CockpitLocale, type MessageKey } from "../lib/i18n";
import { TaskDependencies } from "./TaskDependencies";
import { Ident } from "./Ident";
import type { CockpitEvent, SeatState } from "../types";

const SEAT_KEYS: Readonly<Record<SeatState, MessageKey>> = {
  listening: "roster.seat.listening",
  "active, not listening": "roster.seat.activeNotListening",
  silent: "roster.seat.silent",
  observed: "roster.seat.observed",
};

/** A seat fact's tone: listening reads well, an observed peer's seat is neither, the rest warn. */
function seatFactClass(seat: SeatState | undefined): string {
  if (seat === "listening") return "drawer__fact drawer__fact--ok";
  return seat === "observed" ? "drawer__fact" : "drawer__fact drawer__fact--warn";
}

function timeOf(ts: number, locale: CockpitLocale): string {
  return formatCockpitTime(ts, locale);
}

function EventList({
  events,
  more,
}: {
  readonly events: readonly CockpitEvent[];
  readonly more: number;
}): JSX.Element {
  const { locale, t } = useCockpitI18n();
  if (events.length === 0) {
    return <p className="panel__placeholder">{t("drawer.emptyEvents")}</p>;
  }
  return (
    <ul className="drawer__events">
      {events.map((event) => (
        <li key={event.seq} className="drawer__event">
          <span className="drawer__event-time">{timeOf(event.ts, locale)}</span>
          <span
            className="drawer__event-dot"
            style={{ background: COLOUR_OF[event.kind] }}
            aria-hidden="true"
          />
          <span className="drawer__event-label" title={`${event.kind} · ${event.label}`}>
            {event.label}
          </span>
        </li>
      ))}
      {more > 0 && <li className="drawer__event drawer__event--more">{t("drawer.moreEvents", { count: more })}</li>}
    </ul>
  );
}

interface DetailDrawerProps {
  /** Exactly one of the two details is shown. */
  readonly agent?: AgentDetail | undefined;
  readonly task?: TaskDetail | undefined;
  readonly onClose: () => void;
  /** Filters the signal log to this subject's text. */
  readonly onFilterLog: (text: string) => void;
  /** Hops into the causality inspector for a task. */
  readonly onTrace?: ((taskId: string) => void) | undefined;
}

/**
 * A right-hand drawer over the deck. Read-only like everything else: its
 * body is a different cut of data already on screen, and its two actions
 * only steer other panels (filter the log, trace the causality). Escape or
 * the backdrop closes it.
 */
export function DetailDrawer({ agent, task, onClose, onFilterLog, onTrace }: DetailDrawerProps): JSX.Element | null {
  const { locale, t } = useCockpitI18n();
  const drawerRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  const open = agent !== undefined || task !== undefined;
  useEffect(() => { closeRef.current = onClose; }, [onClose]);
  useEffect(() => {
    const drawer = drawerRef.current;
    if (!open || drawer === null) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    // A live summary button can stay mounted while its first task or agent changes.
    const originalId = opener?.getAttribute("data-inspect-id");
    const fallback = opener?.parentElement?.closest<HTMLElement>("[tabindex]");
    const veil = drawer.parentElement;
    const siblings = Array.from(veil?.parentElement?.children ?? [])
      .filter((node): node is HTMLElement => node instanceof HTMLElement && node !== veil);
    const previousInert = siblings.map((node) => node.hasAttribute("inert"));
    siblings.forEach((node) => { node.setAttribute("inert", ""); });
    drawer.querySelector<HTMLButtonElement>("button")?.focus();
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        closeRef.current();
      } else if (event.key === "Tab") {
        // The title is a keyboard copy target before the close button.
        const stops = drawer.querySelectorAll<HTMLElement>('button:not(:disabled), [tabindex="0"]');
        const first = stops[0];
        const last = stops[stops.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      siblings.forEach((node, index) => { node.toggleAttribute("inert", previousInert[index]); });
      if (opener?.isConnected && opener.getAttribute("data-inspect-id") === originalId) opener.focus();
      else if (fallback?.isConnected) fallback.focus();
    };
  }, [open]);

  const subject = agent?.name ?? task?.taskId;
  if (subject === undefined) return null;

  return (
    <div className="drawer-veil" onClick={onClose}>
      <div
        ref={drawerRef}
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-label={agent !== undefined ? t("drawer.agentAria", { name: subject }) : t("drawer.taskAria", { id: subject })}
        onClick={(click) => click.stopPropagation()}
      >
        <div className="drawer__head">
          <Ident className="drawer__title" value={subject} focusable />
          <button type="button" className="panel__clear" onClick={onClose} aria-label={t("drawer.closeAria")}>
            {t("drawer.close")}
          </button>
        </div>

        {agent !== undefined && (
          <div className="drawer__body">
            <div className="drawer__facts">
              <span className={seatFactClass(agent.entry?.seat)}>
                {agent.entry === null ? t("drawer.notInRoster") : t(SEAT_KEYS[agent.entry.seat])}
              </span>
              {agent.entry?.deaf != null && (
                <span className="drawer__fact drawer__fact--warn">
                  {agent.entry.deaf.lastReactionAt === null
                    ? t("drawer.deafNoReaction")
                    : t("drawer.deafLastReaction", { time: timeOf(agent.entry.deaf.lastReactionAt, locale) })}
                </span>
              )}
              {agent.entry !== null &&
                agent.entry.roles.map((role) => (
                  <span key={role} className="drawer__fact">{t("drawer.role", { role })}</span>
                ))}
              {agent.entry !== null && agent.entry.inConflict && (
                <span className="drawer__fact drawer__fact--crit">{t("drawer.inConflict")}</span>
              )}
            </div>

            <span className="drawer__section">{t("drawer.claimsHeld", { count: agent.claims.length })}</span>
            {agent.claims.length === 0 ? (
              <p className="panel__placeholder">{t("drawer.holdsNothing")}</p>
            ) : (
              <ul className="drawer__list">
                {agent.claims.map((view) => (
                  <li key={view.claim.task_id} className="drawer__item">
                    <span className="drawer__item-id">{view.claim.task_id}</span>
                    <span className="drawer__item-note">
                      {view.claim.stale ? t("claims.staleTag") : view.urgency}
                      {view.claim.paths.length > 0 ? ` · ${view.claim.paths.join(", ")}` : ""}
                    </span>
                  </li>
                ))}
              </ul>
            )}

            {agent.deadLetters.length > 0 && (
              <>
                <span className="drawer__section drawer__section--crit">
                  {t("drawer.unreadMailbox", { count: agent.deadLetters.reduce((sum, letter) => sum + letter.count, 0) })}
                </span>
                <ul className="drawer__list">
                  {agent.deadLetters.map((letter) => (
                    <li key={letter.target} className="drawer__item">
                      <span className="drawer__item-note">
                        {t("drawer.unreadFrom", {
                          count: letter.count,
                          sender: letter.lastSender === "" ? "—" : letter.lastSender,
                        })}
                      </span>
                    </li>
                  ))}
                </ul>
              </>
            )}

            <span className="drawer__section">{t("drawer.recentActivity")}</span>
            <EventList events={agent.recentEvents} more={agent.moreEvents} />
          </div>
        )}

        {task !== undefined && (
          <div className="drawer__body">
            <div className="drawer__facts">
              <span
                className={`drawer__fact${
                  task.task?.bucket === "blocked"
                    ? " drawer__fact--crit"
                    : task.task?.bucket === "done" || task.task?.bucket === "ready"
                      ? " drawer__fact--ok"
                      : ""
                }`}
              >
                {task.task === null
                  ? t("drawer.notOnBoard")
                  : task.task.bucket === task.task.status
                    ? task.task.bucket
                    : `${task.task.bucket} · ${task.task.status}`}
              </span>
              {task.claim !== null && (
                <span className="drawer__fact">{t("drawer.heldBy", { owner: task.claim.claim.owner })}</span>
              )}
            </div>
            {task.task !== null && task.task.title !== "" && (
              <p className="drawer__note">{task.task.title}</p>
            )}

            <TaskDependencies detail={task} />

            <span className="drawer__section">
              {task.asOfSeq === null
                ? t("board.history")
                : t("board.historyThrough", { seq: task.asOfSeq })}
            </span>
            <EventList events={task.recentEvents} more={task.moreEvents} />
          </div>
        )}

        <div className="drawer__actions">
          <button type="button" className="log-controls__toggle" onClick={() => onFilterLog(subject)}>
            {t("drawer.filterLog")}
          </button>
          {task !== undefined && onTrace !== undefined && (
            <button type="button" className="log-controls__toggle" onClick={() => onTrace(subject)}>
              {t("drawer.traceCausality")}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
