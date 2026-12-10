// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — offline TypeScript verifier for synapse.evidence-bundle.v1 (forensic)

/**
 * Pure WebCrypto offline verifier for the ``forensic`` profile of
 * ``synapse.evidence-bundle.v1``. Matches Core Python's RFC 6962 inclusion
 * proof verification, restricted RFC 8785 canonicalization (excluding
 * ``signature`` and ``anchor_refs``), withheld-stub rules, and signature-suite
 * Ed25519 verification byte-for-byte.
 */

export const FORENSIC_BUNDLE_CONTRACT = "synapse.evidence-bundle.v1";
export const FORENSIC_BUNDLE_DOMAIN = "synapse.evidence-bundle.v1";

const HEX64 = /^[0-9a-f]{64}$/;
const CONTRACT_RE = /^([a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)*)\.v([1-9][0-9]*)(?:\.(0|[1-9][0-9]*))?$/;
const URLSAFE_B64 = /^[A-Za-z0-9_-]+={0,2}$/;
const MAX_EVENT_JSON_DEPTH = 512;

const KNOWN_FIELDS = new Set([
  "contract",
  "critical",
  "profile",
  "scope",
  "level",
  "from_seq",
  "to_seq",
  "tree_size",
  "merkle_root",
  "entries",
  "signature",
  "anchor_refs",
  "cell_id",
]);

const AUTHORITATIVE_KINDS = new Set([
  "claim",
  "task_update",
  "checkpoint",
  "handoff",
  "release",
]);

const FORBIDDEN_SECRET_KEYS = new Set([
  "ed25519_seed",
  "ml_dsa_seed",
  "row_mac_key",
  "dek",
  "escrow_share",
  "private_key",
  "signing_key",
  "key_material",
]);

const utf8 = new TextEncoder();

export interface BundleTrustKey {
  readonly keyId: string;
  readonly suite: string;
  readonly publicKeyHex: string;
}

