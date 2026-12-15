// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — retained event-window coverage strip

import type { JSX } from "react";

import { useCockpitI18n } from "../context/CockpitI18n";
import type { EventCoverage } from "../lib/eventCoverage";
import { formatCockpitTime, type CockpitLocale } from "../lib/i18n";

function sourceLabel(
  source: EventCoverage["source"],
  t: ReturnType<typeof useCockpitI18n>["t"],
): string {
  if (source === "hub") return t("coverage.sourceHub");
  if (source === "derived") return t("coverage.sourceDerived");
  return t("coverage.sourceConnecting");
}

function timeLabel(minTs: number, maxTs: number, locale: CockpitLocale): string {
  return `${formatCockpitTime(minTs, locale)}–${formatCockpitTime(maxTs, locale)}`;
}

export function DataCoverage({ coverage }: { readonly coverage: EventCoverage }): JSX.Element {
  const { locale, t } = useCockpitI18n();
  const hasRange =
    coverage.minSeq !== null &&
    coverage.maxSeq !== null &&
    coverage.minTs !== null &&
    coverage.maxTs !== null;
  return (
    <aside className="event-coverage" aria-label={t("coverage.aria")}>
      <strong className="event-coverage__source">{sourceLabel(coverage.source, t)}</strong>
      <span>
        {t("coverage.retainedCap", { retained: coverage.retained, capacity: coverage.capacity })}
      </span>
      {hasRange && (
        <>
          <span>
            seq {coverage.minSeq}–{coverage.maxSeq}
          </span>
          <span>{timeLabel(coverage.minTs, coverage.maxTs, locale)}</span>
        </>
      )}
      <span
        className={
          coverage.atCapacity
            ? "event-coverage__limit event-coverage__limit--full"
            : "event-coverage__limit"
        }
      >
        {coverage.atCapacity ? t("coverage.atCap") : t("coverage.bounded")}
      </span>
    </aside>
  );
}
