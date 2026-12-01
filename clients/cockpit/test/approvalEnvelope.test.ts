// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — cross-language golden vector tests for synapse.approval.v1

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import {
  bytesToHex,
  canonicalJson,
  decodeCanonicalUrlSafeB64,
  hexToBytes,
  verifyApprovalSetV1,
  verifyApprovalV1,
  verifyPolicyGenerationV1,
  webauthnApprovalChallengeHex,
  type ApprovalTrustKey,
} from "../src/lib/approvalEnvelope";

interface VectorFixture {
  readonly now_ms: number;
  readonly subject_digest: string;
  readonly keys: ReadonlyArray<{
    readonly key_id: string;
    readonly suite: "ed25519" | "ed25519+ml-dsa-65/v1";
    readonly public_key_hex: string;
    readonly subjects: readonly string[];
  }>;
  readonly webauthn_challenges: ReadonlyArray<{
    readonly name: string;
    readonly subject_digest: string;
    readonly decision: "approve" | "reject";
    readonly nonce: string;
    readonly expires_at: number;
    readonly challenge_hex: string;
  }>;
  readonly valid_approvals: ReadonlyArray<{
    readonly name: string;
    readonly document: Record<string, unknown>;
  }>;
  readonly invalid_approvals: ReadonlyArray<{
    readonly name: string;
    readonly expected_reason: string;
    readonly document: Record<string, unknown>;
  }>;
  readonly m_of_n_cases: {
    readonly two_distinct_keys_and_subjects_pass: readonly Record<string, unknown>[];
    readonly two_names_one_key_counts_as_one: readonly Record<string, unknown>[];
  };
  readonly policy_generation: {
    readonly valid: Record<string, unknown>;
    readonly tampered_generation: Record<string, unknown>;
  };
}

const FIXTURE_PATH = resolve(
  __dirname,
  "../../../tests/fixtures/waist/approval_v1_vectors.json",
);
const FIXTURE = JSON.parse(readFileSync(FIXTURE_PATH, "utf-8")) as VectorFixture;

const TRUST_KEYS = new Map<string, ApprovalTrustKey>(
  FIXTURE.keys.map((entry) => [
    entry.key_id,
    {
      keyId: entry.key_id,
      suite: entry.suite,
      publicKeyHex: entry.public_key_hex,
      subjects: entry.subjects,
    },
  ]),
);

