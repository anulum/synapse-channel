// SPDX-License-Identifier: AGPL-3.0-or-later
// Commercial license available
// © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
// © Code 2020–2026 Miroslav Šotek. All rights reserved.
// ORCID: 0009-0009-3560-0851
// Contact: www.anulum.li | protoscience@anulum.li
// SYNAPSE_CHANNEL — cross-language golden vector tests for forensic evidence bundles

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

import {
  type BundleTrustKey,
  bundleDigestHex,
  verifyForensicBundle,
} from "../src/lib/forensicBundle";

interface VectorFixture {
  readonly keys: readonly {
    readonly key_id: string;
    readonly suite: string;
    readonly public_key_hex: string;
  }[];
  readonly cases: readonly {
    readonly name: string;
    readonly expected_ok: boolean;
    readonly expected_reason: string;
    readonly expected_digest?: string;
    readonly bundle: Record<string, unknown>;
  }[];
}

const FIXTURE_PATH = resolve(
  __dirname,
  "../../../tests/fixtures/waist/forensic_bundle_v1_vectors.json",
);
const fixture: VectorFixture = JSON.parse(readFileSync(FIXTURE_PATH, "utf-8"));

const trustMap = new Map<string, BundleTrustKey>(
  fixture.keys.map((k) => [
    k.key_id,
    { keyId: k.key_id, suite: k.suite, publicKeyHex: k.public_key_hex },
  ]),
);

describe("synapse.evidence-bundle.v1 (forensic) cross-language golden vectors", () => {
  it("verifies every positive and negative vector identically to Python", async () => {
    expect(fixture.cases.length).toBeGreaterThanOrEqual(8);
    for (const tc of fixture.cases) {
      const result = await verifyForensicBundle(tc.bundle, trustMap);
      expect(result.ok, tc.name).toBe(tc.expected_ok);
      expect(result.reason, tc.name).toBe(tc.expected_reason);
      if (tc.expected_digest) {
        expect(await bundleDigestHex(tc.bundle), tc.name).toBe(tc.expected_digest);
        if (result.ok) {
          expect(result.bundleDigest, tc.name).toBe(tc.expected_digest);
        }
      }
    }
  });

  it("produces identical digest with and without anchor_refs", async () => {
    const plain = fixture.cases.find((c) => c.name === "authoritative_valid_no_anchors");
    const anchored = fixture.cases.find((c) => c.name === "authoritative_valid_with_anchors");
    expect(plain).toBeDefined();
    expect(anchored).toBeDefined();
    const d1 = await bundleDigestHex(plain!.bundle);
    const d2 = await bundleDigestHex(anchored!.bundle);
    expect(d1).toBe(d2);
  });
});
