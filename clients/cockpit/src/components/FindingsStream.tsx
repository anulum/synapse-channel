// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — the findings stream: recorded discoveries, newest first

import type { JSX } from "react";
import { memo } from "react";

import type { FindingRow, FindingsState } from "../lib/findings";
import { Ident } from "./Ident";
import { useCockpitI18n } from "../context/CockpitI18n";
import { formatCockpitTime, type CockpitLocale } from "../lib/i18n";
import { ScopeTag } from "./ScopeTag";

/** Wall-clock HH:MM:SS for a finding's recorded time, or a dash without one. */
function timeOf(row: FindingRow, locale: CockpitLocale): string {
  if (row.ts === null) return "—";
  return formatCockpitTime(row.ts, locale);
}

/** The only freshness that says the producer re-checked the reference at its source. */
const VERIFIED_AT_SOURCE = "verified-at-source";

/** Lifecycles of a finding that no longer stands as current. */
const CLOSED_LIFECYCLES = new Set(["superseded", "retracted"]);

function freshnessTitle(
  freshness: string,
  t: ReturnType<typeof useCockpitI18n>["t"],
): string {
  return freshness === VERIFIED_AT_SOURCE
    ? t("findings.verifiedTitle")
    : t("findings.unverifiedTitle");
}

interface FindingsStreamProps {
  /** The findings feed: recorded findings, newest first, or why there are none. */
  readonly state: FindingsState;
}

function placeholderOf(
  state: FindingsState,
  t: ReturnType<typeof useCockpitI18n>["t"],
): string | null {
  if (state.status === "absent") {
    return t("findings.absent");
  }
  if (state.data === null) {
    return state.status === "error"
      ? t("findings.failed", { error: state.error ?? "unknown error" })
      : t("board.waitingHub");
  }
  return state.data.findings.length === 0 ? t("findings.empty") : null;
}

function FindingsStreamView({ state }: FindingsStreamProps): JSX.Element {
  const { locale, t } = useCockpitI18n();
  const rows = state.data?.findings ?? [];
  const total = state.data?.total ?? rows.length;
  const placeholder = placeholderOf(state, t);
  return (
    <section className="panel" aria-label={t("findings.aria")}>
      <div className="panel__head">
        <span>{t("findings.title")}</span>
        <ScopeTag />
        <span
          className="panel__count"
          title={total > rows.length ? t("findings.newestTitle") : undefined}
        >
          {total > rows.length ? t("board.countOf", { shown: rows.length, total }) : rows.length}
        </span>
      </div>
      <div className="panel__body" tabIndex={0}>
        {placeholder !== null ? (
          <p className="panel__placeholder">{placeholder}</p>
        ) : (
          <ul className="findings">
            {rows.map((row) => (
              <li key={row.seq} className="finding-row">
                <span className="finding-row__meta">
                  <span className="finding-row__time">{timeOf(row, locale)}</span>
                  {row.actor === "" ? (
                    <span className="finding-row__author">—</span>
                  ) : (
                    <Ident className="finding-row__author" value={row.actor} />
                  )}
                  {row.project !== "" && <Ident className="finding-row__task" value={row.project} />}
                  {row.subkind !== "" && <span className="finding-row__axis">{row.subkind}</span>}
                  {row.claimStatus !== "" && (
                    <span className="finding-row__axis" title={t("findings.claimStatusTitle")}>
                      {row.claimStatus}
                    </span>
                  )}
                  {row.freshness !== "" && (
                    <span
                      className={
                        row.freshness === VERIFIED_AT_SOURCE
                          ? "finding-row__axis finding-row__axis--verified"
                          : "finding-row__axis"
                      }
                      title={freshnessTitle(row.freshness, t)}
                    >
                      {row.freshness}
                    </span>
                  )}
                  {CLOSED_LIFECYCLES.has(row.lifecycle) && (
                    <span className="finding-row__axis finding-row__axis--closed">{row.lifecycle}</span>
                  )}
                </span>
                <span
                  className={
                    CLOSED_LIFECYCLES.has(row.lifecycle)
                      ? "finding-row__text finding-row__text--closed"
                      : "finding-row__text"
                  }
                  title={row.evidenceRef === "" ? undefined : t("findings.evidenceTitle", { ref: row.evidenceRef })}
                >
                  {row.statement}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

/** Memoised: re-renders only when its own data changes, not on the 1 s clock. */
export const FindingsStream = memo(FindingsStreamView);
