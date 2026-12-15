// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — historical fleet reconstruction and evidence-bound comparison

import type { JSX } from "react";
import { useMemo } from "react";
import { diffReplayStates } from "../lib/replayDiff";
import type { FleetStateAt } from "../lib/stateAt";
import type { ReplayState } from "../lib/workspace";
import { useCockpitI18n } from "../context/CockpitI18n";
import { formatCockpitShortDateTime, type CockpitLocale } from "../lib/i18n";
import type { CockpitEvent } from "../types";
import { ScopeTag } from "./ScopeTag";
import { TimeTravelBar } from "./TimeTravelBar";

export interface ReplaySlot {
  readonly seq: number;
  readonly state: FleetStateAt | null;
  readonly note: string | null;
}

interface ReplayWorkbenchProps {
  readonly replay: ReplayState;
  readonly slotA: ReplaySlot | null;
  readonly slotB: ReplaySlot | null;
  readonly events: readonly CockpitEvent[];
  readonly onReplayChange: (replay: ReplayState) => void;
  readonly onReplayReplace: (replay: ReplayState) => void;
  readonly onSelectEvent: (seq: number) => void;
  readonly onSelectTask: (taskId: string) => void;
}

function stampOf(
  state: FleetStateAt,
  locale: CockpitLocale,
  t: ReturnType<typeof useCockpitI18n>["t"],
): string {
  if (state.asOfTs === 0) return t("replay.timestampUnavailable");
  return formatCockpitShortDateTime(state.asOfTs, locale, true);
}

function slotLabel(
  name: "A" | "B",
  slot: ReplaySlot | null,
  locale: CockpitLocale,
  t: ReturnType<typeof useCockpitI18n>["t"],
): string {
  if (slot === null) return t("replay.slotUnselected", { name });
  if (slot.note !== null) return t("replay.slotUnavailable", { name, note: slot.note });
  if (slot.state === null) return t("replay.slotReconstructing", { name, seq: slot.seq });
  return t("replay.slotReady", { name, seq: slot.state.asOfSeq, stamp: stampOf(slot.state, locale, t) });
}

function maximumSequence(
  replay: ReplayState,
  slotA: ReplaySlot | null,
  slotB: ReplaySlot | null,
  events: readonly CockpitEvent[],
): number {
  let maximum = 1;
  for (const event of events) maximum = Math.max(maximum, event.seq);
  if (replay.mode === "history") maximum = Math.max(maximum, replay.at);
  if (replay.mode === "compare") maximum = Math.max(maximum, replay.a, replay.b);
  maximum = Math.max(maximum, slotA?.state?.logEndSeq ?? 0, slotB?.state?.logEndSeq ?? 0);
  return maximum;
}

function boundedSequence(value: string): number {
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) && parsed >= 0 ? parsed : 0;
}

