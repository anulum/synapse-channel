// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — the README cockpit picture, taken from a demonstration fleet

import { createHash } from "node:crypto";
import { writeFileSync } from "node:fs";
import { basename, resolve } from "node:path";
import { expect, test } from "@playwright/test";
import { rosterInspectName } from "../src/lib/roster";

import { startFleet, startHarness, stop, type Fleet, type Started } from "./fleetHarness";

const bearer = process.env["SYNAPSE_COCKPIT_E2E_TOKEN"];
if (!bearer) throw new Error("SYNAPSE_COCKPIT_E2E_TOKEN is required");

const WIDTH = 1280;
const HEIGHT = 900;
test("the README picture shows a working fleet in the built cockpit", async ({ page }) => {
  test.setTimeout(90_000);
  let harness: Started | undefined;
  let fleet: Fleet | undefined;
  try {
    const started = await startHarness();
    harness = started.harness;
    const url = started.url;

    // The fleet's first act leaves the standing state a cockpit finds: the plan
    // and two of its claims. The operator opens the cockpit on it; the second
    // act then happens before the open page, which is what the activity spine
    // draws.
    fleet = await startFleet(["--two-acts"]);
    await page.emulateMedia({ colorScheme: "dark" });
    await page.setViewportSize({ width: WIDTH, height: HEIGHT });
    await page.goto(url);
    await page.getByLabel("Dashboard bearer token").fill(bearer);
    await page.getByRole("button", { name: "unlock cockpit" }).click();
    const banner = page.getByRole("banner");
    await expect(banner.getByText("live", { exact: true })).toBeVisible();
    await expect(banner.getByText("stream", { exact: true })).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    await expect(page.locator("html")).not.toHaveAttribute("data-theme");
    await expect(page.locator("html")).not.toHaveAttribute("data-density");
    await expect(banner.getByRole("combobox", { name: "Interface language" })).toHaveValue("en");
    for (const claim of fleet.claims) {
      await expect(page.getByRole("region", { name: "File-scope claims", exact: true })).toContainText(claim);
    }
    // Let the first health report settle before LIGHT-204 is claimed.
    // A poll between its claim and work update would correctly flag an
    // orphan, then retain that intermediate observation for two minutes.
    await expect(page.getByRole("region", { name: "Risk rail", exact: true }))
      .toContainText("hub health anomalies · 1", { timeout: 20_000 });
    const { participants, tasks, claims, closed, finding } = await fleet.secondAct();
    expect(claims.length).toBe(fleet.claims.length + 1);
    expect(closed.length).toBeGreaterThan(0);

    const region = (name: string) => page.getByRole("region", { name, exact: true });
    for (const name of ["Fleet roster", "File-scope claims", "Task board", "Risk rail", "Findings stream", "Signal log"]) {
      await expect(region(name)).toBeVisible();
    }
    for (const participant of participants) {
      await expect(region("Fleet roster").getByRole("button", { name: rosterInspectName(participant), exact: true }))
        .toBeVisible();
    }
    // The participants connect through the client library and run no waiter: the
    // socket that receives their messages is their own, so each reads listening.
    await expect(region("Fleet roster").locator(".roster-row--not-listening")).toHaveCount(0);
    // Every participant acted within the hub's 90-second window, so the hub proves
    // each one live and none reads deaf.
    for (const word of ["waker missing", "offline", "not listening", "silent", "deaf"]) {
      await expect(region("Fleet roster")).not.toContainText(word);
    }
    // The snapshot carries open work in full and counts the closed tasks.
    for (const task of tasks.filter(task => !closed.includes(task))) {
      await expect(region("Task board")).toContainText(task);
    }
    for (const task of closed) await expect(region("Task board")).not.toContainText(task);
    await expect(region("Task board").getByText(`${closed.length} closed not loaded`, { exact: true }))
      .toBeVisible();
    // The finding the second act records arrives through /findings.json.
    const findings = region("Findings stream");
    await expect(findings).toContainText(finding, { timeout: 20_000 });
    await expect(findings.getByText("decision", { exact: true })).toBeVisible();
    await expect(findings.getByText("untraceable", { exact: true })).toBeVisible();
    for (const claim of claims) {
      await expect(region("File-scope claims")).toContainText(claim);
      await expect(region("Signal log")).toContainText(`claimed ${claim}`);
    }
    // Every kind of event keeps its own lane, kind and actor in the signal log: the
    // fleet's task updates and finding, and the operator relay the harness seeds.
    const logCells = async (label: string) => {
      const row = region("Signal log").locator("tr.log__row")
        .filter({ has: page.locator("td.log__label", { hasText: label }) });
      await expect(row).toHaveCount(1);
      return {
        lane: await row.locator(".log__lane").textContent(),
        kind: await row.locator(".log__kind").textContent(),
        actor: await row.locator(".log__actor .ident").getAttribute("title"),
      };
    };
    for (const claim of claims) {
      const update = await logCells(`updated ${claim} (working)`);
      expect([update.lane, update.kind]).toEqual(["claims", "claim"]);
      expect(participants).toContain(update.actor);
    }
    expect(await logCells(finding)).toEqual({
      lane: "task",
      kind: "finding",
      actor: participants.find(participant => participant.endsWith("/reviewer")),
    });
    expect(await logCells("operator release cockpit-e2e-audit-seed (applied)")).toEqual({
      lane: "task",
      kind: "task",
      actor: "operator:cockpit-e2e-seed",
    });
    // Every row carries the hub's words: an actor, or "—" where the record names
    // none, and never a bare stored kind in place of a line.
    const cells = await region("Signal log").locator("tr.log__row").evaluateAll(rows =>
      rows.map(row => ({
        actor: row.querySelector(".log__actor")?.textContent ?? "",
        label: row.querySelector(".log__label")?.textContent ?? "",
      })),
    );
    expect(cells.length).toBeGreaterThan(0);
    for (const cell of cells) {
      expect(cell.actor).not.toBe("");
      expect(cell.label).not.toMatch(/^[a-z]+(?:_[a-z]+)+$/u);
    }
    await expect(region("Risk rail")).toContainText("amber", { ignoreCase: true });
    await expect(region("Risk rail")).toContainText("HARBOUR-103");
    // The fleet's plan, posted in its first act, holds four unfinished
    // prerequisites and one name nobody posted. An unfinished prerequisite is
    // shown once, under the pending gates; the hub's anomalies keep only the
    // name its log does not know, and say how many rows the gates show.
    const rail = region("Risk rail");
    await expect(rail).toContainText("hub health anomalies · 1", { timeout: 20_000 });
    await expect(rail.getByText("4 under pending gates", { exact: true })).toHaveCount(1);
    await expect(rail.getByText("depends on HARBOUR-110, not in the log", { exact: true })).toHaveCount(1);
    await expect(rail.getByText(/^waits on unfinished /u)).toHaveCount(0);
    await expect(rail).toContainText("pending gates · 3");
    await expect(rail.getByText("waits on HARBOUR-101", { exact: true })).toHaveCount(2);
    await expect(rail.getByText("waits on HARBOUR-101, HARBOUR-104, HARBOUR-110", { exact: true })).toHaveCount(1);
    await expect(rail).not.toContainText("absent");
    await expect(region("Reliability evidence")).not.toContainText("Waiting for the hub.");
    // Arrival notices are transient and cover the panel beneath them; the picture is the settled view.
    await expect(page.locator(".toasts")).toHaveCount(0, { timeout: 30_000 });
    await expect(banner.getByText("stream", { exact: true })).toBeVisible();

    expect(await page.evaluate(() => {
      const targets = document.querySelectorAll("header, header button, header select, section[aria-label]");
      return Array.from(targets).flatMap(element => {
        const rect = element.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) return [];
        return rect.left < -1 || rect.right > innerWidth + 1
          ? [{ label: element.getAttribute("aria-label") ?? element.textContent, right: rect.right }]
          : [];
      });
    })).toEqual([]);

    const picture = await page.screenshot({ animations: "disabled" });
    expect(picture.readUInt32BE(16)).toBe(WIDTH);
    expect(picture.readUInt32BE(20)).toBe(HEIGHT);
    await test.info().attach("readme-cockpit", { body: picture, contentType: "image/png" });

    const destination = process.env["SYNAPSE_COCKPIT_README_PICTURE"];
    if (destination) {
      const target = resolve(destination);
      writeFileSync(target, picture);
      writeFileSync(target.replace(/\.png$/u, ".json"), `${JSON.stringify({
        picture: basename(target),
        sha256: createHash("sha256").update(picture).digest("hex"),
        width: WIDTH,
        height: HEIGHT,
        colour_scheme: "dark",
        language: "EN",
        journey: "clients/cockpit/e2e/readme-picture.spec.ts",
        fleet: "clients/cockpit/e2e/demo_fleet.py",
        participants,
        tasks,
        claims,
      }, null, 2)}\n`);
    }
  } finally {
    await stop(fleet?.started);
    await stop(harness);
  }
});
