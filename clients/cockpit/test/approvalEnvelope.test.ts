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
  canonicalJson,
  decodeCanonicalUrlSafeB64,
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
});
