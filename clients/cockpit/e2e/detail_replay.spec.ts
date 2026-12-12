// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — inspect one task before and after a real claim

import { expect, test } from "@playwright/test";
import { rosterInspectName } from "../src/lib/roster";
import { startFleet, startHarness, stop, type Fleet } from "./fleetHarness";

const bearer = process.env["SYNAPSE_COCKPIT_E2E_TOKEN"];
if (!bearer) throw new Error("SYNAPSE_COCKPIT_E2E_TOKEN is required");

test("task events stop at B while the roster and its claims stay live", async ({ page }) => {
  test.setTimeout(90_000);
  const { harness, url } = await startHarness();
  let fleet: Fleet | undefined;
  try {
    fleet = await startFleet(["--two-acts"]);
    await page.goto(url);
    await page.getByLabel("Dashboard bearer token").fill(bearer);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
    const modes = page.getByRole("group", { name: "Fleet evidence time mode" });
    const task = page.getByRole("region", { name: "Task board", exact: true })
      .getByRole("button", { name: "LIGHT-204 Update the quick start", exact: true });
    const drawer = page.getByRole("dialog", { name: "Task LIGHT-204" });
    await expect(task).toBeVisible();
    await modes.getByRole("button", { name: "history", exact: true }).click();
    await expect(page.locator(".work-overview")).toHaveCount(0);
    await task.click();
    const labels = drawer.locator(".drawer__event-label");
    await expect(labels.first()).toBeVisible();
    const before = await labels.allTextContents();
    expect(before).toEqual(["task LIGHT-204 (open)"]);
    await page.keyboard.press("Escape");
    await fleet.secondAct();
    await expect(page.locator("table.log")).toContainText("claimed LIGHT-204", { timeout: 20_000 });
    for (const mode of ["history", "compare"] as const) {
      if (mode === "compare") {
        await modes.getByRole("button", { name: mode, exact: true }).click();
        await expect(page.locator(".replay__diff")).toBeVisible();
      }
      await task.click();
      await expect.soft(labels).toHaveText(before);
      await expect(drawer).not.toContainText("held by lighthouse/docs");
      await page.keyboard.press("Escape");
      await page.getByRole("button", { name: rosterInspectName("lighthouse/docs"), exact: true }).click();
      await expect.soft(page.getByRole("dialog", { name: "Agent lighthouse/docs" })
        .locator(".drawer__item-id")).toContainText(["LIGHT-204"]);
      await page.keyboard.press("Escape");
    }
    await modes.getByRole("button", { name: "live", exact: true }).click();
    await expect(page.locator(".work-overview")).toBeVisible();
    await task.click();
    await expect(drawer).toContainText("held by lighthouse/docs");
    await expect(labels).toContainText(["claimed LIGHT-204"]);
  } finally {
    if (fleet) await stop(fleet.started);
    await stop(harness);
  }
});
