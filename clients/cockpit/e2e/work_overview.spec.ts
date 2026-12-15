// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — opening a real team's work on the packaged dashboard

import { expect, test } from "@playwright/test";
import { formatMessage } from "../src/lib/i18n";
import { startFleet, startHarness, stop, type Fleet } from "./fleetHarness";

const bearer = process.env["SYNAPSE_COCKPIT_E2E_TOKEN"];
if (!bearer) throw new Error("SYNAPSE_COCKPIT_E2E_TOKEN is required");

test("the opening view leads from real work and blockers to the matching details", async ({ page }, info) => {
  test.setTimeout(90_000);
  const { harness, url } = await startHarness();
  let fleet: Fleet | undefined;
  try {
    fleet = await startFleet();
    await page.setViewportSize({ width: 1280, height: 720 });
    await page.goto(url);
    await page.getByLabel("Dashboard bearer token").fill(bearer);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
    const summary = page.getByRole("region", { name: "Team and work" });
    const names = summary.locator("small");
    await expect(names.nth(1)).toHaveText("HARBOUR-101");
    await expect(summary.locator("strong")).toHaveText([
      String(await page.locator(".roster-row").count()), "3", "3",
    ]);
    await expect(names.nth(2)).toHaveText("HARBOUR-102");
    await page.evaluate(() => document.fonts.ready);
    for (const width of [1280, 768, 390]) {
      await page.setViewportSize({ width, height: 720 });
      await page.locator(".hud__locale select").selectOption(width === 1280 ? "en" : "sk");
      const region = page.locator(".work-overview");
      await expect(region).toBeInViewport({ ratio: 1 });
      const top = await region.evaluate((element) => element.getBoundingClientRect().top);
      const bottom = await page.getByRole("banner").evaluate((banner) =>
        Math.max(...Array.from(banner.querySelectorAll("button, input, select"), (item) => item.getBoundingClientRect().bottom)),
      );
      expect(bottom).toBeLessThanOrEqual(top + 1);
      const controls = page.locator(".log-controls");
      await expect(controls).toBeVisible();
      expect(await controls.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
      expect(await controls.locator(".log-controls__search").first().evaluate((input) => input.clientWidth)).toBeGreaterThan(150);
      if (width >= 768) {
        expect(await page.locator(".board-controls input").evaluate((input) => input.clientWidth)).toBeGreaterThan(150);
      }
      if (width === 768) {
        await expect(page.locator(".roster-row").first()).toBeInViewport();
        await expect(page.locator(".board-row").first()).toBeInViewport();
        const log = page.locator(".log__row").first();
        await log.scrollIntoViewIfNeeded();
        await expect(log).toBeInViewport();
        await region.scrollIntoViewIfNeeded();
        await page.locator(".shell").evaluate((shell) => shell.scrollTo(0, 0));
      }
      await page.screenshot({ path: info.outputPath(`overview-${width}.png`) });
    }
    for (const id of ["HARBOUR-101", "HARBOUR-102"]) {
      await page.locator(".work-overview").getByRole("button", { name: new RegExp(id) }).click();
      await expect(page.getByRole("dialog", { name: formatMessage("sk", "drawer.taskAria", { id }) })).toBeVisible();
      await page.getByRole("button", { name: formatMessage("sk", "drawer.closeAria") }).click();
    }
    await page.getByRole("button", { name: formatMessage("sk", "mobile.board"), exact: true }).click();
    const toolbar = page.locator(".board-controls");
    const working = toolbar.getByRole("button", { name: "V práci 3", exact: true });
    await working.click();
    await expect(working).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator(".board-row__status")).toHaveText(Array(3).fill("in_progress"));
    const overview = page.locator(".work-overview");
    const search = toolbar.getByRole("textbox");
    const blockers = toolbar.getByRole("button", { name: `${formatMessage("sk", "board.group.blocked")} 3`, exact: true });
    for (const width of [390, 768, 1280]) {
      await page.setViewportSize({ width, height: 720 });
      await search.fill("no-such-card");
      await overview.getByRole("button", { name: "Blokované 3", exact: true }).click();
      await expect(blockers).toBeFocused();
      await expect(blockers).toBeInViewport();
      await expect(search).toHaveValue("");
      await expect(working).toHaveAttribute("aria-pressed", "false");
      await expect(page.locator(".board-row")).toHaveCount(3);
      await expect(page.locator(".board-row--blocked")).toHaveCount(3);
      await expect(page.locator(".board-row").first()).toBeInViewport();
      await overview.getByRole("button", { name: "V práci 3", exact: true }).press("Enter");
      await expect(working).toBeFocused();
      await expect(page.locator(".board-row__status")).toHaveText(Array(3).fill("in_progress"));
      if (width === 1280) {
        await page.getByRole("button", { name: "Relácie hostiteľa", exact: true }).click();
        await expect(page.locator(".roster-row")).toHaveCount(0);
      }
      await overview.getByRole("button", { name: /^Tím [0-9]+$/ }).click();
      await expect(page.locator(".roster-row__inspect").first()).toBeFocused();
      await expect(page.locator(".roster-row").first()).toBeInViewport();
      await overview.getByRole("button", { name: "V práci 3", exact: true }).click();
      await expect(working).toBeFocused();
      expect(await toolbar.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
    }
  } finally {
    if (fleet !== undefined) await stop(fleet.started);
    await stop(harness);
  }
});
