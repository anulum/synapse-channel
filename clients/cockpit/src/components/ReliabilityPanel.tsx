// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — the reliability EVIDENCE panel: the record, never a score

import type { JSX } from "react";
import { memo } from "react";

import { orderOwners, type ReliabilityFinding, type ReliabilityState } from "../lib/reliability";
import { useCockpitI18n } from "../context/CockpitI18n";
import { formatCockpitTime, type CockpitLocale } from "../lib/i18n";
import { ScopeTag } from "./ScopeTag";

/** Glyph per finding kind — redundant with colour, never colour alone. */
const KIND_GLYPH: Record<string, string> = {
  stale_claim: "!",
  conflict_pair: "▲",
  declared_failed_check: "✕",
  broken_handoff_candidate: "↯",
};

/** How many findings show before the tail collapses into a count. */
const FINDINGS_SHOWN = 40;

function timeOf(ts: number | null, locale: CockpitLocale): string {
  if (ts === null) return "—";
  return formatCockpitTime(ts, locale);
}

function findingClass(kind: string): string {
  if (kind === "conflict_pair" || kind === "declared_failed_check") {
    return "evidence-row evidence-row--critical";
  }
  return "evidence-row evidence-row--warn";
}

interface FindingRowProps {
  readonly finding: ReliabilityFinding;
}

function FindingRow({ finding }: FindingRowProps): JSX.Element {
  const { locale } = useCockpitI18n();
  return (
    <li className={findingClass(finding.kind)} title={JSON.stringify(finding.evidence)}>
      <span className="evidence-row__glyph" aria-hidden="true">
        {KIND_GLYPH[finding.kind] ?? "·"}
      </span>
      <span className="evidence-row__body">
        <span className="evidence-row__meta">
          <span className="evidence-row__seq">seq {finding.seq}</span>
          <span className="evidence-row__time">{timeOf(finding.ts, locale)}</span>
          <span className="evidence-row__kind">{finding.kind}</span>
        </span>
        <span className="evidence-row__detail">{finding.detail}</span>
        <span className="evidence-row__who">
          {finding.owner}
          {finding.taskId !== "" && ` · ${finding.taskId}`}
        </span>
      </span>
    </li>
  );
}

interface ReliabilityPanelProps {
  /** The reliability feed's current state, including how it was obtained. */
  readonly state: ReliabilityState;
}

function ReliabilityPanelView({ state }: ReliabilityPanelProps): JSX.Element {
  const { t } = useCockpitI18n();
  const report = state.data;
  const owners = report === null ? [] : orderOwners(report.owners);
  const findings = report?.findings ?? [];
  const shown = findings.slice(0, FINDINGS_SHOWN);
  const overflow = findings.length - shown.length;
  const subtitle =
    report === null || report.note === ""
      ? t("reliability.defaultNote")
      : report.note === "audit signals, not scores"
        ? t("reliability.auditSignalsNote")
        : report.note;

  return (
    <section className="panel" aria-label={t("reliability.aria")}>
      <div className="panel__head">
        <span>{t("reliability.title")}</span>
        <ScopeTag scoped={false} />
        {report !== null && <span className="panel__count">{findings.length}</span>}
        <span className="panel__sub">{subtitle}</span>
      </div>
      <div className="panel__body" tabIndex={0}>
        {state.status === "absent" ? (
          <p className="panel__placeholder">{t("reliability.absent")}</p>
        ) : state.status === "error" && report === null ? (
          <p className="panel__placeholder">{t("reliability.failed", { error: state.error ?? "unknown" })}</p>
        ) : report === null ? (
          <p className="panel__placeholder">{t("board.waitingHub")}</p>
        ) : (
          <>
            {owners.length > 0 && (
              <table className="evidence-owners">
                <thead>
                  <tr>
                    <th scope="col">{t("reliability.col.agent")}</th>
                    <th scope="col" title={t("reliability.col.staleTitle")}>
                      {t("reliability.col.stale")}
                    </th>
                    <th scope="col" title={t("reliability.col.conflTitle")}>
                      {t("reliability.col.confl")}
                    </th>
                    <th scope="col" title={t("reliability.col.failedTitle")}>
                      {t("reliability.col.failed")}
                    </th>
                    <th scope="col" title={t("reliability.col.handoffTitle")}>
                      {t("reliability.col.handoff")}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {owners.map((owner) => (
                    <tr key={owner.owner}>
                      <td className="evidence-owners__name" title={owner.owner}>
                        {owner.owner}
                      </td>
                      <td>{owner.staleClaims}</td>
                      <td>{owner.conflictPairs}</td>
                      <td>{owner.declaredFailedChecks}</td>
                      <td>{owner.brokenHandoffs}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {findings.length === 0 ? (
              <p className="panel__placeholder">{t("reliability.empty")}</p>
            ) : (
              <ul className="evidence">
                {shown.map((finding, index) => (
                  // A conflict_pair anchors BOTH sides to one seq, so the key
                  // needs the position to stay unique.
                  <FindingRow key={`${finding.seq}:${finding.kind}:${index}`} finding={finding} />
                ))}
                {overflow > 0 && (
                  <li className="evidence-row evidence-row--more">{t("reliability.more", { count: overflow })}</li>
                )}
              </ul>
            )}
          </>
        )}
      </div>
    </section>
  );
}

/** Memoised: re-renders only when its own data changes, not on the 1 s clock. */
export const ReliabilityPanel = memo(ReliabilityPanelView);
