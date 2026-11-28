// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — operator attention queue over explicit fleet evidence

import type { JSX } from "react";
import { useMemo, useState } from "react";

import { useCockpitI18n } from "../context/CockpitI18n";
import { mergeStoredAttention, type AttentionAction, type AttentionItem, type AttentionLevel } from "../lib/attention";
import type { AttentionFeedState } from "../lib/attentionFeed";
import { formatCockpitTime, type MessageKey } from "../lib/i18n";
import { ScopeTag } from "./ScopeTag";

type AttentionFilter = "all" | AttentionLevel;

interface AttentionQueueProps {
  readonly items: readonly AttentionItem[];
  readonly stored?: AttentionFeedState | undefined;
  readonly connected: boolean;
  readonly onInspectAgent?: ((identity: string) => void) | undefined;
  readonly onInspectTask?: ((taskId: string) => void) | undefined;
  readonly onInspectRoute?: ((source: string, target: string) => void) | undefined;
  /** Open one operation's chain in the operations tab. */
  readonly onInspectOperation?: ((operationId: string) => void) | undefined;
}

const PAGE_SIZE = 50;

const ACTION_KEYS: Readonly<Record<AttentionAction["kind"], MessageKey>> = {
  agent: "attention.action.agent",
  task: "attention.action.task",
  operation: "attention.action.operation",
  route: "attention.action.route",
};

const FILTER_KEYS: Readonly<Record<AttentionFilter, MessageKey>> = {
  all: "attention.filter.all",
  critical: "attention.filter.critical",
  warning: "attention.filter.warning",
  info: "attention.filter.info",
};

export function AttentionQueue({
  items,
  stored,
  connected,
  onInspectAgent,
  onInspectTask,
  onInspectRoute,
  onInspectOperation,
}: AttentionQueueProps): JSX.Element {
  const { locale, t } = useCockpitI18n();
  const [filter, setFilter] = useState<AttentionFilter>("all");
  const [visibleLimit, setVisibleLimit] = useState<number>(PAGE_SIZE);
  const storedData =
    stored?.status === "live" || stored?.status === "error" ? stored.data : null;
  const combined = useMemo(
    () => mergeStoredAttention(items, storedData),
    [items, storedData],
  );
  const counts = useMemo(
    () => ({
      critical: combined.filter((item) => item.level === "critical").length,
      warning: combined.filter((item) => item.level === "warning").length,
      info: combined.filter((item) => item.level === "info").length,
    }),
    [combined],
  );
  const filtered = filter === "all" ? combined : combined.filter((item) => item.level === filter);
  const shown = filtered.slice(0, visibleLimit);
  const serverRemaining = storedData?.remaining ?? 0;

  const runAction = (action: AttentionAction): void => {
    if (action.kind === "agent") onInspectAgent?.(action.id);
    else if (action.kind === "task") onInspectTask?.(action.id);
    else if (action.kind === "operation") onInspectOperation?.(action.id);
    else onInspectRoute?.(action.source, action.target);
  };

  return (
    <section className="panel attention" aria-label={t("attention.aria")}>
      <div className="panel__head attention__head">
        <span>{t("attention.title")}</span>
        <span className="panel__sub">{t("attention.sub")}</span>
        <ScopeTag />
      </div>
      <div className="attention__toolbar" role="group" aria-label={t("attention.filterAria")}>
        {(["all", "critical", "warning", "info"] as const).map((candidate) => {
          const count = candidate === "all" ? combined.length : counts[candidate];
          return (
            <button
              key={candidate}
              type="button"
              className={`attention__filter${filter === candidate ? " attention__filter--active" : ""}`}
              aria-pressed={filter === candidate}
              onClick={() => {
                setFilter(candidate);
                setVisibleLimit(PAGE_SIZE);
              }}
            >
              {t(FILTER_KEYS[candidate])} <span>{count}</span>
            </button>
          );
        })}
      </div>
      <div className="panel__body attention__body">
        {stored?.status === "absent" && (
          <p className="panel__placeholder">{t("attention.observerAbsent")}</p>
        )}
        {stored?.status === "error" && (
          <p className="panel__placeholder">{t("attention.observerError")}</p>
        )}
        {stored?.status === "live" && stored.data?.state === "missing_observer" && (
          <p className="panel__placeholder">{t("attention.observerLate")}</p>
        )}
        {!connected && shown.length === 0 ? (
          <p className="panel__placeholder">{t("attention.waiting")}</p>
        ) : shown.length === 0 ? (
          <p className="panel__placeholder">{t("attention.empty")}</p>
        ) : (
          <ol className="attention__list">
            {shown.map((item) => (
              <li key={item.id} className={`attention__row attention__row--${item.level}`}>
                <span className="attention__level">{t(FILTER_KEYS[item.level])}</span>
                <span className="attention__evidence">
                  <strong>{item.subject}</strong>
                  <span>
                    {item.kind.replaceAll("_", " ")} · {item.evidence}
                  </span>
                </span>
                {item.observedAt !== null && (
                  <time dateTime={new Date(item.observedAt * 1000).toISOString()}>
                    {formatCockpitTime(item.observedAt, locale)}
                  </time>
                )}
                {item.action !== null && (
                  <button
                    type="button"
                    className="attention__action"
                    onClick={() => {
                      if (item.action !== null) runAction(item.action);
                    }}
                  >
                    {t(ACTION_KEYS[item.action.kind])}
                  </button>
                )}
              </li>
            ))}
          </ol>
        )}
        {filtered.length > shown.length && (
          <div className="attention__overflow">
            <span>{t("attention.moreSignals", { count: filtered.length - shown.length })}</span>
            <button
              type="button"
              className="attention__more"
              onClick={() => setVisibleLimit((limit) => Math.min(limit + PAGE_SIZE, filtered.length))}
            >
              {t("attention.showMore")}
            </button>
          </div>
        )}
        {serverRemaining > 0 && (
          <p className="attention__overflow attention__overflow--server">
            {t("attention.serverRemaining", { count: serverRemaining })}
          </p>
        )}
      </div>
    </section>
  );
}
