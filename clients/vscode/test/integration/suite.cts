// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — real token-gated hub Extension Development Host acceptance

import { strict as assert } from "node:assert";
import { createHash } from "node:crypto";
import { realpathSync } from "node:fs";
import * as vscode from "vscode";
import {
  acceptCoordinationEvidence,
  type SynapseExtensionApi,
} from "./evidenceAcceptance.cjs";
import { HANG_GUARD_MS, onThisHost } from "./hostTime.cjs";

interface ClaimRecord {
  task_id?: string;
  owner?: string;
  worktree?: string;
  paths?: string[];
}

interface HubFrame {
  type?: string;
  online_agents?: string[];
  snapshot?: {
    active_claims?: ClaimRecord[];
  };
}

const EXTENSION_ID = "anulum.synapse-channel-vscode";
let probeSequence = 0;

function requiredEnvironment(name: string): string {
  const value = process.env[name];
  if (value === undefined || value.length === 0) {
    throw new Error(`Missing integration environment variable ${name}.`);
  }
  return value;
}

function delay(milliseconds: number): Promise<void> {
  return new Promise((resolveDelay) => setTimeout(resolveDelay, milliseconds));
}

async function queryHub(uri: string, token: string, request: string, response: string): Promise<HubFrame> {
  const sender = `vscode-integration-probe-${probeSequence += 1}`;
  const socket = new WebSocket(uri);
  return await new Promise<HubFrame>((resolveFrame, reject) => {
    let settled = false;
    let requested = false;
    const timer = setTimeout(() => {
      settled = true;
      socket.close();
      reject(new Error(`Timed out waiting for ${response}.`));
    }, HANG_GUARD_MS);
    const finish = (frame: HubFrame): void => {
      settled = true;
      clearTimeout(timer);
      socket.close();
      resolveFrame(frame);
    };
    socket.addEventListener("open", () => {
      socket.send(JSON.stringify({
        type: "heartbeat",
        sender,
        target: "System",
        payload: "online",
        token,
      }));
    });
    socket.addEventListener("message", (event: MessageEvent) => {
      let frame: HubFrame;
      try {
        frame = JSON.parse(String(event.data)) as HubFrame;
      } catch {
        return;
      }
      if (frame.type === "welcome" && !requested) {
        requested = true;
        socket.send(JSON.stringify({ type: request, sender }));
      } else if (frame.type === response) {
        finish(frame);
      }
    });
    socket.addEventListener("close", () => {
      if (!settled) {
        clearTimeout(timer);
        reject(new Error(`Hub closed before ${response}.`));
      }
    });
    socket.addEventListener("error", () => {
      if (!settled) {
        clearTimeout(timer);
        reject(new Error(`Hub connection failed before ${response}.`));
      }
    });
  });
}

async function waitForRoster(
  uri: string,
  token: string,
  identity: string,
  expectedPresent: boolean,
): Promise<void> {
  const deadline = Date.now() + HANG_GUARD_MS;
  do {
    const frame = await queryHub(uri, token, "who_request", "who_snapshot");
    const present = frame.online_agents?.includes(identity) ?? false;
    if (present === expectedPresent) {
      return;
    }
    await delay(150);
  } while (Date.now() < deadline);
  throw new Error(`Identity ${identity} did not become ${expectedPresent ? "present" : "absent"}.`);
}

async function waitForClaim(
  uri: string,
  token: string,
  taskId: string,
): Promise<ClaimRecord> {
  const deadline = Date.now() + HANG_GUARD_MS;
  do {
    const frame = await queryHub(uri, token, "state_request", "state_snapshot");
    const claim = frame.snapshot?.active_claims?.find((candidate) => candidate.task_id === taskId);
    if (claim !== undefined) {
      return claim;
    }
    await delay(150);
  } while (Date.now() < deadline);
  throw new Error(`Claim ${taskId} did not appear in the real hub state.`);
}

async function waitForClaimAbsent(uri: string, token: string, taskId: string): Promise<void> {
  const deadline = Date.now() + HANG_GUARD_MS;
  do {
    const frame = await queryHub(uri, token, "state_request", "state_snapshot");
    const claim = frame.snapshot?.active_claims?.find((candidate) => candidate.task_id === taskId);
    if (claim === undefined) {
      return;
    }
    await delay(150);
  } while (Date.now() < deadline);
  throw new Error(`Claim ${taskId} did not leave the real hub state.`);
}

async function waitForConnectionFailure(api: SynapseExtensionApi): Promise<void> {
  const deadline = Date.now() + HANG_GUARD_MS;
  do {
    if (api.evidenceSnapshot().some(
      (item) => item.id === "connection" && item.severity === "critical",
    )) {
      return;
    }
    await delay(100);
  } while (Date.now() < deadline);
  throw new Error("Editor evidence did not expose the fail-closed connection state.");
}

function exactTaskId(identity: string, worktree: string, path: string): string {
  const digest = createHash("sha256")
    .update(worktree)
    .update("\0")
    .update(path)
    .digest("hex")
    .slice(0, 16);
  return `vscode/${identity}/${digest}`;
}

