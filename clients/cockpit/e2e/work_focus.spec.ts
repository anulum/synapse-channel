// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — focus survives live changes to the first blocker

import { expect, test } from "@playwright/test";
import { startHarness, stop } from "./fleetHarness";

const bearer = process.env["SYNAPSE_COCKPIT_E2E_TOKEN"];
if (!bearer) throw new Error("SYNAPSE_COCKPIT_E2E_TOKEN is required");

test("return to the original task or its region when the first blocker changes", async ({ page, request }) => {
  test.setTimeout(90_000);
  const { harness, url } = await startHarness();
  try {
    const origin = new URL(url).origin;
    const headers = { Authorization: "Bearer " + bearer, Origin: origin };
    const ids = ["LIGHT-204", "LIGHT-205"];
    const update = async (id: string, status: string) => {
      const result = await request.post(origin + "/task/update", { headers, data: { id, status } });
      expect(result.status()).toBe(200);
    };
    for (const id of ids) {
      const result = await request.post(origin + "/task", { headers, data: { id, title: "Review" } });
      expect(result.status()).toBe(200);
      await update(id, "blocked");
    }
    await page.goto(url);
    await page.getByLabel("Dashboard bearer token").fill(bearer);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
    const board = page.getByRole("region", { name: "Task board", exact: true });
    const row = board.locator(".board-row").first();
    const opener = row.getByRole("button");
    await expect.soft(opener).toHaveAccessibleName("LIGHT-204 Review");
    await row.locator(".board-row__status").click();
    await expect(page.getByRole("dialog", { name: "Task LIGHT-204" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect.soft(opener).toBeFocused();

    const overview = page.locator(".work-overview");
    for (const [index, id] of ids.entries()) {
      const button = overview.getByRole("button", { name: "Blocked " + (2 - index) + " " + id });
      await button.focus();
      await page.keyboard.press("Enter");
      await expect(page.getByRole("dialog", { name: "Task " + id })).toBeVisible();
      await update(id, "done");
      await expect(overview.locator("strong").last()).toHaveText(String(1 - index), { timeout: 15_000 });
      await page.keyboard.press("Escape");
      await expect.soft(overview).toBeFocused();
    }
  } finally {
    await stop(harness);
  }
});
