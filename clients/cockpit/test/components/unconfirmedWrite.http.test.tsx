// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — a write whose answer a real server never finishes
// @vitest-environment jsdom

import { once } from "node:events";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it } from "vitest";

import { FleetEdgeDetail } from "../../src/components/FleetConversationDetail";
import { Palette } from "../../src/components/Palette";
import { decideApproval } from "../../src/lib/operationsFeed";
import { sendOperatorResponse } from "../../src/lib/operatorActionTransport";
import { buildCommands } from "../../src/lib/palette";

// The origin that undici, the fetch of Node, reads a request path against. A browser takes it
// from the page; jsdom gives Node's fetch none. The requests themselves cross real HTTP.
const ORIGIN = Symbol.for("undici.globalOrigin.1");

const taken: unknown[] = [];
let server: Server;

/** Take each write whole, as the dashboard does, then break the connection without an answer. */
beforeEach(async () => {
  taken.length = 0;
  server = createServer((request, response) => {
    let body = "";
    request.on("data", (part: Buffer) => { body += part.toString("utf8"); });
    request.on("end", () => {
      taken.push(JSON.parse(body));
      response.destroy();
    });
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  Reflect.set(globalThis, ORIGIN, new URL(`http://127.0.0.1:${(server.address() as AddressInfo).port}`));
});

afterEach(async () => {
  cleanup();
  Reflect.deleteProperty(globalThis, ORIGIN);
  server.closeAllConnections();
  server.close();
  await once(server, "close");
});

it("says that a message the dashboard took may have been sent", async () => {
  const commands = buildCommands([], [], {
    read: true,
    message_send: true,
    task_declare: true,
    task_update: true,
    setup_plan: false,
    setup_apply: false,
    operation_stop: true,
  });
  render(<Palette open commands={commands} onClose={() => {}} onRun={() => {}} />);
  await userEvent.click(screen.getByText("operator: send a message…"));
  await userEvent.type(screen.getByLabelText("Message recipient"), "CEO");
  await userEvent.type(screen.getByLabelText("Message text"), "status");
  await userEvent.click(screen.getByText("send"));
  expect(await screen.findByText(/^unconfirmed, check before you repeat it: ./u)).toBeTruthy();
  expect(taken).toEqual([{ to: "CEO", text: "status" }]);
});

it("says that a semantic response the dashboard took may have been recorded", async () => {
  render(
    <FleetEdgeDetail
      edge={{ id: "a>b", source: "a/one", target: "b/two", messages: 1, delivered: 1, deferred: 0, failed: 0, lastTs: 1, health: "healthy" }}
      messages={[{ seq: 2, ts: 1, source: "a/one", target: "b/two", body: "hello", delivery: "delivered", responseToSeq: null, responseStatus: null, responseEvidenceScope: null }]}
      canRespond
      respond={sendOperatorResponse}
      outsideFilter={false}
      onClearFilter={() => {}}
    />,
  );
  await userEvent.click(screen.getByRole("button", { name: "send response" }));
  expect(await screen.findByText(/^unconfirmed, check before you repeat it: ./u)).toBeTruthy();
  expect(taken).toEqual([{ message_seq: 2, to: "a/one", status: "acknowledged" }]);
});

it("does not call a decision lost that the dashboard took", async () => {
  const intentSha256 = "a".repeat(64);
  const result = await decideApproval({ operationId: "op-1", intentSha256, decision: "approved", reason: "looked" });
  expect(result.kind).toBe("unconfirmed");
  expect(taken).toEqual([{ operation_id: "op-1", intent_sha256: intentSha256, decision: "approved", reason: "looked" }]);
});
