// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — actual HTTP allowance charts, private access and history-window journeys
// @vitest-environment jsdom

import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterAll, afterEach, beforeAll, expect, it } from "vitest";
import { Allowances } from "../../src/components/Allowances";
import { CockpitI18nProvider } from "../../src/context/CockpitI18n";
import { formatMessage, SUPPORTED_LOCALES } from "../../src/lib/i18n";
import { resetCockpitAuth, unlockCockpit } from "../../src/lib/auth";
import { startAllowanceDashboard, DASHBOARD_START_HANG_GUARD_MS, type AllowanceDashboard } from "../allowanceDashboard";
import { onThisHost } from "../hostTime";

let dashboard: AllowanceDashboard;
beforeAll(async () => { dashboard = await startAllowanceDashboard(); }, DASHBOARD_START_HANG_GUARD_MS + onThisHost(30_000));
afterEach(() => {
  cleanup(); resetCockpitAuth(); dashboard.restoreLedger(); localStorage.clear();
  history.replaceState(null, "", "/cockpit/");
});
afterAll(async () => { await dashboard.stop(); });
const endpoint = (path = "/allowances.json"): string => new URL(path, dashboard.base).href;

it("draws real histories and reset markers, orders account lapses and changes the actual history window", async () => {
  unlockCockpit(dashboard.token);
  render(<Allowances revision={1} endpoint={endpoint()} />);
  expect(await screen.findByText("Private account observations")).toBeTruthy();
  const meters = screen.getAllByRole("meter");
  expect(meters.map((meter) => meter.getAttribute("aria-label"))).toEqual([
    "openai · account-b · five_hour", "openai · account-b · seven_day",
    "anthropic · account-a · seven_day",
  ]);
  expect(meters.map((meter) => meter.getAttribute("value"))).toEqual(["90", "0", "75"]);
  expect(screen.getAllByText("Unknown").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Stale").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Account unavailable").length).toBeGreaterThan(0);
  expect(document.querySelectorAll(".allowances__reset").length).toBeGreaterThan(0);
  expect(document.querySelectorAll("svg circle").length).toBeGreaterThan(0);
  const user = userEvent.setup();
  const image = screen.getByRole("img", { name: "account-a · seven_day remaining history" });
  const chart = image.closest("section");
  if (chart === null) throw new Error("Missing actual chart");
  await user.click(within(chart).getByText("Observation data"));
  const region = await within(chart).findByRole("region", { name: "account-a · seven_day remaining history" });
  expect(within(region).getAllByRole("row")).toHaveLength(3);
  await user.click(screen.getByRole("button", { name: "30 days" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "30 days" }).getAttribute("aria-pressed")).toBe("true"));
  await screen.findByText("Private account observations");
  const updatedChart = screen.getByRole("img", { name: "account-a · seven_day remaining history" }).closest("section");
  if (updatedChart === null) throw new Error("Missing updated chart");
  await user.click(within(updatedChart).getByText("Observation data"));
  await waitFor(() => {
    const current = screen.getByRole("region", { name: "account-a · seven_day remaining history" });
    expect(within(current).getAllByRole("row")).toHaveLength(4);
  });
  const signIns = screen.getByRole("region", { name: "Seat sign-ins" });
  expect(within(signIns).getByText("other-test-host")).toBeTruthy();
  expect(within(signIns).getByText("ambiguous-test-host")).toBeTruthy();
  expect(within(signIns).getAllByText("Signed in").length).toBeGreaterThan(0);
  expect(document.body.textContent).not.toMatch(/PRIVATE-|fingerprint|credential_ref/u);
});

it("clears every private chart on role loss and recovers only after a new authorised request", async () => {
  unlockCockpit(dashboard.token);
  const view = render(<Allowances revision={1} endpoint={endpoint()} />);
  await screen.findByText("Private account observations");
  unlockCockpit(dashboard.viewer);
  view.rerender(<Allowances revision={2} endpoint={endpoint()} />);
  expect(screen.queryByRole("meter")).toBeNull();
  expect(document.body.textContent).not.toContain("account-a");
  await screen.findByText("An operator credential is required.");
  unlockCockpit(dashboard.token);
  view.rerender(<Allowances revision={3} endpoint={endpoint()} />);
  await screen.findByText("Private account observations");
  expect(screen.getAllByRole("meter")).toHaveLength(3);
  resetCockpitAuth();
  view.rerender(<Allowances revision={4} endpoint={endpoint()} />);
  expect(screen.queryByRole("meter")).toBeNull();
  await screen.findByText("An operator credential is required.");
});

