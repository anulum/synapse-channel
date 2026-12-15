// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — built cockpit panel containment acceptance

import { expect, test } from "@playwright/test";
import { formatMessage, type CockpitLocale } from "../src/lib/i18n";

const bearer = process.env["SYNAPSE_COCKPIT_E2E_TOKEN"];
if (!bearer) throw new Error("SYNAPSE_COCKPIT_E2E_TOKEN is required");

for (const width of [1100, 1280, 1440, 1920]) {
  test(`panels and header controls fit a ${width}px viewport`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 });
    await page.goto("/cockpit/");
    await page.getByLabel("Dashboard bearer token").fill(bearer);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
    const banner = page.getByRole("banner");
    await expect(banner.getByText("live", { exact: true })).toBeVisible();
    await page.evaluate(() => document.fonts.ready);

    for (const language of ["EN", "SK", "DE", "ES", "FR"]) {
      await banner.getByRole("combobox").first().selectOption({ label: language });
      for (let density = 0; density < 2; density += 1) {
        await test.step(`${language}/density-${density}`, async () => {
          if (density === 0) await expect(page.locator("html")).not.toHaveAttribute("data-density");
          else await expect(page.locator("html")).toHaveAttribute("data-density", "compact");
          await expect.poll(async () => page.evaluate(() => {
            const header = document.querySelector("header")!.getBoundingClientRect();
            const targets = document.querySelectorAll(
              "header, header button, header select, header input, section[aria-label]",
            );
            return Array.from(targets).flatMap((element) => {
              const rect = element.getBoundingClientRect();
              if (rect.width === 0 || rect.height === 0) return [];
              const outsideHeader = element.closest("header") !== null
                && (rect.top < header.top - 1 || rect.bottom > header.bottom + 1);
              return rect.left < -1 || rect.right > innerWidth + 1 || outsideHeader
                ? [{
                    label: element.getAttribute("aria-label") ?? element.textContent,
                    left: rect.left,
                    right: rect.right,
                    outsideHeader,
                  }]
                : [];
            });
          })).toEqual([]);
          const locale = language.toLowerCase() as CockpitLocale;
          for (const key of ["risk.aria", "findings.aria", "board.aria", "roster.aria"] as const) {
            await expect(page.getByRole("region", { name: formatMessage(locale, key), exact: true })).toBeVisible();
          }
          if (language === "EN" && density === 0) {
            const screenshot = test.info().outputPath("contained-deck.png");
            await page.screenshot({ path: screenshot });
            await test.info().attach("contained-deck", {
              path: screenshot,
              contentType: "image/png",
            });
          }
        });
        await banner.getByRole("button", {
          name: /Toggle display density|Prepnúť hustotu zobrazenia|Anzeigedichte umschalten|Cambiar la densidad de visualización|Changer la densité d’affichage/u,
        }).click();
      }
    }
  });
}

for (const locale of ["en", "sk", "de", "es", "fr"]) {
  test(`short screens keep status, controls and work visible together (${locale})`, async ({ page }, info) => {
    await page.goto("/cockpit/");
    await page.getByLabel("Dashboard bearer token").fill(bearer);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
    const banner = page.getByRole("banner");
    await expect(banner.getByText("live", { exact: true })).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    await banner.locator(".hud__locale select").selectOption(locale);
    for (const width of [641, 720, 721, 768, 900, 901, 999, 1000, 1024, 1100, 1101, 1280, 1440, 1599]) {
      await page.setViewportSize({ width, height: 720 });
      const metrics = await banner.evaluate((header) => {
        const box = header.getBoundingClientRect();
        const measure = (selector: string) => header.querySelector(selector)!.getBoundingClientRect();
        const controls = Array.from(header.querySelectorAll("button, input, select"));
        const status = measure(".hud__kpis");
        const beacon = measure(".beacon");
        return {
          height: Math.ceil(box.height),
          sameLine: beacon.top >= status.top - 1 && beacon.bottom <= status.bottom + 1,
          overflow: header.scrollWidth > header.clientWidth + 1,
          clipped: controls.some((item) => {
            const rect = item.getBoundingClientRect();
            return rect.left < box.left - 1 || rect.right > box.right + 1 ||
              rect.top < box.top - 1 || rect.bottom > box.bottom + 1;
          }),
        };
      });
      expect.soft(metrics, width + "/" + locale).toEqual({
        height: expect.any(Number), sameLine: true, overflow: false, clipped: false,
      });
      expect.soft(metrics.height, width + "/" + locale).toBeLessThanOrEqual(width >= 1000 ? 122 : 172);
      await expect(page.locator(".work-overview")).toBeInViewport({ ratio: 1 });
      if (locale === "sk" && [768, 1100, 1280].includes(width)) {
        await page.screenshot({ path: info.outputPath("header-" + width + ".png") });
      }
    }
  });
}
