// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — allowance contracts exercised with a real private ledger and HTTP server
// @vitest-environment jsdom

import { afterAll, afterEach, beforeAll, expect, it } from "vitest";
import { resetCockpitAuth, unlockCockpit } from "../../src/lib/auth";
import {
  allowanceAge, allowanceRows, currentAccountUsable, currentAllowanceState, fetchAllowances, formatAllowancePercent,
  parseAllowances, type AllowanceObservation,
} from "../../src/lib/allowances";
import { startAllowanceDashboard, DASHBOARD_START_HANG_GUARD_MS, type AllowanceDashboard } from "../allowanceDashboard";

let dashboard: AllowanceDashboard;
let document: unknown;
let observation: AllowanceObservation;
beforeAll(async () => {
  dashboard = await startAllowanceDashboard();
  const response = await fetch(new URL("/allowances.json?days=30", dashboard.base), {
    headers: { Authorization: `Bearer ${dashboard.token}` },
  });
  expect(response.status).toBe(200);
  document = await response.json();
  const parsed = parseAllowances(document);
  expect(parsed).not.toBeNull();
  if (parsed === null) throw new Error("The real allowance export did not decode");
  observation = parsed;
}, DASHBOARD_START_HANG_GUARD_MS + 30000);
afterEach(() => { resetCockpitAuth(); dashboard.restoreLedger(); });
afterAll(async () => { await dashboard.stop(); });

function changed(path: readonly (string | number)[], value: unknown): unknown {
  const result: unknown = structuredClone(document);
  let row = result as Record<string | number, unknown>;
  for (const key of path.slice(0, -1)) row = row[key] as Record<string | number, unknown>;
  const key = path.at(-1);
  if (key === undefined) throw new Error("A contract mutation needs a field");
  row[key] = value;
  return result;
}

it("decodes actual fresh, unknown, stale, inactive and verified sign-in observations", () => {
  expect(observation.accounts).toHaveLength(6);
  expect(new Set(observation.accounts.map((account) => account.status)))
    .toEqual(new Set(["active", "suspended", "expired"]));
  expect(new Set(observation.signIns.map((row) => row.state)))
    .toEqual(new Set(["fresh", "stale", "unknown"]));
  expect(observation.accounts.flatMap((account) => account.buckets)
    .some((bucket) => bucket.remainingPercent === 0)).toBe(true);
  expect(JSON.stringify(document)).not.toMatch(/PRIVATE-|fingerprint|credential_ref/u);
});

it("refuses malformed and private fields at every level of the actual HTTP document", () => {
  const account = ["accounts", 0] as const;
  const bucket = [...account, "buckets", 0] as const;
  const point = [...bucket, "history", 0] as const;
  const signin = ["sign_ins", 0] as const;
  const cases: readonly [readonly (string | number)[], unknown][] = [
    [["schema"], "other"], [["history_days"], 14], [["freshness_seconds"], 0],
    [["accounts"], {}], [["sign_ins"], {}], [["private"], "secret"],
    [["as_of"], null], [["as_of"], "2026-02-30T12:00:00Z"],
    [["as_of"], "0000-01-01T00:00:00Z"], [["as_of"], "2026-13-01T00:00:00Z"],
    [["as_of"], "2026-00-01T00:00:00Z"], [["as_of"], "2026-01-00T00:00:00Z"],
    [["as_of"], "2026-01-01T25:00:00Z"], [["as_of"], " yesterday "], [["as_of"], "yesterday"],
    [account, null], [account, []], [[...account, "account_id"], ""],
    [[...account, "account_id"], " padded "], [[...account, "account_id"], "x".repeat(257)],
    [[...account, "vendor"], "bad\nprovider"], [[...account, "kind"], "private"],
    [[...account, "usable"], 1], [[...account, "status"], "unknown"],
    [[...account, "buckets"], {}], [[...account, "lapses_at"], false],
    [bucket, false], [[...bucket, "bucket"], 1], [[...bucket, "state"], "missing"],
    [[...bucket, "age_seconds"], -1], [[...bucket, "age_seconds"], Infinity],
    [[...bucket, "history"], {}], [[...bucket, "observed_at"], "9999-01-01T00:00:00Z"],
    [[...bucket, "observed_at"], false], [[...bucket, "resets_at"], false],
    [[...bucket, "remaining_percent"], "-1"], [[...bucket, "remaining_percent"], "101"],
    [[...bucket, "remaining_percent"], "1e999"], [[...bucket, "remaining_percent"], "1e-999"],
    [[...bucket, "remaining_percent"], "0x10"], [[...bucket, "remaining_percent"], 10],
    [[...bucket, "remaining_percent"], "1".repeat(49)],
    [point, []], [[...point, "observed_at"], false],
    [[...point, "observed_at"], "2000-01-01T00:00:00Z"],
    [[...point, "observed_at"], "9999-01-01T00:00:00Z"],
    [[...point, "remaining_percent"], null], [[...point, "remaining_percent"], ""],
    [[...point, "resets_at"], false], [[...point, "reset_reason"], 5],
    [[...point, "reset_reason"], "invented"], [signin, null],
    [[...signin, "host"], ""], [[...signin, "seat"], ""], [[...signin, "vendor"], ""],
    [[...signin, "state"], "missing"], [[...signin, "age_seconds"], NaN],
    [[...signin, "seen_at"], false], [[...signin, "seen_at"], "9999-01-01T00:00:00Z"],
    [[...signin, "account_id"], 2], [[...signin, "last_account_id"], 2],
  ];
  for (const [path, value] of cases) {
    expect(parseAllowances(changed(path, value)), JSON.stringify(path) + "=" + String(value)).toBeNull();
  }
  for (const invalid of [null, [], "{}", 42]) expect(parseAllowances(invalid)).toBeNull();
});

