// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — owner-local allowance charts and verified seat sign-ins

import { memo, useEffect, useId, useState, type JSX } from "react";
import { useCockpitI18n } from "../context/CockpitI18n";
import {
  allowanceAge,
  allowanceRows,
  currentAccountUsable,
  currentAllowanceState,
  fetchAllowances,
  formatAllowancePercent,
  type AllowanceBucket,
  type AllowanceLoad,
  type AllowanceObservation,
  type AllowanceWindow,
} from "../lib/allowances";
import type { MessageKey } from "../lib/i18n";
import "./Allowances.css";

const STATUS: Record<AllowanceLoad["status"], MessageKey> = {
  loading: "allowances.loading",
  live: "allowances.live",
  unsupported: "allowances.unsupported",
  locked: "allowances.locked",
  incompatible: "allowances.incompatible",
  unavailable: "allowances.unavailable",
};
const LOADING: AllowanceLoad = { status: "loading", observation: null };

function utc(value: number, locale: string): string {
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "medium", timeStyle: "short", timeZone: "UTC",
  }).format(value);
}

const HistoryChart = memo(function HistoryChart({ accountId, bucket, observation }: {
  readonly accountId: string; readonly bucket: AllowanceBucket;
  readonly observation: AllowanceObservation;
}): JSX.Element {
  const { t, locale } = useCockpitI18n();
  const title = useId();
  const [expanded, setExpanded] = useState(false);
  if (bucket.history.length === 0) return <section className="allowances__chart">
    <h4>{bucket.name}</h4>
    <p>{t("allowances.emptyWindow", { days: observation.historyDays })}{" "}
      {observation.historyDays === 7 && t("allowances.olderReadings")}</p>
  </section>;
  const start = observation.asOf - observation.historyDays * 86400000;
  const x = (at: number): number => 34 + (at - start) / (observation.asOf - start) * 586;
  const y = (remaining: number): number => 136 - remaining / 100 * 116;
  const path = bucket.history.map((point, index) =>
    `${index === 0 ? "M" : "L"}${x(point.observedAt).toFixed(2)},${y(point.remainingPercent).toFixed(2)}`).join(" ");
  const resets = bucket.history.filter((point) => point.resetReason !== null);
  return <section className="allowances__chart">
    <h4>{bucket.name}</h4>
    <svg viewBox="0 0 640 160" role="img" aria-labelledby={title}>
      <title id={title}>{t("allowances.history", { account: accountId, bucket: bucket.name })}</title>
      {[0, 50, 100].map((value) => <g key={value} className="allowances__grid">
        <line x1={34} x2={620} y1={y(value)} y2={y(value)} />
        <text x={28} y={y(value) + 4} textAnchor="end">{value}</text>
      </g>)}
      {path !== "" && <path className="allowances__line" d={path} />}
      {bucket.history.length === 1 && bucket.history.map((point) =>
        <circle key={point.observedAt} cx={x(point.observedAt)} cy={y(point.remainingPercent)}
          r={3} fill="currentColor" />)}
      {resets.map((point, index) => <line key={index} className="allowances__reset"
        x1={x(point.observedAt)} x2={x(point.observedAt)} y1={16} y2={140}>
        <title>{t("allowances.resetMarker", { time: utc(point.observedAt, locale) })}</title>
      </line>)}
    </svg>
    <div className="allowances__range">
      <span>{utc(start, locale)}</span><span>{utc(observation.asOf, locale)}</span>
    </div>
    <details onToggle={(event) => setExpanded(event.currentTarget.open)}>
      <summary>{t("allowances.data")}</summary>
      {expanded && <div className="allowances__scroll" tabIndex={0} role="region"
        aria-label={t("allowances.history", { account: accountId, bucket: bucket.name })}><table>
        <thead><tr><th scope="col">{t("allowances.seen")}</th>
          <th scope="col">{t("allowances.remaining")}</th>
          <th scope="col">{t("allowances.reset")}</th></tr></thead>
        <tbody>{bucket.history.map((point, index) => <tr key={index}>
          <td>{utc(point.observedAt, locale)}</td>
          <td>{formatAllowancePercent(point.remainingPercent, locale)}</td>
          <td>{point.resetReason === null ? "—" : t("allowances.reset")}</td>
        </tr>)}</tbody>
      </table></div>}
    </details>
  </section>;
});