export interface BundleVerifyResult {
  readonly ok: boolean;
  readonly reason: string;
  readonly bundleDigest?: string;
  readonly entryCount?: number;
  readonly disclosedCount?: number;
  readonly stubCount?: number;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isSafeInt(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && !Object.is(value, -0);
}

function utf16Compare(a: string, b: string): number {
  const limit = Math.min(a.length, b.length);
  for (let i = 0; i < limit; i += 1) {
    const diff = a.charCodeAt(i) - b.charCodeAt(i);
    if (diff !== 0) return diff;
  }
  return a.length - b.length;
}

export function canonicalJson(value: unknown): string {
  if (value === null || typeof value === "boolean") return JSON.stringify(value);
  if (typeof value === "number") {
    if (!isSafeInt(value)) throw new Error("canonicalJson accepts only exact I-JSON integers");
    return String(value);
  }
  if (typeof value === "string") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map((item) => canonicalJson(item)).join(",")}]`;
  if (isPlainObject(value)) {
    const keys = Object.keys(value).sort(utf16Compare);
    return `{${keys.map((key) => `${JSON.stringify(key)}:${canonicalJson(value[key])}`).join(",")}}`;
  }
  throw new Error("unsupported JSON value");
}

function hexToBytes(hex: string): Uint8Array<ArrayBuffer> | null {
  if (!HEX64.test(hex) && (hex.length % 2 !== 0 || /[^0-9a-f]/.test(hex))) return null;
  const out = new Uint8Array(new ArrayBuffer(hex.length / 2));
  for (let i = 0; i < out.length; i += 1) out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  return out;
}

function bytesToHex(bytes: Uint8Array): string {
  return [...bytes].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

function concatBytes(...parts: readonly Uint8Array[]): Uint8Array<ArrayBuffer> {
  const total = parts.reduce((acc, p) => acc + p.length, 0);
  const out = new Uint8Array(new ArrayBuffer(total));
  let offset = 0;
  for (const part of parts) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}

function decodeCanonicalUrlSafeB64(text: string): Uint8Array<ArrayBuffer> | null {
  if (!text || text.length % 4 !== 0 || !URLSAFE_B64.test(text)) return null;
  const standard = text.replace(/-/g, "+").replace(/_/g, "/");
  let binary: string;
  try {
    binary = atob(standard);
  } catch {
    return null;
  }
  const bytes = new Uint8Array(new ArrayBuffer(binary.length));
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  if (btoa(binary).replace(/\+/g, "-").replace(/\//g, "_") !== text) return null;
  return bytes;
}

async function sha256Bytes(data: Uint8Array<ArrayBuffer>): Promise<Uint8Array<ArrayBuffer>> {
  const digest = await crypto.subtle.digest("SHA-256", data);
  return new Uint8Array(digest);
}

function largestPowerOfTwoBelow(size: number): number {
  let power = 1;
  while (power * 2 < size) power *= 2;
  return power;
}

function auditPathLength(index: number, size: number): number {
  if (size <= 1) return 0;
  const split = largestPowerOfTwoBelow(size);
  if (index < split) return auditPathLength(index, split) + 1;
  return auditPathLength(index - split, size - split) + 1;
}

async function rootFromPath(
  index: number,
  size: number,
  leaf: Uint8Array<ArrayBuffer>,
  path: readonly Uint8Array<ArrayBuffer>[],
): Promise<Uint8Array<ArrayBuffer>> {
  if (size === 1) return leaf;
  const split = largestPowerOfTwoBelow(size);
  const last = path[path.length - 1]!;
  const rest = path.slice(0, -1);
  const prefix = new Uint8Array([0x01]);
  if (index < split) {
    const left = await rootFromPath(index, split, leaf, rest);
    return sha256Bytes(concatBytes(prefix, left, last));
  }
  const right = await rootFromPath(index - split, size - split, leaf, rest);
  return sha256Bytes(concatBytes(prefix, last, right));
}

/** Check the Core document limit without counting delimiters inside JSON strings. */
function exceedsEventJsonDepth(text: string): boolean {
  if (text.length <= MAX_EVENT_JSON_DEPTH) return false;
  let depth = 0;
  let quoted = false;
  for (let at = 0; at < text.length; at += 1) {
    const character = text[at];
    if (character === '"') {
      quoted = !quoted;
    } else if (quoted) {
      if (character === "\\") at += 1;
    } else if (character === "[" || character === "{") {
      depth += 1;
      if (depth > MAX_EVENT_JSON_DEPTH) return true;
    } else if (character === "]" || character === "}") {
      depth = Math.max(0, depth - 1);
    }
  }
  return false;
}

function containsSecretKey(value: unknown): boolean {
  if (Array.isArray(value)) return value.some((item) => containsSecretKey(item));
  if (isPlainObject(value)) {
    for (const [k, v] of Object.entries(value)) {
      if (FORBIDDEN_SECRET_KEYS.has(k.toLowerCase()) || containsSecretKey(v)) return true;
    }
  }
  return false;
}

export function bundlePreimageBytes(doc: Record<string, unknown>): Uint8Array<ArrayBuffer> {
  const unsigned: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(doc)) {
    if (k !== "signature" && k !== "anchor_refs") unsigned[k] = v;
  }
  const encoded = utf8.encode(canonicalJson(unsigned));
  const out = new Uint8Array(new ArrayBuffer(encoded.byteLength));
  out.set(encoded);
  return out;
}

export async function bundleDigestHex(doc: Record<string, unknown>): Promise<string> {
  return bytesToHex(await sha256Bytes(bundlePreimageBytes(doc)));
}

export async function verifyForensicBundle(
  document: unknown,
  trustedKeys: ReadonlyMap<string, BundleTrustKey>,
): Promise<BundleVerifyResult> {
  if (!isPlainObject(document)) return { ok: false, reason: "waist_compatibility" };
  const contract = document["contract"];
  if (typeof contract !== "string") return { ok: false, reason: "waist_compatibility" };
  const match = CONTRACT_RE.exec(contract);
  if (!match || match[1] !== "synapse.evidence-bundle" || Number(match[2]) !== 1) {
    return { ok: false, reason: "waist_compatibility" };
  }
  if ("critical" in document) {
    const crit = document["critical"];
    if (!Array.isArray(crit)) return { ok: false, reason: "waist_compatibility" };
    const seen = new Set<string>();
    for (const item of crit) {
      if (typeof item !== "string" || !item || item !== item.trim() || seen.has(item)) {
        return { ok: false, reason: "waist_compatibility" };
      }
      seen.add(item);
      if (!KNOWN_FIELDS.has(item)) return { ok: false, reason: "waist_compatibility" };
    }
  }
  if (document["profile"] !== "forensic") return { ok: false, reason: "unsupported_profile" };
  const level = document["level"];
  if (level !== "authoritative" && level !== "full") {
    return { ok: false, reason: "waist_compatibility" };
  }
  const scope = document["scope"];
  const fromSeq = document["from_seq"];
  const toSeq = document["to_seq"];
  const treeSize = document["tree_size"];
  const merkleRoot = document["merkle_root"];
  if (
    typeof scope !== "string" ||
    !scope.trim() ||
    !isSafeInt(fromSeq) ||
    !isSafeInt(toSeq) ||
    !isSafeInt(treeSize) ||
    fromSeq < 1 ||
    toSeq < fromSeq ||
    treeSize < toSeq - fromSeq + 1 ||
    typeof merkleRoot !== "string" ||
    !HEX64.test(merkleRoot)
  ) {
    return { ok: false, reason: "invalid_header" };
  }

  if ("anchor_refs" in document && document["anchor_refs"] !== undefined) {
    const anchors = document["anchor_refs"];
    if (!Array.isArray(anchors)) return { ok: false, reason: "invalid_anchor_refs" };
    for (const ref of anchors) {
      if (
        !isPlainObject(ref) ||
        typeof ref["adapter"] !== "string" ||
        !ref["adapter"].trim() ||
        typeof ref["version"] !== "string" ||
        !ref["version"].trim() ||
        typeof ref["token"] !== "string" ||
        !ref["token"].trim()
      ) {
        return { ok: false, reason: "invalid_anchor_refs" };
      }
    }
  }

  const entries = document["entries"];
  if (!Array.isArray(entries) || entries.length !== toSeq - fromSeq + 1) {
    return { ok: false, reason: "range_gap" };
  }

  let disclosedCount = 0;
  let stubCount = 0;
  for (let offset = 0; offset < entries.length; offset += 1) {
    const entry = entries[offset];
    const expectedSeq = fromSeq + offset;
    if (!isPlainObject(entry)) return { ok: false, reason: "invalid_entry" };
    if (!isSafeInt(entry["seq"]) || entry["seq"] !== expectedSeq) {
      return { ok: false, reason: "range_gap" };
    }
    const kind = entry["kind"];
    const stub = entry["stub"];
    const leafHex = entry["leaf_hash"];
    if (
      typeof kind !== "string" ||
      !kind.trim() ||
      !isSafeInt(entry["ts_ms"]) ||
      typeof stub !== "boolean" ||
      typeof leafHex !== "string" ||
      !HEX64.test(leafHex)
    ) {
      return { ok: false, reason: "invalid_entry" };
    }
    if (stub) {
      if (level === "full" || AUTHORITATIVE_KINDS.has(kind)) {
        return { ok: false, reason: "forbidden_stub" };
      }
      if ("event_json" in entry) return { ok: false, reason: "invalid_entry" };
      stubCount += 1;
    } else {
      const eventJson = entry["event_json"];
      if (typeof eventJson !== "string" || !eventJson) return { ok: false, reason: "invalid_entry" };
      if (exceedsEventJsonDepth(eventJson)) return { ok: false, reason: "invalid_entry" };
      let parsed: unknown;
      try {
        parsed = JSON.parse(eventJson);
      } catch {
        return { ok: false, reason: "invalid_entry" };
      }
      if (
        !isPlainObject(parsed) ||
        parsed["seq"] !== expectedSeq ||
        parsed["kind"] !== kind ||
        !isPlainObject(parsed["payload"])
      ) {
        return { ok: false, reason: "invalid_entry" };
      }
      if (containsSecretKey(parsed["payload"])) {
        return { ok: false, reason: "secret_material_present" };
      }
      const evBytes = utf8.encode(eventJson);
      const leafPre = new Uint8Array(new ArrayBuffer(1 + evBytes.byteLength));
      leafPre[0] = 0x00;
      leafPre.set(evBytes, 1);
      const recomputed = bytesToHex(await sha256Bytes(leafPre));
      if (recomputed !== leafHex) return { ok: false, reason: "leaf_hash_mismatch" };
      disclosedCount += 1;
    }

    const proof = entry["proof"];
    if (!isPlainObject(proof)) return { ok: false, reason: "invalid_inclusion_proof" };
    const idx = proof["index"];
    const pSize = proof["tree_size"];
    const rawPath = proof["path"];
    if (
      !isSafeInt(idx) ||
      !isSafeInt(pSize) ||
      pSize !== treeSize ||
      idx < 0 ||
      idx >= pSize ||
      !Array.isArray(rawPath) ||
      rawPath.length !== auditPathLength(idx, pSize)
    ) {
      return { ok: false, reason: "invalid_inclusion_proof" };
    }
    const pathBytes: Uint8Array<ArrayBuffer>[] = [];
    for (const node of rawPath) {
      if (typeof node !== "string" || !HEX64.test(node)) {
        return { ok: false, reason: "invalid_inclusion_proof" };
      }
      // A 64-hex node always decodes, as the leaf hash below does.
      pathBytes.push(hexToBytes(node)!);
    }
    const leafBytes = hexToBytes(leafHex)!;
    const computedRoot = bytesToHex(await rootFromPath(idx, pSize, leafBytes, pathBytes));
    if (computedRoot !== merkleRoot) return { ok: false, reason: "invalid_inclusion_proof" };
  }

  let preimage: Uint8Array<ArrayBuffer>;
  try {
    preimage = bundlePreimageBytes(document);
  } catch {
    return { ok: false, reason: "invalid_json" };
  }

  const sigObj = document["signature"];
  if (!isPlainObject(sigObj)) return { ok: false, reason: "invalid_signature" };
  const suite = sigObj["suite"];
  const keyId = sigObj["key_id"];
  const sigText = sigObj["value"];
  if (typeof suite !== "string" || typeof keyId !== "string" || typeof sigText !== "string") {
    return { ok: false, reason: "invalid_signature" };
  }
  if (suite !== "ed25519") return { ok: false, reason: "unknown_signature_suite" };
  const trusted = trustedKeys.get(keyId);
  if (!trusted || trusted.suite !== suite) return { ok: false, reason: "untrusted_key" };
  const sigBytes = decodeCanonicalUrlSafeB64(sigText);
  const pubBytes = hexToBytes(trusted.publicKeyHex);
  if (!sigBytes || sigBytes.byteLength !== 64 || !pubBytes || pubBytes.byteLength !== 32) {
    return { ok: false, reason: "invalid_signature" };
  }

  const domainBytes = utf8.encode(FORENSIC_BUNDLE_DOMAIN);
  const signedPayload = concatBytes(domainBytes, new Uint8Array([0x00]), preimage);
  const cryptoKey = await crypto.subtle.importKey("raw", pubBytes, { name: "Ed25519" }, false, [
    "verify",
  ]);
  const valid = await crypto.subtle.verify("Ed25519", cryptoKey, sigBytes, signedPayload);
  if (!valid) return { ok: false, reason: "invalid_signature" };

  return {
    ok: true,
    reason: "verified",
    bundleDigest: bytesToHex(await sha256Bytes(preimage)),
    entryCount: disclosedCount + stubCount,
    disclosedCount,
    stubCount,
  };
}