it("refuses duplicate accounts, buckets, sign-in places, backwards histories and broken sign-in links", () => {
  const raw = document as { accounts: Record<string, unknown>[]; sign_ins: Record<string, unknown>[] };
  const first = raw.accounts[0];
  if (first === undefined) throw new Error("Missing actual account");
  const buckets = first["buckets"] as Record<string, unknown>[];
  const firstBucket = buckets[0];
  if (firstBucket === undefined) throw new Error("Missing actual bucket");
  expect(parseAllowances(changed(["accounts"], [...raw.accounts, first]))).toBeNull();
  expect(parseAllowances(changed(["accounts", 0, "buckets"], [...buckets, firstBucket]))).toBeNull();
  expect(parseAllowances(changed(["sign_ins"], [...raw.sign_ins, raw.sign_ins[0]]))).toBeNull();
  const multiple = buckets.findIndex((entry) => (entry["history"] as unknown[]).length > 1);
  expect(multiple).toBeGreaterThanOrEqual(0);
  const history = buckets[multiple]?.["history"] as unknown[];
  expect(parseAllowances(changed(["accounts", 0, "buckets", multiple, "history"], [...history].reverse()))).toBeNull();
  for (const [index, signin] of raw.sign_ins.entries()) {
    const prefix = ["sign_ins", index] as const;
    if (signin["state"] === "fresh") {
      expect(parseAllowances(changed([...prefix, "account_id"], null))).toBeNull();
      expect(parseAllowances(changed([...prefix, "last_account_id"], null))).toBeNull();
      expect(parseAllowances(changed([...prefix, "vendor"], "other-provider"))).toBeNull();
    } else {
      expect(parseAllowances(changed([...prefix, "account_id"], "account-a"))).toBeNull();
      expect(parseAllowances(changed([...prefix, "last_account_id"], signin["state"] === "stale" ? null : "account-a"))).toBeNull();
    }
  }
  const freshAccount = raw.accounts.findIndex((entry) =>
    (entry["buckets"] as Record<string, unknown>[]).some((entry) => entry["state"] === "fresh"));
  const freshBuckets = raw.accounts[freshAccount]?.["buckets"] as Record<string, unknown>[];
  const freshBucket = freshBuckets.findIndex((entry) => entry["state"] === "fresh");
  expect(parseAllowances(changed(["accounts", freshAccount, "buckets", freshBucket, "remaining_percent"], null))).toBeNull();
  const freshPath = ["accounts", freshAccount, "buckets", freshBucket] as const;
  expect(parseAllowances(changed([...freshPath, "remaining_percent"], "1E-18"))).not.toBeNull();
  expect(parseAllowances(changed([...freshPath, "resets_at"], null))).not.toBeNull();
});

it("ages current values conservatively, orders deadlines and keeps a real zero distinct", () => {
  const rows = allowanceRows(observation.accounts);
  expect(allowanceRows([...observation.accounts].reverse())).toEqual(rows);
  expect(rows[0]?.account.id).toBe("account-inactive");
  expect(rows.findIndex((row) => row.account.id === "account-b"))
    .toBeLessThan(rows.findIndex((row) => row.account.id === "account-a"));
  expect(rows.at(-1)?.account.id).toBe("account-stale");
  for (const { bucket } of rows) {
    expect(currentAllowanceState(observation, bucket, NaN)).toBe("unknown");
    expect(currentAllowanceState(observation, bucket, -1)).toBe("unknown");
    if (bucket.state !== "fresh") {
      expect(currentAllowanceState(observation, bucket, 0)).toBe(bucket.state);
    } else {
      expect(currentAllowanceState(observation, bucket, 0)).toBe("fresh");
      const untilReset = bucket.resetsAt === null ? Infinity : (bucket.resetsAt - observation.asOf) / 1000;
      expect(currentAllowanceState(observation, bucket, 601)).toBe(untilReset <= 601 ? "unknown" : "stale");
      if (Number.isFinite(untilReset)) {
        expect(currentAllowanceState(observation, bucket, untilReset)).toBe("unknown");
      }
    }
  }
  for (const locale of ["en", "de", "fr", "es", "sk"]) {
    expect(formatAllowancePercent(0, locale)).toBe("0%");
    expect(formatAllowancePercent(1e-18, locale)).toMatch(/^<0[.,]01%$/u);
    expect(formatAllowancePercent(75, locale)).toBe("75%");
  }
});

