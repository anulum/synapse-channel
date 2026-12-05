// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — production browser journeys for private allowance histories

import { expect, test, type Page } from "@playwright/test";
import axe from "axe-core";

function token(role: "operator" | "viewer"): string {
  const key = role === "operator" ? "SYNAPSE_COCKPIT_E2E_TOKEN" : "SYNAPSE_COCKPIT_E2E_VIEWER_TOKEN";
  const result = process.env[key];
  if (result === undefined || result === "") throw new Error(`${key} is required`);
  return result;
}
async function unlock(page: Page, role: "operator" | "viewer"): Promise<void> {
  await page.goto("/cockpit/");
  await page.getByLabel("Dashboard bearer token").fill(token(role));
  await page.getByRole("button", { name: "unlock cockpit" }).click();
  await expect(page.getByText(`${role} · ${role}`, { exact: true })).toBeVisible();
}

test("operator charts show actual reset histories, 7/30-day observations and a verified sign-in matrix", async ({ page }) => {
  await unlock(page, "operator");
  await page.getByRole("button", { name: "Usage allowances", exact: true }).click();
  const panel = page.getByRole("region", { name: "Usage allowances", exact: true });
  await expect(panel.getByText("Private account observations")).toBeVisible();
  await expect(panel.getByRole("meter")).toHaveCount(3);
  await expect(panel.getByRole("meter", { name: "openai · account-b · seven_day", exact: true })).toHaveAttribute("value", "0");
  const labels = await panel.getByRole("meter").evaluateAll((elements) => elements.map((element) => element.getAttribute("aria-label")));
  expect(labels).toEqual(["openai · account-b · five_hour", "openai · account-b · seven_day", "anthropic · account-a · seven_day"]);
  expect(await panel.locator(".allowances__reset").count()).toBeGreaterThan(0);
  const history = panel.locator(".allowances__chart").filter({ has: page.getByRole("img", { name: "account-a · seven_day remaining history" }) });
  await history.getByText("Observation data").click();
  await expect(history.getByRole("row")).toHaveCount(3);
  const changedWindow = page.waitForResponse((response) => response.url().includes("/allowances.json?days=30") && response.status() === 200);
  await panel.getByRole("button", { name: "30 days", exact: true }).click();
  await changedWindow;
  await expect(panel.getByText("Private account observations")).toBeVisible();
  await history.getByText("Observation data").click();
  await expect(history.getByRole("row")).toHaveCount(4);
  await expect(panel.getByRole("region", { name: "Seat sign-ins" }).getByText("ambiguous-test-host")).toBeVisible();
  await expect(panel.getByText("Stale", { exact: true }).first()).toBeVisible();
  await expect(panel).not.toContainText("PRIVATE-");
  await expect(panel).not.toContainText("fingerprint");
});

test("viewer access has neither the private panel nor direct HTTP permission and role loss clears charts", async ({ page }) => {
  await unlock(page, "viewer");
  await expect(page.getByRole("button", { name: "Usage allowances", exact: true })).toHaveCount(0);
  const denied = await page.request.get("/allowances.json?days=7", { headers: { Authorization: `Bearer ${token("viewer")}` } });
  expect(denied.status()).toBe(403);
  expect(await denied.text()).not.toContain("account-a");
  await page.getByRole("button", { name: "change access" }).click();
  await page.getByLabel("Dashboard bearer token").fill(token("operator"));
  await page.getByRole("button", { name: "unlock cockpit" }).click();
  await page.getByRole("button", { name: "Usage allowances", exact: true }).click();
  await expect(page.getByRole("meter")).toHaveCount(3);
  await page.getByRole("button", { name: "change access" }).click();
  await expect(page.getByRole("meter")).toHaveCount(0);
  await page.getByLabel("Dashboard bearer token").fill(token("viewer"));
  await page.getByRole("button", { name: "unlock cockpit" }).click();
  await expect(page.getByRole("button", { name: "Usage allowances", exact: true })).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Usage allowances", exact: true })).toHaveCount(0);
});

test("allowance panel is accessible and contained at desktop and phone widths", async ({ page }, testInfo) => {
  await page.addInitScript({ content: axe.source });
  await unlock(page, "operator");
  await page.getByRole("button", { name: "Usage allowances", exact: true }).click();
  const panel = page.getByRole("region", { name: "Usage allowances", exact: true });
  await expect(panel.getByText("Private account observations")).toBeVisible();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 1000 });
    if (width === 390) await page.locator(".mobile-nav").getByRole("button", { name: "roster", exact: true }).click();
    await expect(panel).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (width === 1440) {
      const box = await panel.boundingBox();
      expect(box?.width).toBeGreaterThan(1000);
      await expect(panel.getByRole("meter").first()).toBeInViewport();
    }
    const violations = await page.evaluate(async () => {
      const runner = window as unknown as { axe: { run(root: Element, options: object): Promise<{ violations: readonly { id: string; impact: string | null }[] }> } };
      const root = document.querySelector(".allowances");
      if (root === null) throw new Error("No allowance panel to audit");
      return (await runner.axe.run(root, { runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"] } })).violations;
    });
    expect(violations).toEqual([]);
    await panel.screenshot({ path: testInfo.outputPath(`allowances-${width}.png`) });
  }
});