describe("synapse.approval.v1 cross-language golden vectors", () => {
  it("matches every WebAuthn approval challenge digest bit-for-bit", async () => {
    for (const item of FIXTURE.webauthn_challenges) {
      const hex = await webauthnApprovalChallengeHex(
        item.subject_digest,
        item.decision,
        item.nonce,
        item.expires_at,
      );
      expect(hex).toBe(item.challenge_hex);
    }
  });

  it("verifies every valid Ed25519 approval golden vector", async () => {
    for (const item of FIXTURE.valid_approvals) {
      if (item.document["suite"] !== "ed25519") continue;
      const res = await verifyApprovalV1(item.document, {
        expectedSubjectDigest: FIXTURE.subject_digest,
        trustKeys: TRUST_KEYS,
        nowMs: FIXTURE.now_ms,
      });
      expect(res.ok, `${item.name}: ${res.reason}`).toBe(true);
    }
  });

  it("refuses every negative approval golden vector", async () => {
    for (const item of FIXTURE.invalid_approvals) {
      const res = await verifyApprovalV1(item.document, {
        expectedSubjectDigest: FIXTURE.subject_digest,
        trustKeys: TRUST_KEYS,
        nowMs: FIXTURE.now_ms,
      });
      expect(res.ok, item.name).toBe(false);
    }
  });

  it("counts M-of-N over distinct keys and distinct identities", async () => {
    const okSet = await verifyApprovalSetV1(
      FIXTURE.m_of_n_cases.two_distinct_keys_and_subjects_pass,
      {
        expectedSubjectDigest: FIXTURE.subject_digest,
        threshold: 2,
        trustKeys: TRUST_KEYS,
        nowMs: FIXTURE.now_ms,
        requiredDecision: "approve",
      },
    );
    expect(okSet.ok).toBe(true);
    expect(okSet.distinctCount).toBe(2);

    const sameKey = await verifyApprovalSetV1(
      FIXTURE.m_of_n_cases.two_names_one_key_counts_as_one,
      {
        expectedSubjectDigest: FIXTURE.subject_digest,
        threshold: 2,
        trustKeys: TRUST_KEYS,
        nowMs: FIXTURE.now_ms,
        requiredDecision: "approve",
      },
    );
    expect(sameKey.ok).toBe(false);
    expect(sameKey.distinctCount).toBe(1);
    expect(sameKey.reason).toBe("insufficient_distinct_approvals");
  });

  it("verifies valid and refuses tampered synapse.policy-generation.v1 vectors", async () => {
    const ok = await verifyPolicyGenerationV1(FIXTURE.policy_generation.valid, TRUST_KEYS);
    expect(ok.ok).toBe(true);

    const bad = await verifyPolicyGenerationV1(
      FIXTURE.policy_generation.tampered_generation,
      TRUST_KEYS,
    );
    expect(bad.ok).toBe(false);
  });

  it("enforces restricted RFC 8785 integers and strict canonical base64", () => {
    expect(canonicalJson({ b: 2, a: 1 })).toBe('{"a":1,"b":2}');
    expect(() => canonicalJson(-0)).toThrow();
    expect(() => canonicalJson(1.5)).toThrow();
    expect(decodeCanonicalUrlSafeB64("AAAA")).not.toBeNull();
    expect(decodeCanonicalUrlSafeB64("AAA")).toBeNull();
    expect(decodeCanonicalUrlSafeB64("AA+A")).toBeNull();
  });

  it("names the exact refusal reason of every negative approval golden vector", async () => {
    for (const item of FIXTURE.invalid_approvals) {
      const res = await verifyApprovalV1(item.document, {
        expectedSubjectDigest: FIXTURE.subject_digest,
        trustKeys: TRUST_KEYS,
        nowMs: FIXTURE.now_ms,
      });
      expect(res.reason, item.name).toBe(item.expected_reason);
    }
  });
});

