// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — cockpit reader for a signed planning event

// The cockpit does not trust precomputed vector bytes. It canonicalises the
// document it was given, checks the author's Ed25519 signature over that
// canonical form, and refuses a broken prev chain or a derived state that
// names no derivation. Nothing in the production bundle imports this module.

const DOMAIN = "synapse.planning-event.v1";

export class PlanningEventRefusal extends Error {
  constructor(message: string) {
    super(message);
    this.name = "PlanningEventRefusal";
  }
}

/** Canonical JSON for the planning-event profile: sorted keys, integers only. */
export function canonicalJson(value: unknown): string {
  if (value === null) {
    return "null";
  }
  if (typeof value === "string") {
    return JSON.stringify(value);
  }
  if (typeof value === "number") {
    if (!Number.isInteger(value)) {
      throw new PlanningEventRefusal("canonical JSON allows integers only");
    }
    return String(value);
  }
  if (Array.isArray(value)) {
    return `[${value.map((item: unknown) => canonicalJson(item)).join(",")}]`;
  }
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    const keys = Object.keys(record).sort();
    const fields = keys.map((key) => `${JSON.stringify(key)}:${canonicalJson(record[key])}`);
    return `{${fields.join(",")}}`;
  }
  throw new PlanningEventRefusal("canonical JSON allows JSON values only");
}

/** The document a signature covers: every field except `signature`. */
export function unsignedDocument(document: Record<string, unknown>): Record<string, unknown> {
  const copy: Record<string, unknown> = {};
  for (const key of Object.keys(document)) {
    if (key !== "signature") {
      copy[key] = document[key];
    }
  }
  return copy;
}

function plainObject(value: unknown): Record<string, unknown> | null {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  return value as Record<string, unknown>;
}

function signatureText(document: Record<string, unknown>): string {
  const raw = plainObject(document.signature);
  if (raw === null) {
    throw new PlanningEventRefusal("unsigned event");
  }
  const suite = raw.suite;
  const signature = raw.signature;
  if (suite !== "ed25519" || typeof signature !== "string") {
    throw new PlanningEventRefusal(suite === "ed25519" ? "unsigned event" : "unknown author key");
  }
  return signature;
}

function decodeBase64Url(text: string): Uint8Array {
  const padded = text.length % 4 === 0 ? text : text + "=".repeat(4 - (text.length % 4));
  const standard = padded.replaceAll("-", "+").replaceAll("_", "/");
  const binary = atob(standard);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return bytes;
}

function preimage(signed: string): Uint8Array {
  const domain = new TextEncoder().encode(DOMAIN);
  const message = new TextEncoder().encode(signed);
  const bytes = new Uint8Array(domain.length + 1 + message.length);
  bytes.set(domain, 0);
  bytes[domain.length] = 0;
  bytes.set(message, domain.length + 1);
  return bytes;
}

async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", bytes.slice());
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function signatureHolds(publicKey: Uint8Array, signature: Uint8Array, message: Uint8Array): Promise<boolean> {
  const key = await crypto.subtle.importKey("raw", publicKey.slice(), "Ed25519", false, ["verify"]);
  return crypto.subtle.verify("Ed25519", key, signature.slice(), message.slice());
}

function hasDerivation(body: unknown): boolean {
  const record = plainObject(body);
  if (record === null) {
    return false;
  }
  return plainObject(record.derivation) !== null;
}

/**
 * Accept one stored planning event.
 *
 * `previous` is the full previous stored document, signature included, or
 * null when this event starts an item. `publicKey` is the author's raw
 * 32-byte Ed25519 key.
 */
export async function readPlanningEvent(
  document: unknown,
  previous: unknown,
  publicKey: Uint8Array,
): Promise<void> {
  const event = plainObject(document);
  if (event === null) {
    throw new PlanningEventRefusal("event must be an object");
  }
  const encoded = signatureText(event);
  let signature: Uint8Array;
  try {
    signature = decodeBase64Url(encoded);
  } catch {
    throw new PlanningEventRefusal("unsigned event");
  }
  if (signature.length !== 64) {
    throw new PlanningEventRefusal("unsigned event");
  }
  const signed = canonicalJson(unsignedDocument(event));
  const holds = await signatureHolds(publicKey, signature, preimage(signed));
  if (!holds) {
    throw new PlanningEventRefusal("signature does not verify");
  }
  if (event.kind === "state_derived" && !hasDerivation(event.body)) {
    throw new PlanningEventRefusal("state without a derivation");
  }
  if (previous === null || previous === undefined) {
    if (event.prev !== null) {
      throw new PlanningEventRefusal("broken prev");
    }
    return;
  }
  const prior = plainObject(previous);
  if (prior === null) {
    throw new PlanningEventRefusal("broken prev");
  }
  const expected = await sha256Hex(new TextEncoder().encode(canonicalJson(prior)));
  if (event.prev !== expected) {
    throw new PlanningEventRefusal("broken prev");
  }
}
