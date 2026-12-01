// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — TypeScript verifier for synapse.approval.v1 and policy generations

/**
 * Pure WebCrypto verifier for ``synapse.approval.v1`` envelopes, WebAuthn
 * approval challenges, M-of-N distinct key/identity sets, and
 * ``synapse.policy-generation.v1`` announcements.
 */

export const APPROVAL_DOMAIN = "synapse.approval.v1";
export const POLICY_GENERATION_DOMAIN = "synapse.policy-generation.v1";
export const WEBAUTHN_CHALLENGE_PREFIX = "synapse.approval.webauthn-challenge.v1\0";

const HEX64 = /^[0-9a-f]{64}$/;
const HEX32 = /^[0-9a-f]{32}$/;
const CONTRACT_RE = /^([a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)*)\.v([1-9][0-9]*)(?:\.(0|[1-9][0-9]*))?$/;
const URLSAFE_B64 = /^[A-Za-z0-9_-]+={0,2}$/;

const APPROVAL_KNOWN_FIELDS = new Set([
  "contract",
  "critical",
  "approver",
  "subject_digest",
  "decision",
  "nonce",
  "issued_at",
  "expires_at",
  "suite",
  "signature",
]);

const POLICY_KNOWN_FIELDS = new Set([
  "contract",
  "critical",
  "rule_generation",
  "rule_set_digest",
  "issued_at",
  "suite",
  "key_id",
  "signature",
]);

const utf8 = new TextEncoder();

export interface ApprovalTrustKey {
  readonly keyId: string;
  readonly suite: "ed25519" | "ed25519+ml-dsa-65/v1";
  readonly publicKeyHex: string;
  readonly subjects?: readonly string[];
  readonly revoked?: boolean;
}

