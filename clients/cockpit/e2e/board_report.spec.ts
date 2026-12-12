// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — a downloaded board retains its data source and omissions

import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";
import { startFleet, startHarness, stop, type Fleet } from "./fleetHarness";

const bearer = process.env["SYNAPSE_COCKPIT_E2E_TOKEN"];
if (!bearer) throw new Error("SYNAPSE_COCKPIT_E2E_TOKEN is required");

/** Read the actual Markdown attachment after the browser completes the download. */
async function report(page: Page): Promise<string> {
  const pending = page.waitForEvent("download");
  await page.getByRole("region", { name: "Task board" }).getByRole("button", { name: "report", exact: true }).click();
  const download = await pending;
  expect(download.suggestedFilename()).toBe("board-report.md");
  return readFile(await download.path(), "utf8");
}

test("board exports follow the snapshot, filters, whole-hub history and observed peer", async ({ page }) => {
  test.setTimeout(120_000);
  const { harness, url } = await startHarness({ observedPeer: true, scopeGroups: true });
  let fleet: Fleet | undefined;
  try {
    fleet = await startFleet();
    await page.goto(url);
    await page.getByLabel("Dashboard bearer token").fill(bearer);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
    const board = page.getByRole("region", { name: "Task board", exact: true });
    await expect(board.getByText("2 closed not loaded")).toBeVisible();
    const whole = await report(page);
    expect(whole).toContain("- scope: snapshot all");
    expect(whole).toContain("2 closed tasks omitted");
    expect(whole).toContain("- tasks: 7");
    expect(whole).toContain("gates HARBOUR-102");
    expect(whole).not.toContain("unblocked HARBOUR-102");
    expect(whole).not.toContain("full board");

    const working = (count: number) =>
      board.getByRole("button", { name: "In progress " + count, exact: true });
    const summary = page.locator(".work-overview strong").nth(1);
    await expect(summary).toHaveText("3");
    await expect(working(3)).toBeVisible();
    await working(3).click();
    await expect(board.locator(".board-row__status")).toHaveText(Array(3).fill("in_progress"));
    const running = await report(page);
    expect(running).toContain("## in_progress · 3");
    expect(running).toContain("- tasks: 3");
    expect(running).not.toContain("## open");
    await working(3).click();

    const picker = page.locator(".hud__scope-select");
    await picker.selectOption("group:ships");
    await expect(board).toContainText("scope: group:ships");
    await expect(board).toContainText("LIGHT-201");
    expect(await report(page)).toContain("- scope: snapshot group:ships");
    await picker.selectOption("project:harbour");
    await expect(board).not.toContainText("LIGHT-201");
    await expect(board).toContainText("HARBOUR-101");
    const project = await report(page);
    expect(project).toContain("- scope: snapshot project:harbour");
    expect(project).toContain("1 closed task omitted");
    expect(project).not.toContain("LIGHT-201");
    expect(project).toContain("- tasks: 4");
    await page.getByLabel("Focus the claims and board on one identity").fill("harbour/api");
    await expect(board.locator(".board-row")).toHaveCount(3);
    await expect(summary).toHaveText("1");
    await working(1).click();
    await expect(board.locator(".board-row__task")).toHaveText(["HARBOUR-101"]);
    await board.getByRole("button", { name: "blocked 2", exact: true }).click();
    await expect(board.locator(".board-row")).toHaveCount(3);
    await board.getByRole("button", { name: "reset", exact: true }).click();
    const focused = await report(page);
    expect(focused).toContain("focus harbour/api");
    expect(focused).toContain("- tasks: 3");
    expect(focused).not.toContain("HARBOUR-104");
    await page.getByRole("button", { name: "Clear the focus lens" }).click();
    const search = board.getByLabel("Find a task by id or title");
    await expect(summary).toHaveText("2");
    await working(2).click();
    await search.fill("HARBOUR-101");
    const filtered = await report(page);
    expect(filtered).toContain("board query applied");
    expect(filtered).toContain("- tasks: 1");
    expect(filtered).toContain("in_progress");
    await search.clear();
    await expect(board.locator(".board-row")).toHaveCount(2);

    const modes = page.getByRole("group", { name: "Fleet evidence time mode" });
    await modes.getByRole("button", { name: "history", exact: true }).click();
    await expect(working(3)).toHaveAttribute("aria-pressed", "true", { timeout: 20_000 });
    await expect(board.locator(".board-row__status")).toHaveText(Array(3).fill("in_progress"));
    await working(3).click();
    await expect(board).toContainText("LIGHT-203", { timeout: 20_000 });
    const historical = await report(page);
    expect(historical).toMatch(/- scope: whole hub replay at sequence [1-9][0-9]*/u);
    expect(historical).toContain("- tasks: 9");
    expect(historical).not.toContain("project:harbour");
    expect(historical).not.toContain("closed tasks omitted");
    await modes.getByRole("button", { name: "live", exact: true }).click();
    await expect(board).not.toContainText("LIGHT-203");
    await picker.selectOption("peer:east-harbour");
    await expect(board).toContainText("EAST-1");
    const peer = await report(page);
    expect(peer).toContain("advisory peer:east-harbour");
    expect(peer).toContain("EAST-1");
    expect(peer).not.toContain("HARBOUR-101");
  } finally {
    if (fleet !== undefined) await stop(fleet.started);
    await stop(harness);
  }
});

test("a capped board keeps the hub's ready verdict and marks unseen prerequisites", async ({ page, request }) => {
  test.setTimeout(90_000);
  const { harness, url } = await startHarness({ taskCap: 2 });
  try {
    const origin = new URL(url).origin;
    const headers = { Authorization: "Bearer " + bearer, Origin: origin };
    for (const [id, depends_on] of [["base", []], ["build", ["base"]], ["waiting", ["elsewhere"]]] as const) {
      const post = await request.post(origin + "/task", { headers, data: { id, title: id, depends_on } });
      expect(post.status()).toBe(200);
      if (id === "base") {
        const update = await request.post(origin + "/task/update", { headers, data: { id, status: "done" } });
        expect(update.status()).toBe(200);
      }
    }
    await page.goto(url);
    await page.getByLabel("Dashboard bearer token").fill(bearer);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
    const board = page.getByRole("region", { name: "Task board", exact: true });
    await expect(board).toContainText("2 of 3");
    await expect(page.locator(".work-overview strong").last()).toHaveText("1");
    await expect(board.locator(".board-row--ready")).toContainText("build");
    await expect(board.locator(".board-row--blocked")).toContainText("waiting");
    await expect(board.locator(".dep-chip--missing")).toHaveCount(0);
    const markdown = await report(page);
    expect(markdown).toContain("capped reply from 3 tasks");
    expect(markdown).toContain("base (satisfied)");
    expect(markdown).toContain("elsewhere (not loaded)");
    for (const id of ["build", "waiting"]) {
      await board.getByRole("button", { name: id + " " + id }).click();
      const drawer = page.getByRole("dialog", { name: "Task " + id });
      await expect(drawer).toContainText("Not loaded");
      if (id === "waiting") {
        await expect(drawer).toContainText("Confirmed unmet: 0 · Unknown: 1");
      } else {
        await expect(drawer).toContainText("Unmet prerequisites: 0 of 1");
        await expect(drawer).toContainText("satisfied");
      }
      await page.keyboard.press("Escape");
    }
  } finally {
    await stop(harness);
  }
});