it("loads both actual windows and discards denied, absent, unavailable and incompatible HTTP responses", async () => {
  const endpoint = (path: string): URL => new URL(path, dashboard.base);
  const signal = (): AbortSignal => new AbortController().signal;
  unlockCockpit(dashboard.token);
  for (const days of [7, 30] as const) {
    const loaded = await fetchAllowances(endpoint("/allowances.json"), days, signal());
    expect(loaded.status).toBe("live");
    expect(loaded.observation?.historyDays).toBe(days);
  }
  for (const [path, status] of [
    ["/absent-allowances.json", "unsupported"], ["/allowances.json?peer=foreign", "unavailable"],
    ["/cockpit/", "incompatible"], ["/dashboard-access.json", "incompatible"],
    ["/cockpit/oversized.js", "incompatible"],
  ] as const) {
    expect(await fetchAllowances(endpoint(path), 7, signal())).toEqual({ status, observation: null });
  }
  dashboard.breakLedger();
  expect(await fetchAllowances(endpoint("/allowances.json"), 7, signal()))
    .toEqual({ status: "unavailable", observation: null });
  dashboard.restoreLedger();
  dashboard.emptyLedger();
  const empty = await fetchAllowances(endpoint("/allowances.json"), 7, signal());
  expect(empty.status).toBe("live");
  expect(empty.observation?.accounts).toEqual([]);
  dashboard.restoreLedger();
  unlockCockpit(dashboard.viewer);
  expect(await fetchAllowances(endpoint("/allowances.json"), 7, signal()))
    .toEqual({ status: "locked", observation: null });
  resetCockpitAuth();
  expect(await fetchAllowances(endpoint("/allowances.json"), 7, signal()))
    .toEqual({ status: "locked", observation: null });
  unlockCockpit(dashboard.token);
  const controller = new AbortController(); controller.abort();
  expect(await fetchAllowances(endpoint("/allowances.json"), 7, controller.signal))
    .toEqual({ status: "unavailable", observation: null });
});

it("withdraws usable plans exactly at lapse without reviving a denied account", () => {
  const plan = observation.accounts.find((account) => account.id === "account-b");
  if (!plan || plan.lapsesAt === null) throw new Error("Missing dated plan");
  const seconds = (plan.lapsesAt - observation.asOf) / 1000;
  expect(currentAccountUsable(observation, plan, seconds - 0.001)).toBe(true);
  expect(currentAccountUsable(observation, plan, seconds)).toBe(false);
  expect(currentAccountUsable(observation, plan, seconds + 1)).toBe(false);
  expect(currentAccountUsable(observation, { ...plan, lapsesAt: null }, seconds + 1)).toBe(true);
  expect(currentAccountUsable(observation, { ...plan, usable: false }, 0)).toBe(false);
  for (const status of ["expired", "suspended"] as const) {
    expect(currentAccountUsable(observation, { ...plan, status }, 0)).toBe(false);
  }
  for (const elapsed of [-1, Infinity, NaN]) {
    expect(currentAccountUsable(observation, plan, elapsed)).toBe(false);
  }
});

it("uses the older evidence age for both a quota and a seat observation", () => {
  const signIn = observation.signIns.find((row) => row.state === "fresh");
  const bucket = allowanceRows(observation.accounts).find((row) => row.bucket.state === "fresh")?.bucket;
  if (!signIn || !bucket) throw new Error("Expected fresh dashboard evidence");
  const earlier = observation.asOf - 599_500;
  const binding = { ...signIn, seenAt: earlier, ageSeconds: 0 };
  const reading = { ...bucket, observedAt: earlier, ageSeconds: 0, resetsAt: null };
  expect(allowanceAge(observation, binding, 0.5)).toBe(600);
  expect(allowanceAge(observation, { ...binding, ageSeconds: 601 }, 1)).toBe(602);
  expect(allowanceAge(observation, reading, 1)).toBe(600.5);
  expect(currentAllowanceState(observation, reading, 0.5)).toBe("fresh");
  expect(currentAllowanceState(observation, reading, 1)).toBe("stale");
});