/** Read actual owner-local observations; failed requests and credential revisions discard all data. */
export function Allowances({ revision, endpoint = "/allowances.json" }: {
  readonly revision: number;
  readonly endpoint?: string;
}): JSX.Element {
  const { t, locale } = useCockpitI18n();
  const [days, setDays] = useState<AllowanceWindow>(7);
  const key = JSON.stringify([revision, days, endpoint]);
  const [state, setState] = useState<{
    readonly key: string; readonly load: AllowanceLoad; readonly startedAt: number;
  }>({ key: "", load: LOADING, startedAt: 0 });
  const [clock, setClock] = useState(performance.now());
  useEffect(() => {
    const timer = setInterval(() => setClock(performance.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    let active = true;
    let next: ReturnType<typeof setTimeout> | undefined;
    let controller: AbortController | undefined;
    setState({ key, load: LOADING, startedAt: performance.now() });
    const poll = async (): Promise<void> => {
      controller = new AbortController();
      const timeout = setTimeout(() => controller?.abort(), 3000);
      const startedAt = performance.now();
      const load = await fetchAllowances(new URL(endpoint, location.href), days, controller.signal);
      clearTimeout(timeout);
      if (!active) return;
      setClock(performance.now());
      setState({ key, load, startedAt });
      next = setTimeout(() => void poll(), 30000);
    };
    void poll();
    return () => {
      active = false; controller?.abort();
      if (next !== undefined) clearTimeout(next);
    };
  }, [key, revision, days, endpoint]);
  const load = state.key === key ? state.load : LOADING;
  const observation = load.observation;
  const elapsed = Math.max(0, (clock - state.startedAt) / 1000);
  const rows = observation === null ? [] : allowanceRows(observation.accounts);
  return <section className="allowances panel" aria-label={t("allowances.title")}>
    <header><h2>{t("allowances.title")}</h2>
      <div className="allowances__windows" role="group" aria-label={t("allowances.window")}>
        {([7, 30] as const).map((window) => <button type="button" key={window}
          aria-pressed={days === window} onClick={() => setDays(window)}>
          {t("allowances.days", { days: window })}
        </button>)}
      </div>
    </header>
    <p role="status">{t(STATUS[load.status])}</p>
    {observation !== null && <>
      <p className="allowances__notice">{t("allowances.advisory")} {t("allowances.times")}</p>
      {observation.accounts.length === 0 ? <>
        <p>{t("allowances.noAccounts")}</p>
        <p>{t("allowances.checkLedger")}</p>
      </> : <>
        {rows.length > 0 && <h3>{t("allowances.remaining")}</h3>}
        {rows.length > 0 && <ul className="allowances__bars">{rows.map(({ account, bucket }) => {
          const current = currentAllowanceState(observation, bucket, elapsed);
          const usable = currentAccountUsable(observation, account, elapsed);
          const remaining = usable && current === "fresh" ? bucket.remainingPercent : null;
          const label = `${account.vendor} · ${account.id} · ${bucket.name}`;
          return <li key={JSON.stringify([account.id, bucket.name])}>
            <div className="allowances__bar-label"><strong>{label}</strong>
              <span>{!usable ? t("allowances.inactive") : remaining !== null
                ? formatAllowancePercent(remaining, locale)
                : t(current === "stale" ? "allowances.stale" : "allowances.unknown")}</span></div>
            {remaining !== null && <meter min={0} max={100} value={remaining} aria-label={label} />}
            <div className="allowances__meta">
              <span>{t("allowances.resets")}: {bucket.resetsAt === null ? t("allowances.unknown") : utc(bucket.resetsAt, locale)}</span>
              <span>{t("allowances.lapses")}: {account.lapsesAt === null ? t("allowances.unknown") : utc(account.lapsesAt, locale)}</span>
              <span>{t("allowances.age", { seconds: Math.floor(allowanceAge(observation, bucket, elapsed)) })}</span>
            </div>
          </li>;
        })}</ul>}
        <div className="allowances__accounts">{observation.accounts.map((account) =>
          <article className="allowances__account" key={account.id}>
            <h3>{account.vendor} · {account.id}</h3>
            {!currentAccountUsable(observation, account, elapsed) && <p>{t("allowances.inactive")}</p>}
            {account.buckets.length === 0 ? <>
              <p>{t("allowances.noReadings")}</p>
              {currentAccountUsable(observation, account, elapsed) && <p>{t("allowances.addReading")}</p>}
            </> :
              account.buckets.map((bucket) => <HistoryChart key={bucket.name}
                accountId={account.id} bucket={bucket} observation={observation} />)}
          </article>)}</div>
      </>}
      <h3>{t("allowances.signIns")}</h3>
      {observation.signIns.length === 0 ? <>
        <p>{t("allowances.noSignIns")}</p>
        <p>{t("allowances.signInUnknown")}</p>
      </> :
        <div className="allowances__scroll" tabIndex={0} role="region"
          aria-label={t("allowances.signIns")}><table className="allowances__matrix">
          <caption>{t("allowances.signIns")}</caption>
          <thead><tr><th scope="col">{t("allowances.host")}</th>
            <th scope="col">{t("allowances.seat")}</th><th scope="col">{t("allowances.vendor")}</th>
            {observation.accounts.map((account) => <th scope="col" key={account.id}>{account.id}</th>)}
            <th scope="col">{t("allowances.seen")}</th></tr></thead>
          <tbody>{observation.signIns.map((row) => {
            const age = allowanceAge(observation, row, elapsed);
            const fresh = row.state === "fresh" && age <= observation.freshnessSeconds;
            return <tr key={JSON.stringify([row.host, row.seat, row.vendor])}>
              <th scope="row">{row.host}</th><td>{row.seat}</td><td>{row.vendor}</td>
              {observation.accounts.map((account) => <td key={account.id}>
                {fresh && row.accountId === account.id ? t("allowances.signedIn") :
                  row.lastAccountId === account.id ? t("allowances.stale") : "—"}
              </td>)}
              <td>{utc(row.seenAt, locale)} · {row.state === "unknown" ? t("allowances.unknown") :
                t("allowances.age", { seconds: Math.floor(age) })}</td>
            </tr>;
          })}</tbody>
        </table></div>}
    </>}
  </section>;
}
