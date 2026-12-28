<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — how the owner makes the root key and certifies role keys
-->

# Root key ceremony

One offline key can vouch for every key that signs releases, reviews or gate
decisions. This page tells how the owner makes that root key, and how role keys
get their certificates.

Every key here is a pair: Ed25519 and ML-DSA. The root uses ML-DSA-87, every
role ML-DSA-65. A signature counts only when both halves are right. The commands
need `cryptography` with ML-DSA and OpenSSL 3.5 or later. None of them talks to
a hub, and the hub does not read these certificates.

## Rehearse first

Add `--trial` to `role-key` and to `root plan`, and run the steps below on any
machine. The word is part of what is signed, so no ordinary verifier accepts a
document of a rehearsal.

## 1. Make the role keys where they are used

```bash
synapse identity role-key --role rigor_gate --scope 'GROUP/*' --out ./gate-e1
```

The folder holds the two private keys, `request.json` and `bundle.json`. The keys stay
on this machine, readable by the account alone. A copy of the request goes to the
ceremony. The new key signs its own request, so nobody can ask for a key that they do
not hold. `bundle.json` is the public half, for whoever checks a signature of this key.

| Role | Longest certificate |
| --- | --- |
| `group_intermediate`, `revocation_delegate` | 365 days |
| `release`, `rigor_gate` | 180 days |
| `hub_sequencer`, `uwg_service`, `observer`, `custodian` | 90 days |
| `committer_seat`, `reviewer`, `approver` | 30 days |

`approver` signs the decision that lets an operation start, `observer` what it saw of
the result, and `custodian` that the result is kept.

## 2. Prepare the offline machine

- Start Linux from a medium that you trust, with the network cable out and the
  radio off. The ceremony refuses to start while a network route or swap exists.
- Bring four empty media: one for the public files and one for each of the three
  shares. A live ceremony refuses two folders on one medium.
- Format the media of the shares with a file system that has permissions, such as
  ext4. The ceremony refuses a medium that cannot close a file to other accounts,
  such as FAT or exFAT, before it makes the key. The public medium may have either.

## 3. Approve the plan

```bash
synapse identity root plan --request gate-e1/request.json --out plan.json
```

The command prints one line for each certificate, the length of the list of revoked
keys and, last, a digest. Compare the names of the keys with those that `role-key`
printed. The digest is your approval: the next command refuses every other plan.

## 4. Make the root key

```bash
synapse identity root create --plan plan.json --approve DIGEST \
  --public /media/public --share /media/one --share /media/two --share /media/three
```

The root key exists only in the memory of the machine. It is written as three
shares, and any two of them restore it. One share alone says nothing about the
key. Write down the name that the command prints.

Take each share medium out, put it in again, and check two at a time:

```bash
synapse identity root check --share /media/one/root-share-1.json \
  --share /media/two/root-share-2.json
```

Then switch the machine off and keep the shares in three places. If anything went
wrong, start again with empty media; a root key that nobody published harms nobody.

## 5. Publish

Publish `root_trust.v1.json`, `revocations.v1.json` and the certificates, and record
the name of the root key where your users can compare it. That record is what makes
the key trusted; the files alone prove only that they belong together.

`revocations.v1.json` is the list of revoked keys, signed by the root. It is empty
now, and it is needed: without a signed list a verifier cannot know whether a key
was revoked, so it refuses the certificate.

## Sign a document with a role key

```bash
synapse identity role-sign --key ./approver-e1 --in decision.json --out signed.json \
  --payload-type application/vnd.gotm.class-decision.v1+json
synapse identity role-verify --bundle bundle.json --in signed.json \
  --payload-type application/vnd.gotm.class-decision.v1+json
```

`role-sign` signs the RFC 8785 form of a JSON object and prints its SHA-256. The layout
of the file does not matter; a document already in that form is signed byte for byte.
A key made with `--trial` signs a rehearsal, and `role-verify` accepts it only with
`--trial`. The documents of the ceremony itself are refused.

`role-verify` needs no root key and prints the name of the signer. Compare that name
with a record that you trust: a bundle that came with the document proves nothing. The
command does not check the certificate, its last day or the list of revoked keys, and
says so. Both commands exit 0 when done and 2 when they refuse.

## Later certificates

A role key is renewed without a new root key. Bring its request, the root
statement and two shares to an offline machine, prepared as in step 2:

```bash
synapse identity root plan --root root_trust.v1.json --request request.json --out more.json
synapse identity root certify --plan more.json --approve DIGEST --public /media/public \
  --share /media/one/root-share-1.json --share /media/three/root-share-3.json
```

No certificate outlives the root key.

## Revoke a role key

Do this when a machine is lost or a key may be known to others. The new list keeps
every entry of the one in force, so bring that one too:

```bash
synapse identity root plan --root root_trust.v1.json --revocations revocations.v1.json \
  --revoke KEY 'the machine was lost' --out revoke.json
synapse identity root certify --plan revoke.json --approve DIGEST --public /media/public \
  --share /media/one/root-share-1.json --share /media/three/root-share-3.json
```

`KEY` is the full name that `role-key` printed. Repeat `--revoke` for more keys, and
add `--request` to certify the replacement in the same ceremony. The key is revoked
from the start of the plan. Publish the new list in place of the old one at once,
because a verifier knows only the list that it was given.

A root key is not revoked with a list. Make a new one with a higher `--epoch`, and
record its name in place of the old one.

## What this does not do

- A role key is a file. Every program of the same account can read it, so it
  proves the machine and the account, not one agent.
- Two people who each hold one share can make the root key together. Choose the
  places of the shares with that in mind.
- Nothing here delivers the list of revoked keys. A verifier that keeps an old list
  still trusts the key.
