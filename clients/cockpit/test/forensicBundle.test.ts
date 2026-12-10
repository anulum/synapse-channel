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
  bundlePreimageBytes,
  canonicalJson,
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

describe("synapse.evidence-bundle.v1 (forensic) refusals on a freshly signed bundle", () => {
  const utf8 = new TextEncoder();
  const hex = (bytes: Uint8Array) => [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
  const sha = async (bytes: Uint8Array) => new Uint8Array(await crypto.subtle.digest("SHA-256", bytes.slice()));
  const join = (...parts: Uint8Array[]) => {
    const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
    let at = 0;
    for (const part of parts) {
      out.set(part, at);
      at += part.length;
    }
    return out;
  };
  const split = (n: number) => {
    let k = 1;
    while (k * 2 < n) k *= 2;
    return k;
  };
  async function root(leaves: Uint8Array[]): Promise<Uint8Array> {
    if (leaves.length === 1) return leaves[0]!;
    const k = split(leaves.length);
    return sha(join(Uint8Array.of(1), await root(leaves.slice(0, k)), await root(leaves.slice(k))));
  }
  async function path(m: number, leaves: Uint8Array[]): Promise<Uint8Array[]> {
    if (leaves.length === 1) return [];
    const k = split(leaves.length);
    return m < k
      ? [...(await path(m, leaves.slice(0, k))), await root(leaves.slice(k))]
      : [...(await path(m - k, leaves.slice(k))), await root(leaves.slice(0, k))];
  }

  type Bundle = Record<string, unknown> & { entries: Record<string, unknown>[] };

  async function fixtureBundle(): Promise<{
    readonly bundle: Bundle;
    readonly trust: Map<string, BundleTrustKey>;
    readonly sign: (doc: Record<string, unknown>) => Promise<Record<string, unknown>>;
  }> {
    const pair = (await crypto.subtle.generateKey("Ed25519", true, ["sign", "verify"])) as CryptoKeyPair;
    const raw = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
    const trust = new Map<string, BundleTrustKey>([["k1", { keyId: "k1", suite: "ed25519", publicKeyHex: hex(raw) }]]);
    const events = [
      { seq: 1, kind: "claim", payload: { task: "t-1" } },
      { seq: 2, kind: "note", payload: { text: "withheld" } },
      { seq: 3, kind: "release", payload: { task: "t-1" } },
    ];
    const texts = events.map((event) => JSON.stringify(event));
    const leaves = await Promise.all(texts.map((text) => sha(join(Uint8Array.of(0), utf8.encode(text)))));
    const entries = await Promise.all(
      events.map(async (event, index) => {
        const proof = { index, tree_size: 3, path: (await path(index, leaves)).map(hex) };
        const common = { seq: event.seq, kind: event.kind, ts_ms: 1000 + index, leaf_hash: hex(leaves[index]!), proof };
        return event.kind === "note"
          ? { ...common, stub: true }
          : { ...common, stub: false, event_json: texts[index] };
      }),
    );
    const sign = async (doc: Record<string, unknown>): Promise<Record<string, unknown>> => {
      const signed = join(utf8.encode("synapse.evidence-bundle.v1"), Uint8Array.of(0), bundlePreimageBytes(doc));
      const value = new Uint8Array(await crypto.subtle.sign("Ed25519", pair.privateKey, signed));
      const text = btoa(String.fromCharCode(...value)).replace(/\+/g, "-").replace(/\//g, "_");
      return { ...doc, signature: { suite: "ed25519", key_id: "k1", value: text } };
    };
    const unsigned = {
      contract: "synapse.evidence-bundle.v1",
      profile: "forensic",
      scope: "project:demo",
      level: "authoritative",
      from_seq: 1,
      to_seq: 3,
      tree_size: 3,
      merkle_root: hex(await root(leaves)),
      entries,
    };
    const bundle: Bundle = { ...unsigned, ...(await sign(unsigned)) };
    return { bundle, trust, sign };
  }

  const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

  it("checks disclosed event nesting before verifying the unchanged leaf commitment", async () => {
    const { bundle, trust } = await fixtureBundle();
    const text = JSON.stringify('quoted " bracket [ and escaped slash \\'.repeat(24));
    const cases = [
      { depth: 512, opening: "[", closing: "]", reason: "leaf_hash_mismatch" },
      { depth: 513, opening: '{"item":', closing: "}", reason: "invalid_entry" },
    ];
    for (const { depth, opening, closing, reason } of cases) {
      const candidate = clone(bundle);
      candidate.entries[0]!["event_json"] =
        '{"seq":1,"kind":"claim","payload":{"sample":'
        + opening.repeat(depth - 2)
        + text
        + closing.repeat(depth - 2)
        + "}}";
      expect(await verifyForensicBundle(candidate, trust), `depth ${depth}`).toMatchObject({
        ok: false,
        reason,
      });
    }
  });

  it("verifies the fresh bundle and covers the canonical JSON edges", async () => {
    const { bundle, trust } = await fixtureBundle();
    const result = await verifyForensicBundle(bundle, trust);
    expect(result).toMatchObject({ ok: true, reason: "verified", entryCount: 3, disclosedCount: 2, stubCount: 1 });
    expect(canonicalJson({ ab: 1, a: [true, null] })).toBe('{"a":[true,null],"ab":1}');
    expect(() => canonicalJson(1.5)).toThrow("exact I-JSON integers");
    expect(() => canonicalJson(undefined)).toThrow("unsupported JSON value");
  });

  it("refuses every header, compatibility and anchor defect", async () => {
    const { bundle, trust } = await fixtureBundle();
    const reason = async (change: Record<string, unknown>) =>
      (await verifyForensicBundle({ ...clone(bundle), ...change }, trust)).reason;
    expect((await verifyForensicBundle([], trust)).reason).toBe("waist_compatibility");
    for (const change of [
      { contract: 1 },
      { contract: "synapse.other.v1" },
      { contract: "synapse.evidence-bundle.v2" },
      { critical: "scope" },
      { critical: [1] },
      { critical: [""] },
      { critical: [" scope"] },
      { critical: ["scope", "scope"] },
      { critical: ["future"] },
      { level: "partial" },
    ]) {
      expect(await reason(change), JSON.stringify(change)).toBe("waist_compatibility");
    }
    expect(await reason({ critical: ["scope"] })).toBe("invalid_signature");
    expect(await reason({ profile: "public" })).toBe("unsupported_profile");
    for (const change of [
      { scope: 1 },
      { scope: " " },
      { from_seq: 1.5 },
      { to_seq: "3" },
      { tree_size: -0 },
      { from_seq: 0 },
      { to_seq: 0 },
      { tree_size: 2 },
      { merkle_root: 1 },
      { merkle_root: "ab" },
    ]) {
      expect(await reason(change), JSON.stringify(change)).toBe("invalid_header");
    }
    expect(await reason({ anchor_refs: undefined })).toBe("verified");
    for (const anchor_refs of [
      "adapter",
      [null],
      [{ adapter: 1, version: "1", token: "t" }],
      [{ adapter: " ", version: "1", token: "t" }],
      [{ adapter: "a", version: 1, token: "t" }],
      [{ adapter: "a", version: " ", token: "t" }],
      [{ adapter: "a", version: "1", token: 1 }],
      [{ adapter: "a", version: "1", token: " " }],
    ]) {
      expect(await reason({ anchor_refs }), JSON.stringify(anchor_refs)).toBe("invalid_anchor_refs");
    }
    expect(await reason({ anchor_refs: [{ adapter: "a", version: "1", token: "t" }] })).toBe("verified");
    expect(await reason({ extra: 1.5 })).toBe("invalid_json");
  });

  it("refuses every entry, stub, disclosure and proof defect", async () => {
    const { bundle, trust } = await fixtureBundle();
    const withEntry = async (index: number, change: (entry: Record<string, unknown>) => void) => {
      const copy = clone(bundle);
      change(copy.entries[index]!);
      return (await verifyForensicBundle(copy, trust)).reason;
    };
    expect(await withEntry(0, () => undefined)).toBe("verified");
    const copy = clone(bundle);
    expect((await verifyForensicBundle({ ...copy, entries: "x" }, trust)).reason).toBe("range_gap");
    expect((await verifyForensicBundle({ ...copy, entries: copy.entries.slice(1) }, trust)).reason).toBe("range_gap");
    expect((await verifyForensicBundle({ ...copy, entries: [null, ...copy.entries.slice(1)] }, trust)).reason).toBe(
      "invalid_entry",
    );
    expect(await withEntry(0, (e) => (e["seq"] = 1.5))).toBe("range_gap");
    expect(await withEntry(0, (e) => (e["seq"] = 2))).toBe("range_gap");
    for (const field of [
      ["kind", 1],
      ["kind", " "],
      ["ts_ms", 1.5],
      ["stub", "no"],
      ["leaf_hash", 1],
      ["leaf_hash", "ab"],
    ] as const) {
      expect(await withEntry(0, (e) => (e[field[0]] = field[1])), field.join("=")).toBe("invalid_entry");
    }
    expect((await verifyForensicBundle({ ...clone(bundle), level: "full" }, trust)).reason).toBe("forbidden_stub");
    expect(await withEntry(0, (e) => (e["stub"] = true))).toBe("forbidden_stub");
    expect(await withEntry(1, (e) => (e["event_json"] = "{}"))).toBe("invalid_entry");
    for (const eventJson of [1, "", "{", "[]", '{"seq":9,"kind":"claim","payload":{}}', '{"seq":1,"kind":"note","payload":{}}', '{"seq":1,"kind":"claim","payload":[]}']) {
      expect(await withEntry(0, (e) => (e["event_json"] = eventJson)), String(eventJson)).toBe("invalid_entry");
    }
    for (const payload of [{ Private_Key: "x" }, { nested: [{ dek: "x" }] }]) {
      const text = JSON.stringify({ seq: 1, kind: "claim", payload });
      expect(await withEntry(0, (e) => (e["event_json"] = text))).toBe("secret_material_present");
    }
    expect(await withEntry(0, (e) => (e["event_json"] = JSON.stringify({ seq: 1, kind: "claim", payload: { a: 1 } })))).toBe(
      "leaf_hash_mismatch",
    );
    expect(await withEntry(0, (e) => (e["proof"] = null))).toBe("invalid_inclusion_proof");
    for (const proof of [
      { index: 0.5 },
      { tree_size: "3" },
      { tree_size: 4 },
      { index: -1 },
      { index: 3 },
      { path: "x" },
      { path: [] },
    ]) {
      expect(
        await withEntry(0, (e) => (e["proof"] = { ...(e["proof"] as object), ...proof })),
        JSON.stringify(proof),
      ).toBe("invalid_inclusion_proof");
    }
    for (const node of [1, "ab"]) {
      expect(
        await withEntry(0, (e) => {
          const proof = e["proof"] as { path: unknown[] };
          proof.path[0] = node;
        }),
      ).toBe("invalid_inclusion_proof");
    }
    expect(
      await withEntry(0, (e) => {
        const proof = e["proof"] as { path: string[] };
        proof.path[0] = "0".repeat(64);
      }),
    ).toBe("invalid_inclusion_proof");
  });

  it("refuses every signature and trust defect", async () => {
    const { bundle, trust, sign } = await fixtureBundle();
    const signature = bundle["signature"] as Record<string, unknown>;
    const reason = async (sig: unknown, keys: Map<string, BundleTrustKey> = trust) =>
      (await verifyForensicBundle({ ...clone(bundle), signature: sig }, keys)).reason;
    expect(await reason("x")).toBe("invalid_signature");
    expect(await reason({ ...signature, suite: 1 })).toBe("invalid_signature");
    expect(await reason({ ...signature, key_id: 1 })).toBe("invalid_signature");
    expect(await reason({ ...signature, value: 1 })).toBe("invalid_signature");
    expect(await reason({ ...signature, key_id: "k2" })).toBe("untrusted_key");
    const k1 = trust.get("k1")!;
    expect(await reason(signature, new Map([["k1", { ...k1, suite: "other" }]]))).toBe("untrusted_key");
    expect(await reason(signature, new Map([["k1", { ...k1, publicKeyHex: "zz" }]]))).toBe("invalid_signature");
    expect(await reason({ ...signature, value: "" })).toBe("invalid_signature");
    expect(await reason({ ...signature, value: "AB==" })).toBe("invalid_signature");
    expect(await reason({ ...signature, value: "AAAA" })).toBe("invalid_signature");
    const realAtob = globalThis.atob;
    try {
      globalThis.atob = () => {
        throw new Error("decoder failure");
      };
      expect(await reason(signature)).toBe("invalid_signature");
    } finally {
      globalThis.atob = realAtob;
    }
    const resigned = await sign({ ...clone(bundle), scope: "project:other" });
    expect(await reason(resigned["signature"])).toBe("invalid_signature");
  });
});
