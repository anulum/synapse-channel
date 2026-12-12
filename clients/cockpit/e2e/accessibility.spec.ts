// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — production cockpit accessibility browser acceptance

import { expect, test, type Page } from "@playwright/test";
import axe from "axe-core";

interface AxeViolation {
  readonly id: string;
  readonly impact: string | null;
  readonly nodes: readonly { readonly html: string }[];
}

interface AxeRunOptions {
  readonly runOnly?: {
    readonly type: "tag";
    readonly values: readonly string[];
  };
}

interface AxeWindow extends Window {
  readonly axe: {
    run(
      root: Document,
      options?: AxeRunOptions,
    ): Promise<{ readonly violations: readonly AxeViolation[] }>;
  };
}

const WCAG22_AA_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] as const;

async function runWcag22Audit(page: Page): Promise<readonly AxeViolation[]> {
  const result = await page.evaluate(
    async (tags) =>
      (window as unknown as AxeWindow).axe.run(document, {
        runOnly: { type: "tag", values: tags },
      }),
    [...WCAG22_AA_TAGS],
  );
  return result.violations;
}

function requiredBearer(): string {
  const value = process.env["SYNAPSE_COCKPIT_E2E_TOKEN"];
  if (value === undefined || value === "") {
    throw new Error("SYNAPSE_COCKPIT_E2E_TOKEN is required by the browser gate");
  }
  return value;
}

const bearer = requiredBearer();

async function unlock(page: Page): Promise<void> {
  await page.goto("/cockpit/");
  // Each test starts in a fresh tab. Wait for the form to mount before unlocking.
  await page.getByLabel("Dashboard bearer token").fill(bearer);
  await page.getByRole("button", { name: "unlock cockpit" }).click();
  await expect(page.getByRole("banner").getByText("live", { exact: true })).toBeVisible();
}

async function waitForThemeTransition(page: Page): Promise<void> {
  await expect
    .poll(() =>
      page.locator(".roster-row").first().evaluate((row) => {
        const probe = document.createElement("span");
        probe.style.color = "var(--panel-2)";
        document.body.append(probe);
        const expected = getComputedStyle(probe).color;
        probe.remove();
        return getComputedStyle(row).backgroundColor === expected;
      }),
    )
    .toBe(true);
}

const viewports = [
  { name: "desktop", width: 1440, height: 1000 },
  { name: "phone", width: 390, height: 844 },
] as const;

async function setTheme(page: Page, theme: "dark" | "light"): Promise<void> {
  const current = await page.locator("html").getAttribute("data-theme");
  if ((current === "light" ? "light" : "dark") !== theme) {
    await page.getByRole("button", { name: /Switch to (?:dark|light) theme/u }).click();
  }
  await waitForThemeTransition(page);
}

async function assertNoViolations(page: Page, state: string): Promise<void> {
  const violations = await runWcag22Audit(page);
  expect(violations, `${state}: ${JSON.stringify(violations)}`).toEqual([]);
}

async function auditThemesAndViewports(page: Page, state: string): Promise<void> {
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    for (const theme of ["dark", "light"] as const) {
      await setTheme(page, theme);
      await assertNoViolations(page, `${state} ${viewport.name}/${theme}`);
    }
  }
}

async function filterFleet(page: Page): Promise<void> {
  await page.getByRole("tab", { name: "fleet" }).click();
  await page.getByLabel("identity or project").fill("cockpit-e2e");
  await page.getByLabel("delivery health").selectOption("deferred");
}

test.beforeEach(async ({ page }) => {
  // Install before document creation to keep the production CSP in effect.
  await page.addInitScript({ content: axe.source });
  await unlock(page);
});

test("the live deck and focus lens meet WCAG 2.2 AA in both themes and viewports", async ({ page }) => {
  // These seeded states cover every marking that the findings panel draws.
  const findings = page.getByRole("region", { name: "Findings stream", exact: true });
  await expect(findings.getByText("verified-at-source", { exact: true })).toBeVisible({ timeout: 20_000 });
  await expect(findings.getByText("retracted", { exact: true })).toBeVisible();
  await auditThemesAndViewports(page, "deck");

  // The active focus input uses the warning colour and still needs 4.5:1 contrast.
  await page.setViewportSize(viewports[0]);
  await page.getByLabel("Focus the claims and board on one identity").fill("cockpit-e2e-dashboard");
  await expect(page.locator(".hud__focus--on")).toBeVisible();
  await auditThemesAndViewports(page, "focus lens");
  await page.setViewportSize(viewports[0]);
  await page.getByRole("button", { name: "Clear the focus lens" }).click();
  await expect(page.locator(".hud__focus--on")).toHaveCount(0);
});

test("incident evidence and fleet filters meet WCAG 2.2 AA in both themes and viewports", async ({ page }) => {
  await page.setViewportSize(viewports[0]);
  await page.getByRole("tab", { name: "incident" }).click();
  await page.getByLabel("Incident title").fill("Accessibility incident review");
  await page.getByRole("button", { name: /continue to evidence/u }).click();
  await auditThemesAndViewports(page, "incident");

  await page.setViewportSize(viewports[0]);
  await filterFleet(page);
  await auditThemesAndViewports(page, "communications");
});

test("guide, command palette and Slovak cockpit meet WCAG 2.2 AA", async ({ page }) => {
  await page.setViewportSize(viewports[0]);
  await filterFleet(page);
  await setTheme(page, "light");

  await page.getByRole("button", { name: "Switch to dark theme" }).focus();
  await page.keyboard.press("?");
  await expect(page.getByRole("dialog", { name: "Cockpit guide" })).toBeVisible();
  await assertNoViolations(page, "guide desktop");
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: "Open command palette" }).click();
  await expect(page.getByRole("dialog", { name: "Command palette" })).toBeVisible();
  await assertNoViolations(page, "palette desktop");
  await page.keyboard.press("Escape");

  await page.goto("/cockpit/?lang=sk");
  await expect(page.locator("html")).toHaveAttribute("lang", "sk");
  await expect(page.getByRole("banner").getByText("živé", { exact: true })).toBeVisible();
  await assertNoViolations(page, "sk locale");
});
