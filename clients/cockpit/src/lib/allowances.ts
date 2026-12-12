// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — owner-local allowance observation contract

import { authenticatedFetch } from "./auth";

export type AllowanceState = "fresh" | "stale" | "unknown";
export type AllowanceWindow = 7 | 30;
export interface AllowancePoint {
  readonly observedAt: number;
  readonly remainingPercent: number;
  readonly resetsAt: number | null;
  readonly resetReason: string | null;
}
export interface AllowanceBucket {
  readonly name: string;
  readonly state: AllowanceState;
  readonly remainingPercent: number | null;
  readonly observedAt: number;
  readonly ageSeconds: number;
  readonly resetsAt: number | null;
  readonly history: readonly AllowancePoint[];
}
export interface AllowanceAccount {
  readonly id: string;
  readonly vendor: string;
  readonly status: "active" | "suspended" | "expired";
  readonly usable: boolean;
  readonly lapsesAt: number | null;
  readonly buckets: readonly AllowanceBucket[];
}
export interface AllowanceSignIn {
  readonly host: string;
  readonly seat: string;
  readonly vendor: string;
  readonly accountId: string | null;
  readonly lastAccountId: string | null;
  readonly state: AllowanceState;
  readonly seenAt: number;
  readonly ageSeconds: number;
}
export interface AllowanceObservation {
  readonly asOf: number;
  readonly historyDays: AllowanceWindow;
  readonly freshnessSeconds: number;
  readonly accounts: readonly AllowanceAccount[];
  readonly signIns: readonly AllowanceSignIn[];
}
export type AllowanceLoad =
  | { readonly status: "live"; readonly observation: AllowanceObservation }
  | { readonly status: "loading" | "unsupported" | "locked" | "incompatible" | "unavailable";
      readonly observation: null };

const TOP_KEYS = ["accounts", "as_of", "freshness_seconds", "history_days", "schema", "sign_ins"];
const ACCOUNT_KEYS = ["account_id", "buckets", "kind", "lapses_at", "status", "usable", "vendor"];
const BUCKET_KEYS = ["age_seconds", "bucket", "history", "observed_at", "remaining_percent", "resets_at", "state"];
const POINT_KEYS = ["observed_at", "remaining_percent", "reset_reason", "resets_at"];
const SIGN_IN_KEYS = ["account_id", "age_seconds", "host", "last_account_id", "seat", "seen_at", "state", "vendor"];
const RESET_REASONS = new Set(["used_percent_dropped", "window_renewed", "reset_moved_outside_anchor"]);

function record(value: unknown, keys: readonly string[]): Record<string, unknown> | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
  const row = value as Record<string, unknown>;
  const actual = Object.keys(row).sort();
  return actual.length === keys.length && keys.every((key, index) => key === actual[index])
    ? row : null;
}
function text(value: unknown): value is string {
  return typeof value === "string" && value.length > 0 && value.length <= 256 &&
    value.trim() === value && !/[\u0000-\u001f\u007f]/u.test(value);
}
function state(value: unknown): value is AllowanceState {
  return value === "fresh" || value === "stale" || value === "unknown";
}
function age(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}
function timestamp(value: unknown): number | null {
  if (typeof value !== "string" || value.trim() !== value) return null;
  const parts = /^(\d{4})-(\d{2})-(\d{2})T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/u.exec(value);
  if (parts === null) return null;
  const year = Number(parts[1]), month = Number(parts[2]), day = Number(parts[3]);
  if (year < 1 || month < 1 || month > 12 || day < 1 ||
      day > new Date(Date.UTC(year, month, 0)).getUTCDate()) return null;
  const result = Date.parse(value);
  return Number.isFinite(result) ? result : null;
}
function nullableTime(value: unknown): number | null | undefined {
  return value === null ? null : timestamp(value) ?? undefined;
}
function percent(value: unknown): number | null | undefined {
  if (value === null) return null;
  if (typeof value !== "string" || value.length > 48 ||
      !/^\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?$/u.test(value)) return undefined;
  const result = Number(value);
  const coefficient = value.replace(/[Ee].*$/u, "");
  if (!Number.isFinite(result) || result > 100 ||
      (result === 0 && /[1-9]/u.test(coefficient))) return undefined;
  return result;
}

