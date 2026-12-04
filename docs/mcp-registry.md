<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<!-- Commercial license available -->
<!-- © Concepts 1996–2026 Miroslav Šotek. All rights reserved. -->
<!-- © Code 2020–2026 Miroslav Šotek. All rights reserved. -->
<!-- ORCID: 0009-0009-3560-0851 -->
<!-- Contact: www.anulum.li | protoscience@anulum.li -->
<!-- SYNAPSE CHANNEL — signed MCP registry -->

# Signed MCP registry

The registry describes pinned MCP servers and tool descriptors. Inspection
authenticates data; it does not install packages, execute a server, grant a tool,
or change an outbound MCP configuration. Install the `mcp` extra for Ed25519
verification. Supply a local signed registry and an owner-provisioned public-key
trust bundle. No registry URL or automatically trusted signing key is accepted.

```bash
synapse mcp-registry list --registry registry.json --trust-bundle /private/registry-trust.json --json
synapse mcp-registry show filesystem --registry registry.json --trust-bundle /private/registry-trust.json --json
synapse mcp-registry diff --from previous.json --to registry.json --trust-bundle /private/registry-trust.json --json
```

The trust file must be owner-only, have one link, refuse symlink traversal, and
sit outside the active repository. Its shape is the existing version-1 Ed25519
bundle: `{"version": 1, "keys": [{"key_id": "...", "public_key": "..."}]}`.
Each public key is the base64 encoding of 32 raw Ed25519 bytes. A key may carry
`revoked: true`. At most two keys may appear, and at least one must remain usable.
Provision seed trust through an owner-controlled channel; reading the registry
never establishes trust in a key by itself. There is no bundled registry in this
first inspection surface.

## Signed data

A `synapse.mcp-registry.v1` document contains a positive exact integer
`generation`, a nonempty `entries` array, and a `signature` object. Unknown
fields, duplicate JSON keys, floats and out-of-range numbers are refused.
Inputs are capped at 1 MiB and use the existing integer-only RFC 8785 profile.

The first profile caps registries at 128 entries, tool lists at 256 items,
and launch arguments and parameters at 32 items each. Text is capped at 4096
characters; identifiers at 128. Versions use dotted numeric components with
optional prerelease or build suffixes introduced by `-` or `+`; floating tags
are refused.

Each entry has:

- A distinct `name`, `publisher`, `summary`, and optional `notes`.
- A `source` with `kind`, `package`, pinned `version`, `integrity` and
  exec-form `launch` arguments. Kinds are `npm`, `pypi` or `binary`;
  `remote` is reserved and refused. npm integrity uses canonical base64
  SHA-512; PyPI and binary integrity use `sha256:` followed by 64 lowercase
  hex characters.
- A `command_sha256` with `sha256:` and 64 lowercase hex characters and
  `cwd_policy: "empty-dir"`.
- An `env` object with at most 64 `ref:` references and an empty
  `inherit_env` array. Inspection resolves no references.
- `parameters` with distinct names, `kind: "absolute-dir"`, a matching
  `arg: "{name}"` placeholder and a boolean `required`.
- Distinct `tools` with `name`, `descriptor_sha256` using the same digest format, and
  `risk: "read"`, `"write"` or `"network"`.
- A `default_allowed` array containing only distinct, declared read tools.
  Write and network tools cannot become defaults.

The signature has exactly `version: 1`, `algorithm: "ed25519"`, `key_id`
and base64 `value`. Its input is the bytes
`SYNAPSE-CHANNEL:MCP-REGISTRY:v1\0` followed by canonical JSON of the complete
document with only `signature.value` removed. The separator ends in one zero
byte. Signature metadata and any trust announcement are covered.
The content digest is `sha256:` over those canonical JSON bytes, without the
domain prefix. Raw Ed25519 signatures have 64 bytes. An SSHSIG, including a Git
tag signature over the same payload, is refused.

## Accepted generations and rotation

`list` and `show` use owner-only state at
`$XDG_STATE_HOME/synapse/mcp-registry/state.json`, or under
`~/.local/state` when that variable is unset. `--state FILE` selects another
file; choose a dedicated private directory. A nonblocking exclusive local file
lock serializes read, verification and publication. A busy state is refused.

A higher generation must verify under the current effective keys. Acceptance
publishes the generation, digest, canonical registry and effective trust together:
temporary owner-only file, file flush and fsync, atomic rename, then directory
sync on POSIX. The shared directory helper does not provide a directory-fsync
primitive on Windows; native Windows durability is not established by a Linux
run.

An equal generation with the same digest reuses accepted content. An
authenticated equal generation with another digest triggers a fork alarm
(exit `3`) and changes nothing. An older input is ignored: the command returns
the already accepted content, prints a notice on stderr and exits `0`.
Ignored historical input must still have valid static signature encoding and trust
bundle syntax. It is not authenticated against retired keys, promoted to trusted
data or used to change roots.

An optional signed `next_trust_bundle` announces the effective keys for the
same atomic acceptance. For rotation, the current interim key signs a generation
announcing both interim and owner keys. The next generation uses the owner key
and announces only the owner key. Later signatures by the interim key fail.
A generation cannot revoke, remove or replace its own signing key. The retained
key identifier must still name the same public key. Explicitly revoked keys cannot sign
the announcing or later generations. Bootstrap trust remains bound into state;
changing the seed does not silently reset accepted generations.

The state is an owner-controlled local high-water mark, not a hardware rollback
counter. Restoring an old state backup can lose that high-water mark. Same-user
writers with access to owner files are outside the file-permission isolation
boundary. Retain current state through recovery.

`diff` authenticates its first file against the seed. A strictly newer second
generation verifies against the keys announced by the first, or the same seed
when no transition is announced. Older second generations are refused (exit `2`).
An equal generation verifies against the original seed: a newly announced key
cannot authenticate it. Equal authenticated content produces an empty diff;
different authenticated content at the same generation raises a fork alarm
(exit `3`). Supply adjacent verified rotation documents; an incomplete trust
chain is refused. Diff writes no state and is not an acceptance or rollback
operation.

## Outcomes

Successful inspection exits `0`. Invalid data, untrusted signatures, inaccessible
files, missing optional verification dependencies or unavailable state exit `2`.
A generation fork exits `3`. Refusals never echo input content. JSON output stays
on stdout; stale notices and refusal diagnostics stay on stderr.

Python callers receive `RegistryForkError` for an authenticated generation fork.
It retains its `ValueError` base, and `error_code()` classifies it as
`mcp_registry_fork`.

Signature validity authenticates registry content. It does not establish package
safety, executable integrity after installation, descriptor equality at runtime,
or a grant to call a tool. The existing outbound MCP configuration, executable
sealing, tool allowlist and descriptor-pin checks remain separate requirements.
