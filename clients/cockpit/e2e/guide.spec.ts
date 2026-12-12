// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — production localisation and contextual-guide acceptance

import { expect, test, type Page } from "@playwright/test";
import axe from "axe-core";

interface AxeWindow extends Window {
  readonly axe: {
    run(root: Document | Element): Promise<{ readonly violations: readonly { readonly id: string }[] }>;
  };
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
  const input = page.getByLabel("Dashboard bearer token");
  if (await input.isVisible()) {
    await input.fill(bearer);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
  }
  await expect(page.getByRole("banner").getByText("live", { exact: true })).toBeVisible();
}

test("the built cockpit guide is contextual, local, multilingual, persistent, and narrow-width safe", async ({ page }) => {
  await page.addInitScript({ content: axe.source });
  await page.goto("/cockpit/?panel=audit&lang=en");
  await unlock(page);
  const switchToDark = page.getByRole("button", { name: "Switch to dark theme" });
  if (await switchToDark.isVisible()) await switchToDark.click();
  await expect(page.getByRole("button", { name: "Switch to light theme" })).toBeVisible();

  await page.keyboard.press("?");
  const guide = page.getByRole("dialog", { name: "Cockpit guide" });
  await expect(guide).toBeVisible();
  await expect(guide.getByText("Guide for Audit")).toBeVisible();
  await expect(guide).toContainText("no query or usage telemetry leaves this browser");

  await guide.getByLabel("Search the cockpit guide").fill("keyboard");
  await expect(guide.getByText("Keyboard and accessibility")).toBeVisible();
  await expect(guide.getByText("Audit", { exact: true })).toHaveCount(0);

  await guide.getByLabel("Interface language").selectOption("sk");
  await expect(page.getByRole("dialog", { name: "Príručka cockpit-u" })).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("lang", "sk");
  expect(new URL(page.url()).searchParams.get("lang")).toBe("sk");
  expect(await page.evaluate(() => localStorage.getItem("cockpit-locale"))).toBe("sk");

  await page.getByRole("dialog", { name: "Príručka cockpit-u" })
    .getByLabel("Jazyk rozhrania").selectOption("de");
  const germanGuide = page.getByRole("dialog", { name: "Cockpit-Handbuch" });
  await expect(germanGuide).toBeVisible();
  await expect(germanGuide).toContainText("Nutzungsmetrik verlässt diesen Browser");
  await expect(page.locator("html")).toHaveAttribute("lang", "de");
  expect(new URL(page.url()).searchParams.get("lang")).toBe("de");
  expect(await page.evaluate(() => localStorage.getItem("cockpit-locale"))).toBe("de");

  await germanGuide.getByLabel("Sprache der Benutzeroberfläche").selectOption("es");
  const spanishGuide = page.getByRole("dialog", { name: "Guía del cockpit" });
  await expect(spanishGuide).toBeVisible();
  await expect(spanishGuide).toContainText("ninguna consulta ni telemetría de uso sale de este navegador");
  await expect(page.locator("html")).toHaveAttribute("lang", "es");
  expect(new URL(page.url()).searchParams.get("lang")).toBe("es");
  expect(await page.evaluate(() => localStorage.getItem("cockpit-locale"))).toBe("es");

  await spanishGuide.getByLabel("Idioma de la interfaz").selectOption("fr");
  const frenchGuide = page.getByRole("dialog", { name: "Guide du cockpit" });
  await expect(frenchGuide).toBeVisible();
  await expect(frenchGuide).toContainText("aucune requête ni télémétrie d’usage ne quitte ce navigateur");
  await expect(page.locator("html")).toHaveAttribute("lang", "fr");
  expect(new URL(page.url()).searchParams.get("lang")).toBe("fr");
  expect(await page.evaluate(() => localStorage.getItem("cockpit-locale"))).toBe("fr");
  const darkResult = await page.evaluate(async () =>
    (window as unknown as AxeWindow).axe.run(document),
  );
  expect(darkResult.violations, JSON.stringify(darkResult.violations)).toEqual([]);

  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.getByRole("button", { name: "Passer au thème clair" }).click();
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("lang", "fr");
  await expect(page.getByLabel("Langue de l’interface")).toHaveValue("fr");

  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Ouvrir le guide du cockpit" }).click();
  const narrowGuide = page.getByRole("dialog", { name: "Guide du cockpit" });
  await expect(narrowGuide).toBeVisible();
  const box = await narrowGuide.boundingBox();
  expect(box?.x).toBe(0);
  expect(box?.width).toBe(390);
  expect(await narrowGuide.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  const lightResult = await page.evaluate(async () =>
    (window as unknown as AxeWindow).axe.run(document),
  );
  expect(lightResult.violations, JSON.stringify(lightResult.violations)).toEqual([]);

  await narrowGuide.getByRole("button", { name: "Ouvrir l’assistant de configuration en lecture seule" }).click();
  const frenchSetup = page.getByRole("dialog", { name: "Assistant de configuration" });
  await expect(frenchSetup).toBeVisible();
  expect(await frenchSetup.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);

  await frenchSetup.getByRole("button", { name: "Fermer l’assistant de configuration" }).click();
  await page.setViewportSize({ width: 844, height: 390 });
  await page.getByRole("button", { name: "Ouvrir le guide du cockpit" }).click();
  const landscapeGuide = page.getByRole("dialog", { name: "Guide du cockpit" });
  await expect(landscapeGuide).toBeVisible();
  expect(await landscapeGuide.evaluate((element) =>
    element.scrollWidth <= element.clientWidth && element.getBoundingClientRect().height <= 390,
  )).toBe(true);
});

test("phone controls expose access, commands and guide together in every language", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 720 });
  await page.goto("/cockpit/?lang=en");
  await unlock(page);
  const row = page.locator(".hud__controls");
  const guide = row.locator(".hud__guide");
  const locale = row.locator(".hud__locale select");
  for (const language of ["sk", "en", "de", "fr", "es"]) {
    await locale.selectOption(language);
    await page.evaluate(() => document.fonts.ready);
    for (const width of [390, 320, 640]) {
      await page.setViewportSize({ width, height: 720 });
      await row.evaluate((element) => element.scrollTo(0, 0));
      const clipped = await row.evaluate((element) => {
        const bounds = element.getBoundingClientRect();
        const controls = element.querySelectorAll<HTMLElement>(".role-badge, .hud__commands:not(.hud__setup)");
        return Array.from(controls).filter((control) => {
          const box = control.getBoundingClientRect();
          return box.left < bounds.left - 1 || box.right > bounds.right + 1 ||
            box.height < 44 || control.scrollWidth > control.clientWidth + 1;
        }).map((control) => control.className);
      });
      expect(clipped, language + " at " + width).toEqual([]);
      await expect(row.locator(".role-badge__change")).toBeInViewport({ ratio: 1 });
      await expect(row.locator(".hud__commands").first()).toBeInViewport({ ratio: 1 });
      await expect(guide).toBeInViewport({ ratio: 1 });
      await expect(page.locator(".work-overview")).toBeInViewport({ ratio: 1 });
    }
  }
  await page.setViewportSize({ width: 320, height: 720 });
  await guide.click();
  await expect(page.getByRole("dialog", { name: "Guía del cockpit" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(guide).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(row.locator(".hud__setup")).toBeFocused();
  await expect(row.locator(".hud__setup")).toBeInViewport({ ratio: 1 });
});