function point(value: unknown, start: number, end: number): AllowancePoint | null {
  const row = record(value, POINT_KEYS);
  if (row === null) return null;
  const observedAt = timestamp(row["observed_at"]);
  const remainingPercent = percent(row["remaining_percent"]);
  const resetsAt = nullableTime(row["resets_at"]);
  const resetReason = row["reset_reason"];
  if (observedAt === null || observedAt < start || observedAt > end ||
      remainingPercent === undefined || remainingPercent === null || resetsAt === undefined ||
      (resetReason !== null && (typeof resetReason !== "string" || !RESET_REASONS.has(resetReason)))) return null;
  return { observedAt, remainingPercent, resetsAt, resetReason };
}

function bucket(value: unknown, start: number, end: number): AllowanceBucket | null {
  const row = record(value, BUCKET_KEYS);
  if (row === null || !text(row["bucket"]) || !state(row["state"]) ||
      !age(row["age_seconds"]) || !Array.isArray(row["history"])) return null;
  const observedAt = timestamp(row["observed_at"]);
  const remainingPercent = percent(row["remaining_percent"]);
  const resetsAt = nullableTime(row["resets_at"]);
  if (observedAt === null || observedAt > end || remainingPercent === undefined ||
      resetsAt === undefined || (row["state"] === "fresh") !== (remainingPercent !== null)) return null;
  const history: AllowancePoint[] = [];
  for (const raw of row["history"]) {
    const parsed = point(raw, start, end);
    const prior = history.at(-1);
    if (parsed === null || (prior !== undefined && parsed.observedAt < prior.observedAt)) return null;
    history.push(parsed);
  }
  return { name: row["bucket"], state: row["state"], remainingPercent, observedAt,
    ageSeconds: row["age_seconds"], resetsAt, history };
}

function account(value: unknown, start: number, end: number): AllowanceAccount | null {
  const row = record(value, ACCOUNT_KEYS);
  if (row === null || !text(row["account_id"]) || !text(row["vendor"]) ||
      row["kind"] !== "reported_allowance" || typeof row["usable"] !== "boolean" ||
      !Array.isArray(row["buckets"]) ||
      (row["status"] !== "active" && row["status"] !== "suspended" && row["status"] !== "expired")) return null;
  const lapsesAt = nullableTime(row["lapses_at"]);
  if (lapsesAt === undefined) return null;
  const buckets: AllowanceBucket[] = [];
  const names = new Set<string>();
  for (const raw of row["buckets"]) {
    const parsed = bucket(raw, start, end);
    if (parsed === null || names.has(parsed.name)) return null;
    names.add(parsed.name); buckets.push(parsed);
  }
  return { id: row["account_id"], vendor: row["vendor"], status: row["status"],
    usable: row["usable"], lapsesAt, buckets };
}

function signIn(
  value: unknown, accounts: ReadonlyMap<string, AllowanceAccount>, end: number,
): AllowanceSignIn | null {
  const row = record(value, SIGN_IN_KEYS);
  if (row === null || !text(row["host"]) || !text(row["seat"]) || !text(row["vendor"]) ||
      !state(row["state"]) || !age(row["age_seconds"])) return null;
  const accountId = row["account_id"];
  const lastAccountId = row["last_account_id"];
  const seenAt = timestamp(row["seen_at"]);
  if (seenAt === null || seenAt > end ||
      (accountId !== null && !text(accountId)) || (lastAccountId !== null && !text(lastAccountId))) return null;
  if (row["state"] === "fresh"
    ? accountId === null || lastAccountId !== accountId
    : accountId !== null || (row["state"] === "stale" ? lastAccountId === null : lastAccountId !== null)) return null;
  if (lastAccountId !== null && accounts.get(lastAccountId)?.vendor !== row["vendor"]) return null;
  return { host: row["host"], seat: row["seat"], vendor: row["vendor"], accountId,
    lastAccountId, state: row["state"], seenAt, ageSeconds: row["age_seconds"] };
}