export async function run(): Promise<void> {
  const uri = requiredEnvironment("SYNAPSE_VSCODE_TEST_URI");
  const token = requiredEnvironment("SYNAPSE_VSCODE_TEST_TOKEN");
  const secondUri = requiredEnvironment("SYNAPSE_VSCODE_TEST_URI_2");
  const secondToken = requiredEnvironment("SYNAPSE_VSCODE_TEST_TOKEN_2");
  const folders = vscode.workspace.workspaceFolders;
  const folder = folders?.[0];
  const duplicateFolder = folders?.[1];
  assert.ok(folder, "The integration workspace must be open.");
  assert.ok(duplicateFolder, "The integration workspace must expose two canonical roots.");
  const identity = `${folder.name}/vscode`;
  const worktree = realpathSync.native(folder.uri.fsPath);
  const taskId = exactTaskId(identity, worktree, "sample.txt");
  const secondTaskId = exactTaskId(identity, worktree, "second.txt");
  const duplicateWorktree = realpathSync.native(duplicateFolder.uri.fsPath);
  const duplicateTaskId = exactTaskId(identity, duplicateWorktree, "sample.txt");
  assert.notEqual(taskId, duplicateTaskId);
  const extension = vscode.extensions.getExtension(EXTENSION_ID);
  assert.ok(extension, `Extension ${EXTENSION_ID} was not loaded.`);

  const configuration = vscode.workspace.getConfiguration("synapse");
  await configuration.update("hubUri", uri, vscode.ConfigurationTarget.Global);
  const api = await extension.activate() as SynapseExtensionApi;
  assert.equal(api.apiVersion, 1);
  try {
    await vscode.commands.executeCommand("synapse.setHubToken", "incorrect-integration-token");
    await delay(onThisHost(400));
    await waitForRoster(uri, token, identity, false);
    await waitForConnectionFailure(api);

    await vscode.commands.executeCommand("synapse.setHubToken", token);
    await waitForRoster(uri, token, identity, true);
    assert.equal(configuration.get<string>("token"), undefined);
    assert.equal(configuration.get<string>("hubToken"), undefined);

    await acceptCoordinationEvidence(uri, token, api);

    const document = await vscode.workspace.openTextDocument(
      vscode.Uri.joinPath(folder.uri, "sample.txt"),
    );
    await vscode.window.showTextDocument(document);
    await vscode.commands.executeCommand("synapse.claimFile");
    const claim = await waitForClaim(uri, token, taskId);
    assert.equal(claim.owner, identity);
    assert.equal(claim.worktree, worktree);
    assert.deepEqual(claim.paths, ["sample.txt"]);

    const secondDocument = await vscode.workspace.openTextDocument(
      vscode.Uri.joinPath(folder.uri, "second.txt"),
    );
    await vscode.window.showTextDocument(secondDocument);
    await vscode.commands.executeCommand("synapse.claimFile");
    const secondClaim = await waitForClaim(uri, token, secondTaskId);
    assert.equal(secondClaim.worktree, worktree);
    assert.deepEqual(secondClaim.paths, ["second.txt"]);
    await vscode.commands.executeCommand("synapse.releaseFile");
    await waitForClaimAbsent(uri, token, secondTaskId);
    await waitForClaim(uri, token, taskId);

    const duplicateDocument = await vscode.workspace.openTextDocument(
      vscode.Uri.joinPath(duplicateFolder.uri, "sample.txt"),
    );
    await vscode.window.showTextDocument(duplicateDocument);
    await vscode.commands.executeCommand("synapse.claimFile");
    const duplicateClaim = await waitForClaim(uri, token, duplicateTaskId);
    assert.equal(duplicateClaim.worktree, duplicateWorktree);
    assert.deepEqual(duplicateClaim.paths, ["sample.txt"]);
    await waitForClaim(uri, token, taskId);
    await vscode.commands.executeCommand("synapse.releaseFile");
    await waitForClaimAbsent(uri, token, duplicateTaskId);
    await waitForClaim(uri, token, taskId);

    await vscode.window.showTextDocument(document);
    await vscode.commands.executeCommand("synapse.releaseFile");
    await waitForClaimAbsent(uri, token, taskId);

    await configuration.update("hubUri", secondUri, vscode.ConfigurationTarget.Global);
    await waitForRoster(uri, token, identity, false);
    await waitForRoster(secondUri, secondToken, identity, false);
    await vscode.commands.executeCommand("synapse.setHubToken", secondToken);
    await waitForRoster(secondUri, secondToken, identity, true);

    await configuration.update("hubUri", uri, vscode.ConfigurationTarget.Global);
    await waitForRoster(secondUri, secondToken, identity, false);
    await waitForRoster(uri, token, identity, true);

    await configuration.update("hubUri", secondUri, vscode.ConfigurationTarget.Global);
    await waitForRoster(secondUri, secondToken, identity, true);
    const replacementIdentity = `${folder.name}/vscode-secondary`;
    await configuration.update("identity", replacementIdentity, vscode.ConfigurationTarget.Global);
    await waitForRoster(secondUri, secondToken, identity, false);
    await waitForRoster(secondUri, secondToken, replacementIdentity, true);

    await vscode.commands.executeCommand("synapse.clearHubToken");
    await waitForRoster(secondUri, secondToken, replacementIdentity, false);
    await configuration.update("identity", undefined, vscode.ConfigurationTarget.Global);
    await configuration.update("hubUri", uri, vscode.ConfigurationTarget.Global);
    await waitForRoster(uri, token, identity, true);
    await vscode.commands.executeCommand("synapse.clearHubToken");
    await waitForRoster(uri, token, identity, false);
    console.log("SYNAPSE_VSCODE_MULTI_HUB_SECURE_HOST_ACCEPTANCE_PASS");
  } finally {
    await vscode.commands.executeCommand("synapse.clearHubToken");
    await configuration.update("identity", undefined, vscode.ConfigurationTarget.Global);
    await configuration.update("hubUri", undefined, vscode.ConfigurationTarget.Global);
  }
}
