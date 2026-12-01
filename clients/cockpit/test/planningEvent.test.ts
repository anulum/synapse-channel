// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — cockpit checks of the frozen planning-event vectors

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import {
  PlanningEventRefusal,
  canonicalJson,
  readPlanningEvent,
  unsignedDocument,
} from "../src/lib/planningEvent";

interface VectorEvent {
  readonly document: Record<string, unknown>;
  readonly canonical_signed_hex: string;
  readonly canonical_full_hex: string;
  readonly preimage_hex: string;
  readonly digest: string;
}

interface NegativeEvent {
  readonly name: string;
  readonly document: Record<string, unknown>;
}

interface Fixture {
  readonly contract: string;
  readonly public_key_b64: string;
  readonly events: readonly VectorEvent[];
  readonly negatives: readonly NegativeEvent[];
}

const fixture = JSON.parse(
  readFileSync(
    join(
      dirname(fileURLToPath(import.meta.url)),
      "../../../tests/fixtures/waist/planning_event_v1_vectors.json",
    ),
    "utf8",
  ),
) as Fixture;

const publicKey = Uint8Array.from(atob(fixture.public_key_b64), (char) => char.charCodeAt(0));

function hex(bytes: Uint8Array): string {
  return [...bytes].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

function preimageHex(signed: string): string {
  const domain = new TextEncoder().encode("synapse.planning-event.v1");
  const message = new TextEncoder().encode(signed);
  const bytes = new Uint8Array(domain.length + 1 + message.length);
  bytes.set(domain, 0);
  bytes[domain.length] = 0;
  bytes.set(message, domain.length + 1);
  return hex(bytes);
}

async function refusal(document: unknown, previous: unknown): Promise<string> {
  try {
    await readPlanningEvent(document, previous, publicKey);
  } catch (error) {
    if (error instanceof PlanningEventRefusal) {
      return error.message;
    }
    throw error;
  }
  return "";
}

describe("planning event vectors", () => {
  it("canonicalises each stored document and accepts the signed chain", async () => {
    expect(fixture.contract).toBe("synapse.planning-event.v1");
    let previous: Record<string, unknown> | null = null;
    for (const entry of fixture.events) {
      const signed = canonicalJson(unsignedDocument(entry.document));
      const full = canonicalJson(entry.document);
      expect(hex(new TextEncoder().encode(signed))).toBe(entry.canonical_signed_hex);
      expect(hex(new TextEncoder().encode(full))).toBe(entry.canonical_full_hex);
      expect(preimageHex(signed)).toBe(entry.preimage_hex);
      const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(full));
      expect(hex(new Uint8Array(digest))).toBe(entry.digest);
      await readPlanningEvent(entry.document, previous, publicKey);
      previous = entry.document;
    }
  });

  it("refuses an unsigned event, a broken prev, and a state without a derivation", async () => {
    const named = new Map(fixture.negatives.map((item) => [item.name, item.document]));
    const created = fixture.events[0]?.document;
    expect(created).toBeDefined();
    expect(await refusal(named.get("unsigned"), null)).toBe("unsigned event");
    expect(await refusal(named.get("broken_prev"), created)).toBe("broken prev");
    expect(await refusal(named.get("underived"), created)).toBe("state without a derivation");
  });

  it("refuses a non-object, a bad signature, and a chain with no previous event", async () => {
    expect(await refusal([], null)).toBe("event must be an object");
    const created = fixture.events[0]?.document;
    const derived = fixture.events[1]?.document;
    expect(created).toBeDefined();
    expect(derived).toBeDefined();
    if (created === undefined || derived === undefined) {
      return;
    }
    expect(await refusal(derived, null)).toBe("broken prev");
    expect(await refusal(derived, [])).toBe("broken prev");

    const signature = created.signature;
    expect(signature).toMatchObject({ suite: "ed25519" });
    const recorded = signature as { suite: string; key_id: string; signature: string };
    expect(await refusal({ ...created, signature: { ...recorded, suite: "other" } }, null)).toBe(
      "unknown author key",
    );
    expect(
      await refusal({ ...created, signature: { ...recorded, signature: "!!!!" } }, null),
    ).toBe("unsigned event");
    expect(await refusal({ ...created, signature: { ...recorded, signature: "YQ" } }, null)).toBe(
      "unsigned event",
    );
    const chars = recorded.signature.split("");
    const first = chars[0] === "A" ? "B" : "A";
    chars[0] = first;
    expect(
      await refusal({ ...created, signature: { ...recorded, signature: chars.join("") } }, null),
    ).toBe("signature does not verify");

    expect(() => canonicalJson(1.5)).toThrow(PlanningEventRefusal);
    expect(() => canonicalJson(true)).toThrow(PlanningEventRefusal);
    expect(canonicalJson({ z: 1, a: null })).toBe('{"a":null,"z":1}');
  });

  it("refuses a non-text ed25519 signature and a derived state whose body is not an object", async () => {
    const created = fixture.events[0]?.document;
    expect(created).toBeDefined();
    if (created === undefined) {
      return;
    }
    const recorded = created.signature as { suite: string; key_id: string; signature: string };
    expect(await refusal({ ...created, signature: { ...recorded, signature: 7 } }, null)).toBe(
      "unsigned event",
    );

    const pair = (await crypto.subtle.generateKey("Ed25519", true, ["sign", "verify"])) as CryptoKeyPair;
    const raw = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
    async function signed(document: Record<string, unknown>): Promise<Record<string, unknown>> {
      const message = canonicalJson(unsignedDocument(document));
      const bytes = Uint8Array.from(
        preimageHex(message).match(/../gu) ?? [],
        (pairHex) => Number.parseInt(pairHex, 16),
      );
      const signature = new Uint8Array(await crypto.subtle.sign("Ed25519", pair.privateKey, bytes));
      const text = btoa(String.fromCharCode(...signature)).replaceAll("+", "-").replaceAll("/", "_");
      return { ...document, signature: { suite: "ed25519", key_id: "test", signature: text.replace(/=+$/u, "") } };
    }
    for (const body of [null, 3, "text", ["derivation"]]) {
      const document = await signed({ kind: "state_derived", prev: null, body });
      await expect(readPlanningEvent(document, null, raw)).rejects.toThrow("state without a derivation");
    }
    const accepted = await signed({ kind: "state_derived", prev: null, body: { derivation: {} } });
    await expect(readPlanningEvent(accepted, null, raw)).resolves.toBeUndefined();
  });
});
