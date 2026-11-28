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
  const input = page.getByLabel("Dashboard bearer token");
  if (await input.isVisible()) {
    await input.fill(bearer);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
  }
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

test("the built live deck has zero axe violations in both themes and viewports", async ({ page }) => {
  // Install through Playwright's pre-document hook. Unlike an inline <script>,
  // this preserves the production `script-src 'self'` policy under test.
  await page.addInitScript({ content: axe.source });
  await unlock(page);
  // The harness seeds a re-checked and a retracted finding, so the audit
  // covers every marking the findings panel draws.
  const findings = page.getByRole("region", { name: "Findings stream", exact: true });
  await expect(findings.getByText("verified-at-source", { exact: true })).toBeVisible({ timeout: 20_000 });
  await expect(findings.getByText("retracted", { exact: true })).toBeVisible();

  const viewports = [
    { name: "desktop", width: 1440, height: 1000 },
    { name: "phone", width: 390, height: 844 },
  ] as const;
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    for (const theme of ["dark", "light"] as const) {
      const current = await page.locator("html").getAttribute("data-theme");
      if ((current === "light" ? "light" : "dark") !== theme) {
        await page.getByRole("button", { name: /Switch to (?:dark|light) theme/u }).click();
      }
      await waitForThemeTransition(page);
      const violations = await runWcag22Audit(page);
      expect(violations, `${viewport.name}/${theme}: ${JSON.stringify(violations)}`).toEqual([]);
    }
  }

  // An active focus lens draws its input in the warning colour; that text must
  // still read at 4.5:1 in both themes.
  await page.setViewportSize(viewports[0]);
  await page.getByLabel("Focus the claims and board on one identity").fill("cockpit-e2e-dashboard");
  await expect(page.locator(".hud__focus--on")).toBeVisible();
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    for (const theme of ["dark", "light"] as const) {
      const current = await page.locator("html").getAttribute("data-theme");
      if ((current === "light" ? "light" : "dark") !== theme) {
        await page.getByRole("button", { name: /Switch to (?:dark|light) theme/u }).click();
      }
      await waitForThemeTransition(page);
      const violations = await runWcag22Audit(page);
      expect(
        violations,
        `focus lens ${viewport.name}/${theme}: ${JSON.stringify(violations)}`,
      ).toEqual([]);
    }
  }
  await page.setViewportSize(viewports[0]);
  await page.getByRole("button", { name: "Clear the focus lens" }).click();
  await expect(page.locator(".hud__focus--on")).toHaveCount(0);

  await page.setViewportSize(viewports[0]);
  await page.getByRole("tab", { name: "incident" }).click();
  await page.getByLabel("Incident title").fill("Accessibility incident review");
  await page.getByRole("button", { name: /continue to evidence/u }).click();
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    for (const theme of ["dark", "light"] as const) {
      const current = await page.locator("html").getAttribute("data-theme");
      if ((current === "light" ? "light" : "dark") !== theme) {
        await page.getByRole("button", { name: /Switch to (?:dark|light) theme/u }).click();
      }
      await waitForThemeTransition(page);
      const violations = await runWcag22Audit(page);
      expect(
        violations,
        `incident ${viewport.name}/${theme}: ${JSON.stringify(violations)}`,
      ).toEqual([]);
    }
  }

  await page.setViewportSize(viewports[0]);
  await page.getByRole("tab", { name: "fleet" }).click();
  await page.getByLabel("identity or project").fill("cockpit-e2e");
  await page.getByLabel("delivery health").selectOption("deferred");
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    for (const theme of ["dark", "light"] as const) {
      const current = await page.locator("html").getAttribute("data-theme");
      if ((current === "light" ? "light" : "dark") !== theme) {
        await page.getByRole("button", { name: /Switch to (?:dark|light) theme/u }).click();
      }
      await waitForThemeTransition(page);
      const violations = await runWcag22Audit(page);
      expect(
        violations,
        `communications ${viewport.name}/${theme}: ${JSON.stringify(violations)}`,
      ).toEqual([]);
    }
  }

  await page.setViewportSize(viewports[0]);
  await page.keyboard.press("?");
  await expect(page.getByRole("dialog", { name: "Cockpit guide" })).toBeVisible();
  const guideViolations = await runWcag22Audit(page);
  expect(
    guideViolations,
    `guide desktop: ${JSON.stringify(guideViolations)}`,
  ).toEqual([]);
  await page.keyboard.press("Escape");

  // Command palette modal dialog (aria-modal + keyboard focus trap).
  await page.getByRole("button", { name: "Open command palette" }).click();
  await expect(page.getByRole("dialog", { name: "Command palette" })).toBeVisible();
  const paletteViolations = await runWcag22Audit(page);
  expect(
    paletteViolations,
    `palette desktop: ${JSON.stringify(paletteViolations)}`,
  ).toEqual([]);
  await page.keyboard.press("Escape");

  // Non-English locale (?lang=sk) preserves WCAG 2.2 AA compliance.
  await page.goto("/cockpit/?lang=sk");
  await expect(page.locator("html")).toHaveAttribute("lang", "sk");
  await expect(page.getByRole("banner").getByText("živé", { exact: true })).toBeVisible();
  const skViolations = await runWcag22Audit(page);
  expect(skViolations, `sk locale: ${JSON.stringify(skViolations)}`).toEqual([]);
});