/** Decode only the owner-local v1 shape; private extra fields and invalid links are refused. */
export function parseAllowances(value: unknown): AllowanceObservation | null {
  const row = record(value, TOP_KEYS);
  if (row === null || row["schema"] !== "synapse.allowances.dashboard.v1" ||
      (row["history_days"] !== 7 && row["history_days"] !== 30) ||
      row["freshness_seconds"] !== 600 || !Array.isArray(row["accounts"]) ||
      !Array.isArray(row["sign_ins"])) return null;
  const asOf = timestamp(row["as_of"]);
  if (asOf === null) return null;
  const start = asOf - row["history_days"] * 86400000;
  const accounts = new Map<string, AllowanceAccount>();
  for (const raw of row["accounts"]) {
    const parsed = account(raw, start, asOf);
    if (parsed === null || accounts.has(parsed.id)) return null;
    accounts.set(parsed.id, parsed);
  }
  const signIns: AllowanceSignIn[] = [];
  const places = new Set<string>();
  for (const raw of row["sign_ins"]) {
    const parsed = signIn(raw, accounts, asOf);
    if (parsed === null) return null;
    const place = JSON.stringify([parsed.host, parsed.seat, parsed.vendor]);
    if (places.has(place)) return null;
    places.add(place); signIns.push(parsed);
  }
  return { asOf, historyDays: row["history_days"], freshnessSeconds: row["freshness_seconds"],
    accounts: [...accounts.values()], signIns };
}

/** A server denial stays in force. A granted account can lapse before the next poll. */
export function currentAccountUsable(
  observation: AllowanceObservation, account: AllowanceAccount, elapsedSeconds: number,
): boolean {
  return age(elapsedSeconds) && account.usable && account.status === "active" &&
    (account.lapsesAt === null || observation.asOf + elapsedSeconds * 1000 < account.lapsesAt);
}

/** Use the older of the reported and timestamp-derived ages for display and expiry. */
export function allowanceAge(
  observation: AllowanceObservation, evidence: AllowanceBucket | AllowanceSignIn, elapsedSeconds: number,
): number {
  const timestamp = "seenAt" in evidence ? evidence.seenAt : evidence.observedAt;
  return Math.max(evidence.ageSeconds, (observation.asOf - timestamp) / 1000) + elapsedSeconds;
}

/** Re-evaluate a current bucket as the received observation ages on the browser's clock. */
export function currentAllowanceState(
  observation: AllowanceObservation, bucket: AllowanceBucket, elapsedSeconds: number,
): AllowanceState {
  if (!Number.isFinite(elapsedSeconds) || elapsedSeconds < 0) return "unknown";
  if (bucket.state !== "fresh") return bucket.state;
  if (bucket.resetsAt !== null && bucket.resetsAt <= observation.asOf + elapsedSeconds * 1000) return "unknown";
  return allowanceAge(observation, bucket, elapsedSeconds) > observation.freshnessSeconds ? "stale" : "fresh";
}

/** Flatten quota bars by the account's lapse deadline, preserving unknown deadlines at the end. */
export function allowanceRows(
  accounts: readonly AllowanceAccount[],
): readonly { readonly account: AllowanceAccount; readonly bucket: AllowanceBucket }[] {
  return accounts.flatMap((entry) => entry.buckets.map((quota) => ({ account: entry, bucket: quota })))
    .sort((a, b) => {
      const left = a.account.lapsesAt ?? Infinity;
      const right = b.account.lapsesAt ?? Infinity;
      if (left !== right) return left < right ? -1 : 1;
      return a.account.id.localeCompare(b.account.id) || a.bucket.name.localeCompare(b.bucket.name);
    });
}

/** Keep a positive but very small measured allowance distinct from an actual zero. */
export function formatAllowancePercent(value: number, locale: string): string {
  const format = new Intl.NumberFormat(locale, { maximumFractionDigits: 2 });
  return value > 0 && value < 0.01 ? `<${format.format(0.01)}%` : `${format.format(value)}%`;
}

/** Fetch the real private endpoint through the shared bearer adapter, retaining no failed payload. */
export async function fetchAllowances(
  endpoint: URL, days: AllowanceWindow, signal: AbortSignal,
): Promise<AllowanceLoad> {
  const url = new URL(endpoint);
  url.searchParams.set("days", String(days));
  try {
    const response = await authenticatedFetch(url, { signal, cache: "no-store" });
    if (response.status === 404) return { status: "unsupported", observation: null };
    if (response.status === 401 || response.status === 403) return { status: "locked", observation: null };
    if (!response.ok) return { status: "unavailable", observation: null };
    const raw = await response.text();
    if (raw.length > 1048576) return { status: "incompatible", observation: null };
    let decoded: unknown;
    try { decoded = JSON.parse(raw); } catch { return { status: "incompatible", observation: null }; }
    const observation = parseAllowances(decoded);
    return observation === null || observation.historyDays !== days
      ? { status: "incompatible", observation: null }
      : { status: "live", observation };
  } catch {
    return { status: "unavailable", observation: null };
  }
}
