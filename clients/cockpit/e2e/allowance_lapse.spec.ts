// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — owner ledger deadlines during an open dashboard session

import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { resolve } from "node:path";
import { promisify } from "node:util";
import { expect, test } from "@playwright/test";
import { startAllowanceDashboard } from "../test/allowanceDashboard";

/** Append a short-lived account only after the browser is ready for its first read. */
async function addExpiringAccount(store: string): Promise<void> {
  const python = process.env["SYNAPSE_COCKPIT_E2E_PYTHON"] ??
    (existsSync("../../.venv/bin/python") ? "../../.venv/bin/python" : "python");
  await promisify(execFile)(python, ["-c", `
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from _allowance_fixtures import create_allowance_account, record_allowance
store = Path(sys.argv[2])
now = datetime.now(UTC)
create_allowance_account(store, "short-plan", now - timedelta(hours=1),
                         expires_at=now + timedelta(seconds=10))
record_allowance(store, "short-plan", now, now, used=10,
                 resets_at=now + timedelta(hours=1))
`, resolve("../../tests"), store]);
}

test("a plan lapse withdraws the meter before the next poll and keeps its history", async ({ page }) => {
  test.setTimeout(90_000);
  const dashboard = await startAllowanceDashboard(resolve(process.env["SYNAPSE_COCKPIT_E2E_DIST"] ?? "dist"));
  try {
    await page.goto(new URL("/cockpit/", dashboard.base).href);
    await page.getByLabel("Dashboard bearer token").fill(dashboard.token);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
    const open = page.getByRole("button", { name: "Usage allowances", exact: true });
    await expect(open).toBeVisible();
    await addExpiringAccount(dashboard.store);
    let reads = 0;
    page.on("request", (request) => {
      if (new URL(request.url()).pathname === "/allowances.json") reads++;
    });
    await open.click();
    const meter = page.getByRole("meter", { name: "anthropic · short-plan · five_hour" });
    await expect(meter).toHaveAttribute("value", "90");
    const bar = page.locator(".allowances__bars li").filter({ hasText: "short-plan" });
    const card = page.getByRole("article").filter({ hasText: "short-plan" });
    await expect(bar).toContainText("Account unavailable", { timeout: 15_000 });
    await expect(meter).toHaveCount(0);
    await expect(card.getByText("Account unavailable")).toBeVisible();
    await expect(card.getByRole("img")).toBeVisible();
    await expect(page.getByRole("meter", { name: "openai · account-b · seven_day" })).toHaveAttribute("value", "0");
    expect(reads).toBe(1);
    await card.getByText("Observation data").click();
    await expect(card.getByRole("cell", { name: "90%", exact: true })).toBeVisible();

    // A new time window obtains an independent verdict from the server.
    const refreshed = page.waitForResponse((response) =>
      response.url().includes("/allowances.json?days=30") && response.status() === 200,
    );
    await page.getByRole("button", { name: "30 days", exact: true }).click();
    await refreshed;
    await expect(bar).toContainText("Account unavailable");
    await expect(meter).toHaveCount(0);
  } finally {
    await dashboard.stop();
  }
});
