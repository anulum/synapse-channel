<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — the signed evidence bundle, member by member
-->

# Evidence Bundle

An evidence bundle carries one unbroken range of the hub's journal to somebody who
has no access to the hub. The key of the exporter signs it, and every row in it proves
its place in the journal. It is checked offline.

This page describes the profile `forensic` of the contract
`synapse.evidence-bundle.v1` completely enough to write a reader from it, without the
code of this package. Test vectors with small journals are in
`tests/fixtures/waist/forensic_bundle_v1_vectors.json`. The bundles of two whole
[settlements](coordination-settlement.md), with the hybrid suite and level `full`, are
in `tests/fixtures/waist/settlement_v2_vectors.json`.

`synapse aef pq-key new` writes a key for the hybrid suite and the trust file that
names its public half. The key file belongs to the exporter, the trust file goes to the
reader.

```bash
synapse aef pq-key new --out bundle.key --trust-out trust.json
synapse bundle export hub.db --scope "attempt:op-1:$ATTEMPT" --level full \
    --from-seq 380 --to-seq 415 --signing-key bundle.key \
    --suite ed25519+ml-dsa-65/v1 \
    --operator OPS/auditor --acl-policy acl.json --output bundle.json
synapse bundle verify bundle.json --trust-file trust.json
```

## Members

| Member | Form | Required |
| --- | --- | --- |
| `contract` | `synapse.evidence-bundle.v1` | yes |
| `profile` | `forensic` | yes |
| `scope` | text; a label that the exporter chose. It proves nothing about the rows | yes |
| `level` | `authoritative` or `full` | yes |
| `from_seq`, `to_seq` | integers, 1 or more; the first and the last place in the journal, both included | yes |
| `tree_size` | integer; how many rows the hash tree covers | yes |
| `merkle_root` | 64 lower-case hexadecimal digits; the root of that tree | yes |
| `entries` | one entry for each place of the range, in order and without a gap | yes |
| `signature` | object, see below | yes |
| `cell_id` | text; the cell of the installation, `unassigned` when none was named. The exporter always writes it | no |
| `anchor_refs` | list of external time anchors, see below | no |
| `critical` | list of member names that a reader has to understand | no |

A reader ignores a member that is not in this table, unless `critical` names it; then
it refuses the bundle. An unknown `level` is always refused.

The tree covers the whole journal from its first row to `to_seq`, not the range alone.
`tree_size` is therefore usually larger than the number of entries. The tree ends at
`to_seq`, so the last entry is always the last leaf: its `proof.index` is one less than
`tree_size`. A reader may refuse a bundle where it is not.

## Entries

| Member | Form |
| --- | --- |
| `seq` | the place in the journal |
| `ts_ms` | the time of the row in whole milliseconds, rounded |
| `kind` | the kind of the row, for example `operation_admission` |
| `stub` | `true` when the content is withheld |
| `leaf_hash` | 64 lower-case hexadecimal digits |
| `proof` | object with `index`, `tree_size` and `path` |
| `event_json` | the row itself, as a text; missing in a stub |

`event_json` is a text that holds JSON with exactly the four members `kind`, `payload`,
`seq` and `ts`. Its keys are sorted, it has no white space between them, and every character
outside ASCII is escaped. `ts` is a number of seconds and may have a fraction. The hash
is computed over exactly these characters, so a reader hashes the text that it received
and never one that it encoded again. `seq` and `kind` inside it have to equal those of
the entry.

- **`full`** carries the content of every row. A stub in it is refused. Exporting it
  needs an operator with the grant `evidence` on `forensic-bundle-full`, and the
  journal records the disclosure (`bundle_disclosed`).
- **`authoritative`** carries only the rows from which claims are rebuilt. Every other
  row is a stub: its place, time and kind are visible, its content is not. The rows of
  operations and of their settlement are stubs at this level.

A row that holds secret key material is never exported.

## The hash tree

The tree is the one of RFC 6962 with SHA-256:

- leaf: `SHA-256(0x00 || event_json)` over the UTF-8 bytes of the text;
- node: `SHA-256(0x01 || left || right)` over the two hashes as 32 bytes each;
- a level of more than one leaf splits at the largest power of two below its size.

`proof.index` is the place of the leaf in the tree, counted from 0, and
`proof.tree_size` equals `tree_size`. `proof.path` lists the sibling hashes from the
leaf up to the root as hexadecimal text. Its length follows from `index` and
`tree_size`; a path of another length is refused.

To compute the root, take the leaf and go through the path from its **last** element
inwards: with `split` the largest power of two below the size, the last element is the
right sibling when `index < split`, and the left one otherwise. In that case go on with
`index - split` in a tree of `size - split` leaves.

## Signature

`signature` has the members `suite`, `key_id` and `value`.

- `suite` is `ed25519` or `ed25519+ml-dsa-65/v1`. In the second one both signatures
  have to verify.
- `key_id` is the first 16 hexadecimal digits of the SHA-256 of the public key. It
  selects a key that the reader already trusts and is never a reason to trust one.
- `value` is the signature in URL-safe base64 **with** its padding.

The signed message is the RFC 8785 form of the document **without the members
`signature` and `anchor_refs`**. The domain is `synapse.evidence-bundle.v1`. How domain
and message are put together, and the order of the two halves of the composite key and
signature, is fixed by the
[signature-suite annex](narrow-waist-contracts.md#signature-suite-annex-synapsesignature-suitev1)
and its vectors.

A document whose canonical form cannot be made is refused: duplicate keys, floating
point numbers and integers beyond 2^53 - 1 are not allowed outside of `event_json`.

## The digest of a bundle

`bundle_digest` is the SHA-256 of the signed message. It names the content of the
bundle, and an [admission](coordination-settlement.md) uses it to say which evidence
was judged. It is **not** the digest of the file:

- another spelling of the same document has the same digest;
- it says nothing about `signature` and `anchor_refs`. A changed signature is found when
  the signature is checked, and an anchor that was changed or taken away only when the
  anchors themselves are checked.

## Anchors

Each element of `anchor_refs` has the texts `adapter`, `version` and `token`. The token
belongs to an external service, for example a time stamp. The signature does not cover
the anchors, because an anchor can be added after signing. `synapse bundle verify`
counts them and checks their form, not what they claim.

## What a verified bundle proves

`synapse bundle verify` proves that a key you trust signed this document, that its range
has no gap, that every shown row has the content whose hash stands in the tree, and that
every entry has its place in the tree with the root `merkle_root`.

It does not prove that the root belongs to the journal that you mean, that the rows are
true, or when they were written. It compares neither `ts_ms` with the time inside
`event_json` nor `scope` with the rows. A holder of the signing key can sign another
journal. Keep an independent copy of a root, or use an anchor, when that matters.
