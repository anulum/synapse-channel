// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — missing, unmeasured and out-of-window allowance observations

import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { resolve } from "node:path";
import { promisify } from "node:util";
import { expect, test } from "@playwright/test";
import { startAllowanceDashboard } from "../test/allowanceDashboard";

/** Populate a disposable ledger through the same owner-local appender used by the dashboard tests. */
async function addEvidence(store: string, stage: "account" | "reading"): Promise<void> {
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
if sys.argv[3] == "account":
    create_allowance_account(store, "sample", now - timedelta(days=15))
else:
    record_allowance(store, "sample", now - timedelta(days=9), now, used=40,
                     resets_at=now - timedelta(days=8))
`, resolve("../../tests"), store, stage]);
}

test("an operator can distinguish missing accounts, missing readings and an empty window", async ({ page }) => {
  test.setTimeout(90_000);
  const dashboard = await startAllowanceDashboard(resolve(process.env["SYNAPSE_COCKPIT_E2E_DIST"] ?? "dist"));
  try {
    dashboard.emptyLedger();
    await page.goto(new URL("/cockpit/", dashboard.base).href);
    await page.getByLabel("Dashboard bearer token").fill(dashboard.token);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
    await page.getByRole("button", { name: "Usage allowances", exact: true }).click();
    const panel = page.getByRole("region", { name: "Usage allowances", exact: true });
    await expect(panel.getByText("No allowance accounts have been reported.")).toBeVisible();
    await expect(panel).toContainText("--allowances-store");
    await expect(panel).toContainText("Sign-in status is unknown");
    await expect(panel.getByRole("meter")).toHaveCount(0);
    expect(existsSync(dashboard.store)).toBe(false);

    await addEvidence(dashboard.store, "account");
    const month = panel.getByRole("button", { name: "30 days" });
    await month.click();
    await expect(panel.getByRole("article")).toContainText("sample");
    await expect(panel).not.toContainText("--allowances-store");
    await expect(panel).toContainText("import-allowance");
    await expect(panel.getByRole("list")).toHaveCount(0);
    await expect(panel.getByRole("meter")).toHaveCount(0);

    await addEvidence(dashboard.store, "reading");
    await panel.getByRole("button", { name: "7 days" }).click();
    await expect(panel).toContainText("No measurements in the last 7 days");
    await expect(panel).not.toContainText("import-allowance");
    await expect(panel.getByRole("img")).toHaveCount(0);
    await month.click();
    await expect(panel.getByRole("img")).toBeVisible();
    await panel.getByText("Observation data").click();
    await expect(panel.getByRole("cell", { name: "60%", exact: true })).toBeVisible();
    await expect(panel.getByRole("meter")).toHaveCount(0);
    await expect(panel).not.toContainText(dashboard.store);
  } finally {
    await dashboard.stop();
  }
});
