<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Local guardrails

Use guardrails to check text against a policy or replace selected matches before
sharing the text. The rule checks run on the local machine.

```bash
synapse guardrail check --policy "$HOME/.config/synapse-channel/guardrails.json" --input reply.txt --json
synapse guardrail sanitize --input reply.txt --output reply-redacted.txt
synapse guardrail explain
```

The default policy is `$XDG_CONFIG_HOME/synapse-channel/guardrails.json`, or
`~/.config/synapse-channel/guardrails.json` when XDG configuration is unset.
Keep it outside Git repositories and owner-only, with mode `0600` on POSIX.
Policy loading refuses symlinks in the path and multiply linked files. On
Windows it also refuses reparse-point parents. Input comes from a file or
UTF-8 standard input.
Sanitization writes to standard output or to a new private file.

```json
{
  "schema": "synapse.guardrail-policy.v1",
  "name": "outbound",
  "normalize": {"unicode": "NFKC", "strip_zero_width": true, "max_bytes": 1048576},
  "on_error": "fail_closed",
  "checks": [
    {"id": "keywords", "kind": "keywords", "terms": ["internal-only"], "action": "fail"},
    {"id": "tokens", "kind": "secrets", "strictness": "balanced", "action": "fail"},
    {"id": "contacts", "kind": "pii", "entities": ["email", "phone"], "action": "sanitize"}
  ]
}
```

Use a distinct identifier for each check. The policy reader accepts only the
declared fields and local rule kinds. The default Unicode form is NFKC. You can
select NFC or `none`. With `strip_zero_width` enabled, processing removes Unicode
format controls, the combining grapheme joiner and variation selectors.
Line endings become LF. `max_bytes` bounds both the original and
normalised UTF-8 text, with a ceiling of 1 MiB.

| Kind | Options and scope |
| --- | --- |
| `keywords` | `terms` lists case-folded whole words or phrases. |
| `regex` | `pattern` uses Python regex syntax. Validation refuses nested variable repeats. A child interpreter runs in isolated mode with a two-second deadline. Core stops and reaps the child on timeout. Sanitizing patterns must consume text. |
| `url` | `schemes` and `hosts` define the allowlist for URL-shaped tokens. `subdomains` defaults to false and `userinfo` defaults to `deny`. Host checks use IP literals or round-trippable IDNA names. Use explicit schemes on links you want to pass. The check compares host names locally. |
| `secrets` | `strictness` selects `relaxed`, `balanced` or `strict`. All detect curated token shapes and PEM or PGP private-key blocks. Contextual values in assignments, including quoted JSON keys and prefixed environment keys, must reach the length and entropy floor for the selected level. Balanced includes plain `key=`, and strict also includes `password=` and `credential=`. |
| `pii` | `entities` accepts `email`, `phone`, `card`, `iban` and `ip`. Email and phone are shape checks. Cards use length and Luhn, IBANs use registered country lengths and MOD97-10, and IPs use the standard-library parser. |

The IBAN country lengths are pinned to release 101 of the ISO 13616 registry. The checks are
heuristics and their coverage can vary with the formatting of input. [Swift
IBAN Registry](https://www.swift.com/swift-resource/9606/download)

A finding from a `fail` check makes `check` return 2. `flag` and `sanitize`
findings leave a passing verdict in check mode. With `fail_closed`, an
incomplete fail-action check returns 3. Explicit `fail_open` preserves the
outcomes from completed checks. A pass returns 0, and a local policy, input or
output error returns 1.

`sanitize` runs the sanitizing rules. Overlapping matches become one typed
placeholder, such as `[REDACTED_EMAIL]`. Subsequent sanitizing checks treat
findings wholly contained within a typed placeholder as already redacted.
Detectors inspect the full text and also detect findings that join across a
typed placeholder. An incomplete sanitization returns 3 and withholds the output. Run `check` before releasing text if your policy also
contains fail-action rules.

A JSON verdict binds the policy and the exact original and normalised UTF-8
bytes with SHA-256. Each finding reports a type and a zero-based half-open
character range in normalised text. Findings carry only types and offsets.
`explain` shows the policy digest, normalization parameters and check identities.

## Record a verdict

```sh
synapse guardrail check --input reply.txt --record --task publish/send --json
```

`--record` waits for the hub to acknowledge the durable verdict. Use `--uri`
for a different hub, `--name` to override `SYN_IDENTITY`, and `--token-file`
for an owner-only authentication token file. Recording against a task requires
an `operation-evidence` grant for that exact claim. Without `--task`, recording
requires the `evidence` grant for `guardrail` and produces a verdict without
a workflow task binding. The hub stores the bound sender, task, policy and
input digests, outcomes and typed offsets. The Cockpit activity view shows
the outcome. A failed or unconfirmed record returns exit code 3.

The local stdio MCP tool `synapse_guardrail_check` accepts an owner-only policy
path and a text argument. Set `record` and `task_id` to use the same recording
contract and the bridge's hub identity.

## Require a verdict before workflow assignment

Add `"requires": {"guardrail": "pass"}` to the workflow step. The task's
entry in the `workflow run --evidence` file must include
`guardrail_input_digest` with the SHA-256 digest of the exact UTF-8
artifact. Optionally add `guardrail_policy` to the step's `requires`
object and set it to the approved policy digest. The driver assigns the
step only when the latest recorded verdict for the task passes and matches
the required digest or digests.