describe("synapse.approval.v1 refusals on freshly signed envelopes", () => {
  const DIGEST = "ab".repeat(32);
  const NONCE = "cd".repeat(16);

  async function signer(): Promise<{
    readonly key: ApprovalTrustKey;
    readonly sign: (doc: Record<string, unknown>, domain: string) => Promise<Record<string, unknown>>;
  }> {
    const pair = (await crypto.subtle.generateKey("Ed25519", true, ["sign", "verify"])) as CryptoKeyPair;
    const raw = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
    const key: ApprovalTrustKey = {
      keyId: "k1",
      suite: "ed25519",
      publicKeyHex: [...raw].map((b) => b.toString(16).padStart(2, "0")).join(""),
      subjects: ["alice"],
    };
    const sign = async (doc: Record<string, unknown>, domain: string) => {
      const unsigned = Object.fromEntries(Object.entries(doc).filter(([k]) => k !== "signature"));
      const message = new TextEncoder().encode(canonicalJson(unsigned));
      const prefix = new TextEncoder().encode(domain);
      const preimage = new Uint8Array(prefix.length + 1 + message.length);
      preimage.set(prefix, 0);
      preimage.set(message, prefix.length + 1);
      const signature = new Uint8Array(await crypto.subtle.sign("Ed25519", pair.privateKey, preimage));
      const text = btoa(String.fromCharCode(...signature)).replace(/\+/g, "-").replace(/\//g, "_");
      return { ...doc, signature: text };
    };
    return { key, sign };
  }

  function approval(overrides: Record<string, unknown> = {}): Record<string, unknown> {
    return {
      contract: "synapse.approval.v1",
      approver: { subject: "alice", key_id: "k1" },
      subject_digest: DIGEST,
      decision: "approve",
      nonce: NONCE,
      issued_at: 1000,
      expires_at: 2000,
      suite: "ed25519",
      ...overrides,
    };
  }

  it("covers the canonical JSON and decoding edges", () => {
    expect(canonicalJson([null, true, false, "x"])).toBe('[null,true,false,"x"]');
    expect(canonicalJson({ ab: 1, a: 2 })).toBe('{"a":2,"ab":1}');
    expect(() => canonicalJson(undefined)).toThrow("unsupported JSON value");
    expect(decodeCanonicalUrlSafeB64("")).toBeNull();
    expect(decodeCanonicalUrlSafeB64("AB==")).toBeNull();
    const realAtob = globalThis.atob;
    try {
      globalThis.atob = () => {
        throw new Error("decoder failure");
      };
      expect(decodeCanonicalUrlSafeB64("AAAA")).toBeNull();
    } finally {
      globalThis.atob = realAtob;
    }
    expect(hexToBytes("abc")).toBeNull();
    expect(hexToBytes("zz")).toBeNull();
    expect(bytesToHex(hexToBytes("00ff") ?? new Uint8Array())).toBe("00ff");
  });

  it("refuses every malformed field before the signature is checked", async () => {
    const { key } = await signer();
    const trust = new Map([[key.keyId, key]]);
    const opts = { expectedSubjectDigest: DIGEST, trustKeys: trust, nowMs: 1500 };
    const reason = async (doc: unknown) => (await verifyApprovalV1(doc, opts)).reason;
    const detail = async (doc: unknown) => {
      const res = await verifyApprovalV1(doc, opts);
      expect(res.reason).toBe("invalid_approval_envelope");
      return res.detail;
    };
    expect(await reason([])).toBe("invalid_approval_envelope");
    expect(await detail(approval({ contract: 5 }))).toBe("invalid_contract");
    expect(await detail(approval({ contract: "synapse.other.v1" }))).toBe("invalid_contract");
    expect(await detail(approval({ contract: "synapse.approval.v2" }))).toBe("invalid_contract");
    expect(await detail(approval({ critical: "nonce" }))).toBe("invalid_critical");
    for (const entry of [5, "", " nonce", ["nonce", "nonce"]]) {
      const critical = Array.isArray(entry) ? entry : [entry];
      expect(await detail(approval({ critical }))).toBe("invalid_critical");
    }
    expect(await detail(approval({ critical: ["future"] }))).toBe("unsupported_critical:future");
    const malformed: Record<string, unknown>[] = [
      { approver: "alice" },
      { approver: { subject: 5, key_id: "k1" } },
      { approver: { subject: " ", key_id: "k1" } },
      { approver: { subject: "alice", key_id: 5 } },
      { approver: { subject: "alice", key_id: " " } },
      { subject_digest: 5 },
      { subject_digest: "ab" },
      { decision: "maybe" },
      { nonce: 5 },
      { nonce: "cd" },
      { issued_at: -1 },
      { expires_at: 1.5 },
      { expires_at: 1000 },
      { suite: "rsa" },
    ];
    for (const fields of malformed) {
      expect(await reason(approval({ ...fields, signature: "AAAA" })), JSON.stringify(fields)).toBe(
        "invalid_approval_envelope",
      );
    }
    expect(await reason(approval({ signature: 5 }))).toBe("invalid_approval_envelope");
    expect(await reason(approval({ signature: "not base64!" }))).toBe("invalid_signature");
  });

  it("refuses on subject, decision, time, suite, trust and signature", async () => {
    const { key, sign } = await signer();
    const base = { expectedSubjectDigest: DIGEST, trustKeys: new Map([[key.keyId, key]]), nowMs: 1500 };
    const signed = await sign(approval(), "synapse.approval.v1");
    expect((await verifyApprovalV1(signed, base)).ok).toBe(true);
    const cases: [Record<string, unknown>, Partial<typeof base> & { requiredDecision?: "approve" | "reject" }, string][] = [
      [signed, { expectedSubjectDigest: "ef".repeat(32) }, "subject_digest_mismatch"],
      [signed, { requiredDecision: "reject" }, "decision_mismatch"],
      [signed, { nowMs: 999 }, "approval_not_yet_valid"],
      [signed, { nowMs: 2000 }, "approval_expired"],
      [await sign(approval({ suite: "ed25519+ml-dsa-65/v1" }), "synapse.approval.v1"), {}, "suite_not_allowed"],
      [signed, { trustKeys: new Map() }, "unknown_approver_key"],
      [signed, { trustKeys: new Map([["k1", { ...key, revoked: true }]]) }, "revoked_approver_key"],
      [signed, { trustKeys: new Map([["k1", { ...key, suite: "ed25519+ml-dsa-65/v1" as const }]]) }, "suite_mismatch"],
      [signed, { trustKeys: new Map([["k1", { ...key, subjects: ["bob"] }]]) }, "subject_not_authorised"],
      [signed, { trustKeys: new Map([["k1", { ...key, subjects: [] }]]) }, "ok"],
      [signed, { trustKeys: new Map([["k1", { ...key, publicKeyHex: "00" }]]) }, "invalid_signature"],
      [await sign(approval(), "synapse.policy-generation.v1"), {}, "invalid_signature"],
    ];
    for (const [doc, change, expected] of cases) {
      expect((await verifyApprovalV1(doc, { ...base, ...change })).reason, expected).toBe(expected);
    }
    const set = await verifyApprovalSetV1([signed, approval({ signature: 5 })], { ...base, threshold: 1 });
    expect(set).toEqual({ ok: false, distinctCount: 1, reason: "invalid_approval_envelope" });
    const twice = await verifyApprovalSetV1([signed, signed], { ...base, threshold: 1 });
    expect(twice).toEqual({ ok: true, distinctCount: 1, reason: "ok" });
  });

  it("refuses every malformed or untrusted policy generation", async () => {
    const { key, sign } = await signer();
    const trust = new Map([[key.keyId, key]]);
    const policy = (overrides: Record<string, unknown> = {}) => ({
      contract: "synapse.policy-generation.v1",
      rule_generation: 3,
      rule_set_digest: DIGEST,
      issued_at: 1000,
      suite: "ed25519",
      key_id: "k1",
      ...overrides,
    });
    const reason = async (doc: unknown, keys = trust) => (await verifyPolicyGenerationV1(doc, keys)).reason;
    expect(await reason(await sign(policy(), "synapse.policy-generation.v1"))).toBe("ok");
    expect(await reason(null)).toBe("invalid_policy_generation");
    const refused = await verifyPolicyGenerationV1(policy({ contract: "synapse.approval.v1" }), trust);
    expect(refused).toEqual({ ok: false, reason: "invalid_policy_generation", detail: "invalid_contract" });
    for (const fields of [
      { rule_generation: 1.5 },
      { rule_generation: 0 },
      { rule_set_digest: 5 },
      { rule_set_digest: "ab" },
      { issued_at: -1 },
      { suite: "ed25519+ml-dsa-65/v1" },
      { key_id: 5 },
      { key_id: " " },
      { signature: 5 },
    ]) {
      expect(await reason(policy(fields)), JSON.stringify(fields)).toBe("invalid_policy_generation");
    }
    expect(await reason(policy({ signature: "not base64!" }))).toBe("invalid_signature");
    const signed = await sign(policy(), "synapse.policy-generation.v1");
    expect(await reason(signed, new Map())).toBe("unknown_policy_key");
    expect(await reason(signed, new Map([["k1", { ...key, suite: "ed25519+ml-dsa-65/v1" as const }]]))).toBe(
      "suite_mismatch",
    );
    expect(await reason(await sign(policy(), "synapse.approval.v1"))).toBe("invalid_signature");
  });
});
