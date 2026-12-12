// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — same task classifications in a live hub and its replay

import { expect, test } from "@playwright/test";
import { startHarness, stop } from "./fleetHarness";

const bearer = process.env["SYNAPSE_COCKPIT_E2E_TOKEN"];
if (!bearer) throw new Error("SYNAPSE_COCKPIT_E2E_TOKEN is required");

test("history keeps manual blocks, started work and cancelled prerequisites in their live buckets", async ({ page, request }) => {
  test.setTimeout(90_000);
  const { harness, url } = await startHarness();
  try {
    const origin = new URL(url).origin;
    const headers = { Authorization: "Bearer " + bearer, Origin: origin };
    for (const [id, status, depends_on] of [
      ["manual", "blocked", []],
      ["running", "in_progress", ["manual"]],
      ["dropped", "cancelled", []],
      ["waiting", "open", ["manual", "running", "dropped"]],
      ["released", "open", ["dropped"]],
    ] as const) {
      const declared = await request.post(origin + "/task", { headers, data: { id, title: id, depends_on } });
      expect(declared.status(), "declare " + id).toBe(200);
      if (status !== "open") {
        const update = await request.post(origin + "/task/update", { headers, data: { id, status } });
        expect(update.status(), "update " + id).toBe(200);
      }
    }
    await page.goto(url);
    await page.getByLabel("Dashboard bearer token").fill(bearer);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
    const board = page.getByRole("region", { name: "Task board", exact: true });
    const summary = page.locator(".work-overview");
    await expect(summary.locator("strong").nth(1)).toHaveText("1");
    await expect(summary.locator("strong").nth(2)).toHaveText("2");
    await page.getByLabel("Focus the claims and board on one identity").fill("sample/no-claims");
    await expect(board.getByText("No tasks match this focus.")).toBeVisible();
    await expect(board.getByText("2 blocked", { exact: true })).toHaveCount(0);
    await expect(summary.locator("strong").nth(2)).toHaveText("0");
    await page.getByRole("button", { name: "Clear the focus lens" }).click();
    const modes = page.getByRole("group", { name: "Fleet evidence time mode" });
    for (const mode of ["live", "history"] as const) {
      if (mode === "history") {
        await modes.getByRole("button", { name: "history", exact: true }).click();
        await expect(summary).toHaveCount(0, { timeout: 20_000 });
        const closed = board.locator(".board-row--done");
        await expect(closed).toContainText("dropped");
        await closed.locator(".board-row__task").click();
        const source = page.getByRole("dialog", { name: "Task dropped" });
        await expect(source).toContainText("Dependent tasks");
        const dependent = source.getByRole("listitem").filter({ hasText: "waiting" });
        await expect(dependent).toContainText("blocked");
        await expect(dependent).toContainText("Unmet prerequisites: 2 of 3");
        await expect(source.getByRole("listitem").filter({ hasText: "released" })).toContainText("ready");
        await page.keyboard.press("Escape");
      }
      await expect(board.locator(".board-row--blocked")).toHaveCount(2);
      await expect(board.locator(".board-row--blocked")).toContainText(["manual", "waiting"]);
      await expect(board.locator(".board-row--open")).toContainText("running");
      await expect(board.locator(".board-row--ready")).toContainText("released");
      await expect(board.getByText("2 blocked", { exact: true })).toBeVisible();
      const search = board.getByLabel("Find a task by id or title");
      await search.fill("running");
      await expect(board.locator(".board-row")).toHaveCount(1);
      await expect(board.getByText("2 blocked", { exact: true })).toBeVisible();
      await search.clear();
    }
    await modes.getByRole("button", { name: "live", exact: true }).click();
    await expect(summary.locator("strong").nth(2)).toHaveText("2");
    const opener = board.getByRole("button", { name: /waiting/u });
    await opener.focus();
    await page.keyboard.press("Enter");
    const detail = page.getByRole("dialog", { name: "Task waiting" });
    await expect(detail).toContainText("Unmet prerequisites: 2 of 3");
    await expect(detail.getByRole("listitem").filter({ hasText: "dropped" })).toContainText("cancelled");
    for (const [id, status, remaining] of [["manual", "cancelled", 1], ["running", "done", 0]] as const) {
      const update = await request.post(origin + "/task/update", { headers, data: { id, status } });
      expect(update.status()).toBe(200);
      await expect(detail).toContainText("Unmet prerequisites: " + remaining + " of 3", { timeout: 15_000 });
    }
    await expect(detail).toContainText("ready");
    await page.keyboard.press("Escape");
    await expect(opener).toBeFocused();
    await expect(summary.locator("strong").nth(2)).toHaveText("0");
  } finally {
    await stop(harness);
  }
});
