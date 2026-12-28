<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<!-- Commercial license available -->
<!-- © Concepts 1996–2026 Miroslav Šotek. All rights reserved. -->
<!-- © Code 2020–2026 Miroslav Šotek. All rights reserved. -->
<!-- ORCID: 0009-0009-3560-0851 -->
<!-- Contact: www.anulum.li | protoscience@anulum.li -->
<!-- SYNAPSE CHANNEL — narrow-waist contract compatibility and signature-suite annex -->

# Narrow-Waist Contracts and Signature-Suite Annex

Synapse Channel defines narrow-waist contract families and one shared
signature-suite annex so Core, Fleet, policy planes, custody services, and
polyglot verifiers evolve independently without breaking wire or proof bytes.

## Contract Registry

The JSON Schema 2020-12 contract envelopes live under `docs/contracts/waist/`:

| Contract | Schema file | Scope |
| --- | --- | --- |
| `synapse.wire.v1` | `docs/contracts/waist/synapse.wire.v1.schema.json` | Wire-protocol envelope compatibility rules |
| `synapse.transaction.v1` | `docs/contracts/waist/synapse.transaction.v1.schema.json` | Four-part transactions, correlation spine, and intake registration |
| `synapse.spend.v1` | `docs/contracts/waist/synapse.spend.v1.schema.json` | Spend-ledger reservations, settlements, and verifications |
| `synapse.secret-broker.v1` | `docs/contracts/waist/synapse.secret-broker.v1.schema.json` | Use-without-reveal secret leases and receipts |
| `synapse.planning-event.v1` | `docs/contracts/waist/synapse.planning-event.v1.schema.json` | Planning events and correlation spine |
| `synapse.evidence-bundle.v1` | `docs/contracts/waist/synapse.evidence-bundle.v1.schema.json` | Signed evidence and custody bundles |
| `synapse.signature-suite.v1` | `docs/contracts/waist/synapse.signature-suite.v1.schema.json` | Shared Ed25519 and hybrid Ed25519 + ML-DSA-65 annex |
| `synapse.approval.v1` | `docs/contracts/waist/synapse.approval.v1.schema.json` | Signed human/operator approvals, WebAuthn challenges, single-use replay, and M-of-N verification |
| `synapse.policy-generation.v1` | `docs/contracts/waist/synapse.policy-generation.v1.schema.json` | Signed policy-plane generation announcements with fork detection |

## Shared Compatibility Policy

Implemented in `synapse_channel.core.waist_compatibility`:

1. **Identity:** `<name>.v<major>[.<minor>]`. Major fixes encoding; minor is
   informative and accepted by N-1 readers.
2. **Critical fields:** the reserved top-level `"critical"` key is an optional
   array of unique, non-empty strings. Malformed `"critical"` values are
   refused by name, `"critical"` itself is never ignored, and any unknown key
   listed in `"critical"` causes refusal by name. Unknown keys not listed in
   `"critical"` are ignored so N-1 readers tolerate additive minor fields.
3. **Explicit enum handling:** unknown enum values are never silently coerced;
   each enum field declares either refusal or an explicit named fallback.
4. **Restricted RFC 8785 canonicalization:** signed or hashed waist documents
   serialise through `synapse_channel.core.aef_canonical` (UTF-16 code-unit
   key order, integers only in the exact I-JSON range, refusing `-0`, floats,
   `2^53`, duplicate keys, BOMs, and unpaired surrogates).

## Closed contract: the registration of a governed run

`synapse.run-registration.v1` does not follow the policy above. Its schema is
`docs/contracts/closed/synapse.run-registration.v1.schema.json`, and it takes no
unknown field at any level: a field that nobody reads would look like a limit that
somebody enforces.

The record says before a run what the run may do. It names the task and the item of
the plan with its four digests, the operation and the digest of its intent, the commit
to publish, the case with its expected answer, the program that makes the change, one
hub identity for each of the seven duties, the scope of the custody, and the limits.
A task takes it as its intake document:

```bash
synapse task declare TASK --title "One governed change" --name PROJECT/driver \
  --plan-item ABC-1 --intake-doc run.json
```

The hub refuses a record with a missing or unknown field, with a value of another
form, or for another task or plan item, and names the place. It keeps the SHA-256 of
the RFC 8785 form, not the record itself; from then on nothing changes the pair of
item and digest, and the same record may be presented again. The hub does not compare
the other values with what happens later. Each reader of the run compares its own part.

One accepted and four refused records with their bytes and digests are in
`tests/fixtures/run_registration_v1_vectors.json`.

## Adapter Rule

External protocol versions (MCP, A2A, AG-UI, A2UI, SPIFFE, RFC 8693,
OpenLineage, CloudEvents, FOCUS), `gen_ai.` names, WIMSE, Cedar, and the
protocol revision dates `2024-11-05`, `2025-03-26`, `2025-06-18`, `2025-11-25`
and `2026-07-28` stay in top-chamber adapters and are never pinned inside a
waist schema's `const`, `enum`, `pattern`, or `default` keywords. A generic
ISO date is not a revision, and a JSON Schema `format` of `date` is not a pin.
An opaque `adapter_ref` provenance string remains allowed.

An adapter manifest (`adapter.toml`) names the adapter and the external
protocol, and records an ISO-8601 `verified_at`, an `https://`
`verification_source`, and a lowercase 64-hex `verification_digest` (an
optional `sha256:` prefix is accepted). The checker reads that file with the
standard-library TOML parser. Run the schema check with:

```bash
python tools/check_waist_adapter_rule.py
```

## Signature-Suite Annex (`synapse.signature-suite.v1`)

Cross-language golden vectors live in
`tests/fixtures/waist/signature_suite_v1_vectors.json` and cover both
`ed25519` and `ed25519+ml-dsa-65/v1` (short domain, 255-byte domain, empty
message, golden 16-hex `key_id` derivation over full public-key bytes, all
negative signature/domain/context cases, and all four non-canonical base64
rejections). Verify them with:

```bash
PYTHONPATH=src python tools/waist_signature_suite_vectors.py --check
```

## Evidence bundles (`synapse.evidence-bundle.v1`)

The [evidence bundle page](evidence-bundle.md) describes the profile `forensic` member
by member. Check its vectors with:

```bash
PYTHONPATH=src python tools/forensic_bundle_vectors.py --check
```

## Planning events (`synapse.planning-event.v1`)

One append-only change of a planning item. `created` has `prev` null. Every
later event of that item sets `prev` to the SHA-256 of the previous event's
canonical bytes. The author's key signs the event with the signature suite.
`at_ms` is UTC epoch milliseconds. `state_derived` names a derivation from
Core, Git, or review facts. A planning body never grants, claims, or approves.
Schema version 0 upcasts to version 1 without adding a field. The reference
reader is `synapse_channel.contracts.planning_event`. Frozen vectors live in
`tests/fixtures/waist/planning_event_v1_vectors.json`.

```bash
PYTHONPATH=src python tools/planning_event_vectors.py --check
cd clients/cockpit && ./node_modules/.bin/vitest run test/planningEvent.test.ts
```