it("clears data when a different actual endpoint refuses or cannot load the ledger", async () => {
  unlockCockpit(dashboard.token);
  const view = render(<Allowances revision={1} endpoint={endpoint()} />);
  await screen.findByText("Private account observations");
  view.rerender(<Allowances revision={1} endpoint={endpoint("/absent-allowances.json")} />);
  expect(document.body.textContent).not.toContain("account-a");
  await screen.findByText("Allowances are not available on this dashboard.");
  view.rerender(<Allowances revision={1} endpoint={endpoint("/cockpit/")} />);
  await screen.findByText("The allowance response is incompatible.");
  dashboard.breakLedger();
  view.rerender(<Allowances revision={1} endpoint={endpoint()} />);
  await screen.findByText("Allowances unavailable. Retrying automatically.");
  expect(document.body.textContent).not.toContain("--allowances-store");
  expect(document.body.textContent).not.toContain("import-allowance");
  expect(screen.queryByRole("meter")).toBeNull();
});

it("renders the actual empty-ledger result without inventing zero balances or sign-ins", async () => {
  dashboard.emptyLedger(); unlockCockpit(dashboard.token);
  render(<Allowances revision={1} endpoint={endpoint()} />);
  await screen.findByText("No allowance accounts have been reported.");
  expect(screen.getByText("No verified sign-ins reported.")).toBeTruthy();
  expect(screen.queryByRole("meter")).toBeNull();
});

it("explains empty results in every language and clears the guidance when readings return", async () => {
  dashboard.emptyLedger();
  unlockCockpit(dashboard.token);
  for (const locale of SUPPORTED_LOCALES) {
    history.replaceState(null, "", `/cockpit/?lang=${locale}`);
    const view = render(<CockpitI18nProvider><Allowances revision={1} endpoint={endpoint()} /></CockpitI18nProvider>);
    await screen.findByText(formatMessage(locale, "allowances.checkLedger"));
    expect(screen.getByText(formatMessage(locale, "allowances.signInUnknown"))).toBeTruthy();
    expect(document.body.textContent).toContain("--allowances-store");
    expect(document.body.textContent).not.toContain("import-allowance");
    expect(screen.queryByRole("meter")).toBeNull();
    view.unmount();
  }
  history.replaceState(null, "", "/cockpit/?lang=en");
  const view = render(<Allowances revision={1} endpoint={endpoint()} />);
  await screen.findByText("No allowance accounts have been reported.");
  dashboard.restoreLedger();
  view.rerender(<Allowances revision={2} endpoint={endpoint()} />);
  await screen.findAllByRole("meter");
  expect(document.body.textContent).not.toContain("--allowances-store");
  const cards = screen.getAllByRole("article");
  const prompted = cards.filter((card) => card.textContent?.includes("import-allowance"));
  expect(prompted).toHaveLength(1);
  expect(prompted[0]?.textContent).toContain("account-unknown");
  expect(prompted[0]?.textContent).toContain("Remaining quota is unknown");
  expect(screen.queryByText(formatMessage("en", "allowances.signInUnknown"))).toBeNull();
});

it("translates the controls and actual observations in every supported language", async () => {
  unlockCockpit(dashboard.token);
  for (const locale of SUPPORTED_LOCALES) {
    history.replaceState(null, "", `/cockpit/?lang=${locale}`);
    const view = render(<CockpitI18nProvider><Allowances revision={1} endpoint={endpoint()} /></CockpitI18nProvider>);
    await screen.findByText(formatMessage(locale, "allowances.live"));
    expect(screen.getByRole("button", { name: formatMessage(locale, "allowances.days", { days: 7 }) })).toBeTruthy();
    expect(screen.getByRole("region", { name: formatMessage(locale, "allowances.signIns") })).toBeTruthy();
    expect(document.body.textContent).not.toContain("allowances.");
    view.unmount();
  }
});
