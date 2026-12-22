// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE CHANNEL — real allowance dashboard process for client integration tests

import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { randomUUID } from "node:crypto";
import { chmodSync, existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { DASHBOARD_START_HANG_GUARD_MS, waitForDashboardUrl } from "./components/dashboardStartup";
import { HANG_GUARD_MS } from "./hostTime";

export interface AllowanceDashboard {
  readonly base: string;
  readonly token: string;
  readonly viewer: string;
  readonly store: string;
  restoreLedger(): void;
  breakLedger(): void;
  emptyLedger(): void;
  stop(): Promise<void>;
}

/** Start the production Python server with actual owner-local ledger observations and role files. */
export async function startAllowanceDashboard(cockpitDist?: string): Promise<AllowanceDashboard> {
  const directory = mkdtempSync(join(tmpdir(), "allowance-dashboard-"));
  const token = "disposable-allowance-owner-" + randomUUID();
  const viewer = "disposable-allowance-viewer-" + randomUUID();
  const staticRoot = join(directory, "static");
  mkdirSync(staticRoot, { mode: 0o700 });
  writeFileSync(join(staticRoot, "index.html"), "<!doctype html><html><body>Test assets</body></html>");
  writeFileSync(join(staticRoot, "oversized.js"), "/*" + "x".repeat(1048576) + "*/");
  const store = join(directory, "private", "ledger.sqlite3");
  const localPython = "../../.venv/bin/python";
  const python = process.env["SYNAPSE_COCKPIT_E2E_PYTHON"] ??
    (existsSync(localPython) ? localPython : "python");
  const program = `
import json, sys
from datetime import UTC, datetime
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from _allowance_fixtures import seed_dashboard_allowances
from synapse_channel.dashboard import start_dashboard_server
root = Path(sys.argv[2])
store = root / "private" / "ledger.sqlite3"
seed_dashboard_allowances(store, now=datetime.now(UTC))
principals = []
for role, token in [("operator", sys.argv[3]), ("viewer", sys.argv[4])]:
    credential = root / (role + ".token")
    credential.write_text(token)
    credential.chmod(0o600)
    entry = {"id": role, "role": role, "token_file": credential.name}
    if role == "operator":
        entry["operator_name"] = "operator:allowance-client-test"
    principals.append(entry)
policy = root / "access.json"
policy.write_text(json.dumps({"version": 1, "principals": principals}))
policy.chmod(0o600)
server = start_dashboard_server(
    host="127.0.0.1", port=0, uri="ws://127.0.0.1:1", name="allowance-client-test",
    token=None, ready_timeout=0.05, response_timeout=0.05, refresh_seconds=2,
    allow_non_loopback=False, dashboard_access_file=policy, operator=True,
    allowances_store=store, cockpit_dist=Path(sys.argv[5]),
)
print(server.url("/"), flush=True)
try:
    sys.stdin.read()
finally:
    server.close()
`;
  const child: ChildProcessWithoutNullStreams = spawn(
    python, ["-u", "-c", program, resolve("../../tests"), directory, token, viewer, cockpitDist ?? staticRoot],
  );
  let diagnostics = "";
  child.stderr.on("data", (chunk: Buffer) => {
    diagnostics = (diagnostics + chunk.toString()).slice(-8192);
  });
  let stopped = false;
  const stop = async (): Promise<void> => {
    if (stopped) return;
    stopped = true;
    if (child.exitCode === null && child.signalCode === null) {
      const exited = new Promise<void>((done) => child.once("exit", () => done()));
      child.stdin.end();
      const timer = setTimeout(() => child.kill("SIGKILL"), HANG_GUARD_MS);
      await exited; clearTimeout(timer);
    }
    rmSync(directory, { recursive: true, force: true });
  };
  try {
    const base = await waitForDashboardUrl(child, () => diagnostics);
    const original = readFileSync(store);
    return {
      base, token, viewer, store,
      restoreLedger: () => { writeFileSync(store, original); chmodSync(store, 0o600); },
      breakLedger: () => { writeFileSync(store, "private foreign database"); chmodSync(store, 0o600); },
      emptyLedger: () => rmSync(store),
      stop,
    };
  } catch (error) {
    await stop();
    throw error;
  }
}

export { DASHBOARD_START_HANG_GUARD_MS };