export interface ApprovalVerifyResult {
  readonly ok: boolean;
  /** Core's refusal reason; a compatibility refusal uses the document's own invalid reason, as Core does. */
  readonly reason: string;
  /** For a compatibility refusal, which check failed (``invalid_contract``, ``invalid_critical``, ``unsupported_critical:<field>``). */
  readonly detail?: string;
  readonly subject?: string;
  readonly keyId?: string;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isSafeNonNegInt(value: unknown): value is number {
  return (
    typeof value === "number" &&
    Number.isSafeInteger(value) &&
    value >= 0 &&
    !Object.is(value, -0)
  );
}

function utf16Compare(a: string, b: string): number {
  const limit = Math.min(a.length, b.length);
  for (let i = 0; i < limit; i += 1) {
    const diff = a.charCodeAt(i) - b.charCodeAt(i);
    if (diff !== 0) return diff;
  }
  return a.length - b.length;
}

/** Restricted RFC 8785 canonical JSON serializer matching Core's aef_canonical. */
export function canonicalJson(value: unknown): string {
  if (value === null || typeof value === "boolean") return JSON.stringify(value);
  if (typeof value === "number") {
    if (!Number.isSafeInteger(value) || Object.is(value, -0)) {
      throw new Error("canonicalJson accepts only exact I-JSON integers");
    }
    return String(value);
  }
  if (typeof value === "string") return JSON.stringify(value);
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalJson(item)).join(",")}]`;
  }
  if (isPlainObject(value)) {
    const keys = Object.keys(value).sort(utf16Compare);
    const pairs = keys.map((key) => `${JSON.stringify(key)}:${canonicalJson(value[key])}`);
    return `{${pairs.join(",")}}`;
  }
  throw new Error("unsupported JSON value");
}

/** Decode canonical padded URL-safe base64 strictly (rejecting standard alphabet, unpadded, or non-zero trailing bits). */
export function decodeCanonicalUrlSafeB64(text: string): Uint8Array<ArrayBuffer> | null {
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
  const reencoded = btoa(binary).replace(/\+/g, "-").replace(/\//g, "_");
  if (reencoded !== text) return null;
  return bytes;
}

export function hexToBytes(hex: string): Uint8Array<ArrayBuffer> | null {
  if (hex.length % 2 !== 0 || /[^0-9a-f]/.test(hex)) return null;
  const out = new Uint8Array(new ArrayBuffer(hex.length / 2));
  for (let i = 0; i < out.length; i += 1) out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  return out;
}

export function bytesToHex(bytes: Uint8Array): string {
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

function checkContractAndCritical(
  doc: Record<string, unknown>,
  expectedName: string,
  expectedMajor: number,
  knownFields: ReadonlySet<string>,
): string | null {
  const contract = doc["contract"];
  if (typeof contract !== "string") return "invalid_contract";
  const match = CONTRACT_RE.exec(contract);
  if (!match || match[1] !== expectedName || Number(match[2]) !== expectedMajor) {
    return "invalid_contract";
  }
  if ("critical" in doc) {
    const critical = doc["critical"];
    if (!Array.isArray(critical)) return "invalid_critical";
    const seen = new Set<string>();
    for (const entry of critical) {
      if (typeof entry !== "string" || !entry || entry !== entry.trim() || seen.has(entry)) {
        return "invalid_critical";
      }
      seen.add(entry);
      if (!knownFields.has(entry)) return `unsupported_critical:${entry}`;
    }
  }
  return null;
}

async function verifyEd25519(
  publicKeyHex: string,
  domain: string,
  message: Uint8Array,
  signature: Uint8Array<ArrayBuffer>,
): Promise<boolean> {
  const pubBytes = hexToBytes(publicKeyHex);
  if (!pubBytes || pubBytes.length !== 32 || signature.length !== 64) return false;
  const preimage = concatBytes(utf8.encode(domain), Uint8Array.of(0x00), message);
  const key = await crypto.subtle.importKey("raw", pubBytes, { name: "Ed25519" }, false, [
    "verify",
  ]);
  return crypto.subtle.verify({ name: "Ed25519" }, key, signature, preimage);
}

/** Compute the WebAuthn challenge digest matching Core's ``webauthn_approval_challenge``. */
export async function webauthnApprovalChallengeHex(
  subjectDigest: string,
  decision: "approve" | "reject",
  nonce: string,
  expiresAt: number,
): Promise<string> {
  const payload = canonicalJson({
    subject_digest: subjectDigest,
    decision,
    nonce,
    expires_at: expiresAt,
  });
  const preimage = concatBytes(utf8.encode(WEBAUTHN_CHALLENGE_PREFIX), utf8.encode(payload));
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", preimage));
  return bytesToHex(digest);
}

/** Verify one Ed25519 ``synapse.approval.v1`` envelope. */
export async function verifyApprovalV1(
  doc: unknown,
  opts: {
    readonly expectedSubjectDigest: string;
    readonly trustKeys: ReadonlyMap<string, ApprovalTrustKey>;
    readonly nowMs: number;
    readonly requiredDecision?: "approve" | "reject";
  },
): Promise<ApprovalVerifyResult> {
  if (!isPlainObject(doc)) return { ok: false, reason: "invalid_approval_envelope" };
  const compatErr = checkContractAndCritical(doc, "synapse.approval", 1, APPROVAL_KNOWN_FIELDS);
  if (compatErr) return { ok: false, reason: "invalid_approval_envelope", detail: compatErr };

  const approver = doc["approver"];
  const subjectDigest = doc["subject_digest"];
  const decision = doc["decision"];
  const nonce = doc["nonce"];
  const issuedAt = doc["issued_at"];
  const expiresAt = doc["expires_at"];
  const suite = doc["suite"];
  const signature = doc["signature"];

  if (
    !isPlainObject(approver) ||
    typeof approver["subject"] !== "string" ||
    !approver["subject"].trim() ||
    typeof approver["key_id"] !== "string" ||
    !approver["key_id"].trim() ||
    typeof subjectDigest !== "string" ||
    !HEX64.test(subjectDigest) ||
    (decision !== "approve" && decision !== "reject") ||
    typeof nonce !== "string" ||
    !HEX32.test(nonce) ||
    !isSafeNonNegInt(issuedAt) ||
    !isSafeNonNegInt(expiresAt) ||
    expiresAt <= issuedAt ||
    (suite !== "ed25519" && suite !== "ed25519+ml-dsa-65/v1") ||
    typeof signature !== "string"
  ) {
    return { ok: false, reason: "invalid_approval_envelope" };
  }

  const sigBytes = decodeCanonicalUrlSafeB64(signature);
  if (!sigBytes) return { ok: false, reason: "invalid_signature" };
  if (subjectDigest !== opts.expectedSubjectDigest) {
    return { ok: false, reason: "subject_digest_mismatch" };
  }
  if (opts.requiredDecision && decision !== opts.requiredDecision) {
    return { ok: false, reason: "decision_mismatch" };
  }
  if (opts.nowMs < issuedAt) return { ok: false, reason: "approval_not_yet_valid" };
  if (opts.nowMs >= expiresAt) return { ok: false, reason: "approval_expired" };
  if (suite !== "ed25519") return { ok: false, reason: "suite_not_allowed" };

  const key = opts.trustKeys.get(approver["key_id"]);
  if (!key) return { ok: false, reason: "unknown_approver_key" };
  if (key.revoked) return { ok: false, reason: "revoked_approver_key" };
  if (key.suite !== suite) return { ok: false, reason: "suite_mismatch" };
  if (key.subjects && key.subjects.length > 0 && !key.subjects.includes(approver["subject"])) {
    return { ok: false, reason: "subject_not_authorised" };
  }

  const unsigned: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(doc)) {
    if (k !== "signature") unsigned[k] = v;
  }
  const signedBytes = utf8.encode(canonicalJson(unsigned));
  const valid = await verifyEd25519(key.publicKeyHex, APPROVAL_DOMAIN, signedBytes, sigBytes);
  if (!valid) return { ok: false, reason: "invalid_signature" };
  return { ok: true, reason: "ok", subject: approver["subject"], keyId: approver["key_id"] };
}

/** Verify an M-of-N approval set counting distinct keys held by distinct identities. */
export async function verifyApprovalSetV1(
  docs: readonly unknown[],
  opts: {
    readonly expectedSubjectDigest: string;
    readonly threshold: number;
    readonly trustKeys: ReadonlyMap<string, ApprovalTrustKey>;
    readonly nowMs: number;
    readonly requiredDecision?: "approve" | "reject";
  },
): Promise<{ readonly ok: boolean; readonly distinctCount: number; readonly reason: string }> {
  const seenKeys = new Set<string>();
  const seenSubjects = new Set<string>();
  for (const doc of docs) {
    const res = await verifyApprovalV1(doc, opts);
    if (!res.ok || !res.keyId || !res.subject) {
      return { ok: false, distinctCount: seenKeys.size, reason: res.reason };
    }
    if (seenKeys.has(res.keyId) || seenSubjects.has(res.subject)) continue;
    seenKeys.add(res.keyId);
    seenSubjects.add(res.subject);
  }
  if (seenKeys.size < opts.threshold) {
    return { ok: false, distinctCount: seenKeys.size, reason: "insufficient_distinct_approvals" };
  }
  return { ok: true, distinctCount: seenKeys.size, reason: "ok" };
}

/** Verify one Ed25519 ``synapse.policy-generation.v1`` announcement. */
export async function verifyPolicyGenerationV1(
  doc: unknown,
  trustKeys: ReadonlyMap<string, ApprovalTrustKey>,
): Promise<ApprovalVerifyResult> {
  if (!isPlainObject(doc)) return { ok: false, reason: "invalid_policy_generation" };
  const compatErr = checkContractAndCritical(
    doc,
    "synapse.policy-generation",
    1,
    POLICY_KNOWN_FIELDS,
  );
  if (compatErr) return { ok: false, reason: "invalid_policy_generation", detail: compatErr };

  const gen = doc["rule_generation"];
  const digest = doc["rule_set_digest"];
  const issuedAt = doc["issued_at"];
  const suite = doc["suite"];
  const keyId = doc["key_id"];
  const signature = doc["signature"];

  if (
    !isSafeNonNegInt(gen) ||
    gen < 1 ||
    typeof digest !== "string" ||
    !HEX64.test(digest) ||
    !isSafeNonNegInt(issuedAt) ||
    suite !== "ed25519" ||
    typeof keyId !== "string" ||
    !keyId.trim() ||
    typeof signature !== "string"
  ) {
    return { ok: false, reason: "invalid_policy_generation" };
  }
  const sigBytes = decodeCanonicalUrlSafeB64(signature);
  if (!sigBytes) return { ok: false, reason: "invalid_signature" };
  const key = trustKeys.get(keyId);
  if (!key) return { ok: false, reason: "unknown_policy_key" };
  if (key.suite !== suite) return { ok: false, reason: "suite_mismatch" };

  const unsigned: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(doc)) {
    if (k !== "signature") unsigned[k] = v;
  }
  const signedBytes = utf8.encode(canonicalJson(unsigned));
  const valid = await verifyEd25519(
    key.publicKeyHex,
    POLICY_GENERATION_DOMAIN,
    signedBytes,
    sigBytes,
  );
  if (!valid) return { ok: false, reason: "invalid_signature" };
  return { ok: true, reason: "ok", keyId };
}