/** Render the replay controls and A-to-B evidence delta without blending live state. */
export function ReplayWorkbench({
  replay,
  slotA,
  slotB,
  events,
  onReplayChange,
  onReplayReplace,
  onSelectEvent,
  onSelectTask,
}: ReplayWorkbenchProps): JSX.Element {
  const { locale, t } = useCockpitI18n();
  const maximum = maximumSequence(replay, slotA, slotB, events);
  const diff = useMemo(
    () =>
      replay.mode === "compare" && slotA?.state !== null && slotA?.state !== undefined &&
      slotB?.state !== null && slotB?.state !== undefined
        ? diffReplayStates(slotA.state, slotB.state, events)
        : null,
    [events, replay.mode, slotA, slotB],
  );

  const changeMode = (mode: ReplayState["mode"]): void => {
    if (mode === "live") {
      onReplayChange({ mode });
      return;
    }
    if (mode === "history") {
      const at = replay.mode === "compare" ? replay.b : replay.mode === "history" ? replay.at : maximum;
      onReplayChange({ mode, at });
      return;
    }
    const b = replay.mode === "history" ? replay.at : replay.mode === "compare" ? replay.b : maximum;
    const a = replay.mode === "compare" ? replay.a : Math.max(0, b - 100);
    onReplayChange({ mode, a, b });
  };

  const modeLabel = replay.mode === "live"
    ? t("replay.liveLabel")
    : replay.mode === "history"
      ? t("replay.historyLabel", { slotB: slotLabel("B", slotB, locale, t) })
      : t("replay.compareLabel", { slotA: slotLabel("A", slotA, locale, t), slotB: slotLabel("B", slotB, locale, t) });

  return (
    <section className={`replay replay--${replay.mode}`} aria-label={t("replay.aria")}>
      <TimeTravelBar mode={replay.mode} label={modeLabel} onModeChange={changeMode} />
      {replay.mode !== "live" && (
        <div className="replay__body">
          <ScopeTag scoped={false} />
          <div className="replay__positions">
            {replay.mode === "compare" && (
              <label className="replay__position">
                <span>{t("replay.seqA")}</span>
                <input
                  type="number"
                  min={0}
                  max={maximum}
                  value={replay.a}
                  onChange={(event) =>
                    onReplayReplace({ mode: "compare", a: boundedSequence(event.target.value), b: replay.b })
                  }
                />
                <input
                  type="range"
                  min={0}
                  max={maximum}
                  value={replay.a}
                  aria-label={t("replay.seqAAria")}
                  onChange={(event) =>
                    onReplayReplace({ mode: "compare", a: boundedSequence(event.target.value), b: replay.b })
                  }
                />
              </label>
            )}
            <label className="replay__position">
              <span>{replay.mode === "compare" ? t("replay.seqB") : t("replay.seqHistory")}</span>
              <input
                type="number"
                min={0}
                max={maximum}
                value={replay.mode === "compare" ? replay.b : replay.at}
                onChange={(event) => {
                  const seq = boundedSequence(event.target.value);
                  onReplayReplace(replay.mode === "compare" ? { mode: "compare", a: replay.a, b: seq } : { mode: "history", at: seq });
                }}
              />
              <input
                type="range"
                min={0}
                max={maximum}
                value={replay.mode === "compare" ? replay.b : replay.at}
                aria-label={replay.mode === "compare" ? t("replay.seqBAria") : t("replay.seqHistory")}
                onChange={(event) => {
                  const seq = boundedSequence(event.target.value);
                  onReplayReplace(replay.mode === "compare" ? { mode: "compare", a: replay.a, b: seq } : { mode: "history", at: seq });
                }}
              />
            </label>
            <button
              type="button"
              className="replay__latest"
              onClick={() =>
                onReplayReplace(
                  replay.mode === "compare"
                    ? { mode: "compare", a: replay.a, b: maximum }
                    : { mode: "history", at: maximum },
                )
              }
            >
              {t("replay.latest")}
            </button>
          </div>
          {slotB?.note !== null && slotB?.note !== undefined && (
            <p className="replay__notice" role="alert">{slotB.note}</p>
          )}
          {replay.mode === "compare" && slotA?.note !== null && slotA?.note !== undefined && (
            <p className="replay__notice" role="alert">{slotA.note}</p>
          )}
          {replay.mode === "compare" && diff !== null && (
            <div className="replay__diff" aria-label={t("replay.diffAria", { from: diff.fromSeq, to: diff.toSeq })}>
              <div className="replay__summary">
                <span>{t("replay.added", { count: diff.added })}</span>
                <span>{t("replay.removed", { count: diff.removed })}</span>
                <span>{t("replay.changed", { count: diff.changed })}</span>
                <span>{t("replay.evidenced", { evidenced: diff.evidenced, total: diff.deltas.length })}</span>
              </div>
              {diff.deltas.length === 0 ? (
                <p className="replay__empty">{t("replay.emptyDiff")}</p>
              ) : (
                <ul className="replay__deltas">
                  {diff.deltas.map((delta) => (
                    <li key={`${delta.entity}:${delta.subject}:${delta.change}`} className={`replay-delta replay-delta--${delta.change}`}>
                      <span className="replay-delta__change">{delta.change}</span>
                      <button type="button" className="replay-delta__subject" onClick={() => onSelectTask(delta.subject)}>
                        {delta.entity} · {delta.subject}
                      </button>
                      <span className="replay-delta__summary">{delta.summary}</span>
                      {delta.eventSeq === null ? (
                        <span className="replay-delta__missing">{t("replay.outsideWindow")}</span>
                      ) : (
                        <button type="button" className="replay-delta__event" onClick={() => onSelectEvent(delta.eventSeq as number)}>
                          {t("replay.exactEvent", { seq: delta.eventSeq })}
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
