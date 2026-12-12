<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Machine-readable setup

`synapse setup` gives an LLM agent a versioned description of what Synapse
needs, a read-only host inspection, an immutable plan, a short-lived
authorization, a fail-closed executor for the initial package-owned Linux
service effects, and strict end-to-end verification. The initial contract is
`synapse-setup.v1`; its first profile is `local-single-user`. The application
receipt carries its own version, `synapse-setup-receipt.v2`, because it adds one
field, `refusal` (below); every other setup document stays `synapse-setup.v1`.

`spec`, `inspect`, `plan`, `authorize`, `verification-plan`, and
`authorize-verification` do not mutate the host. `apply` and `verify` are
separate explicit effect boundaries. `apply` may install or start only the
local hub and exact identity waiter described below. `verify` sends one
directed canary and restarts only the already-managed local hub. Neither command
installs or replaces Python, the package, identity configuration, a terminal,
or a provider process. The JSON Schema is shipped in the installed wheel as
`synapse_channel/schemas/synapse-setup-v1.schema.json`.

## Read the profile contract

```bash
synapse setup spec --profile local-single-user --json
```

The deterministic `spec` document lists every requirement, whether it is
mandatory, the evidence source, and its remedy. The supported operations are
exactly `spec`, `inspect`, `plan`, `authorize`, `apply`, `verification-plan`,
`authorize-verification`, and `verify`.

## Inspect a host

```bash
synapse setup inspect --profile local-single-user --json
```

The `inspection` document reports:

- installed package and version;
- Python executable and version;
- operating system, release, and machine architecture;
- the resolved `synapse` executable;
- resolved project and identity;
- live hub reachability and the identity's durable `-rx` waiter;
- optional systemd availability and the active hub service's read-only
  `MainPID`, when one exists.

The command uses the same identity and hub diagnostics as `synapse doctor`.
On Linux, each systemd query has a two-second deadline and runs with stdin
closed, so inspection leaves any piped input available to the caller.
If the manager cannot answer, the optional `service_manager` check reports
`unavailable`. A `hub_pid` of zero means the probe found no usable PID.
The hub and waiter checks report reachability separately. A missing
`synapse` executable still prevents readiness even if both answer.
With `--json`, stdout contains one inspection or error document. Connection
diagnostics go to stderr.
`--project`, `--id`, and `--uri` select non-secret inputs. A secured hub may use
an existing `SYNAPSE_TOKEN` environment value; the probe never emits it. There
is deliberately no `--token` argument. The URI must use `ws://` or `wss://` and
cannot contain userinfo, a query string, or a fragment.

## Derive an inert plan

```bash
synapse setup plan --profile local-single-user --json
```

`plan` performs a fresh read-only inspection and maps only unmet checks to
package-owned effect identifiers. It accepts no command, arbitrary effect, or
previous inspection document. Every plan binds:

- the complete inspection through `inspection_digest`;
- the package-owned profile through `profile_digest`;
- the credential-free URI, project, and identity through `target`;
- the exact package version, Python executable, Synapse executable, platform,
  and service-manager executable through `generation`;
- every remaining field through `plan_digest`;
- each effect's trigger, disposition, authority, disruption, reversibility,
  verification check, and optional exact restart PID.

`can_apply` is true only for a non-empty plan whose every effect has a supported
adapter and is not blocked. A ready plan has `no_changes_required`; a fully
applicable plan has `authorization_required`; a blocked plan has
`manual_remediation_required`.

Unavailable observations are blocked rather than guessed. Package, Python,
platform, executable-path, and identity changes are also blocked. A missing hub
with no active service PID is a first start with `operator_confirmation`. A hub
effect against an active service carries `operator_restart_authority` and its
exact PID. Waiter establishment carries `operator_confirmation`.

## Authorize one exact plan

Save and review the plan, then confirm its printed digest:

```bash
synapse setup plan --profile local-single-user --json > setup-plan.json
synapse setup authorize \
  --plan ./setup-plan.json \
  --confirm-digest PLAN_DIGEST_FROM_THE_REVIEWED_PLAN \
  --nonce UNIQUE_URL_SAFE_TOKEN_OF_AT_LEAST_22_CHARACTERS \
  --expires-in 300 \
  --json > setup-authorization.json
```

The shell redirections write the files. `authorize` accepts only a regular,
non-symlink plan no larger than 64 KiB. It rejects duplicate JSON keys,
non-finite numbers, altered digests, stale profiles, unknown or blocked effects,
and credential-bearing targets.

The nonce is a replay token, not a credential. It must contain 22–128 URL-safe
letters, digits, `_`, or `-`, and be unique for every authorization. The
lifetime must be 30–900 seconds. The authorization has `read_only: true`,
`can_apply: true`, `single_use_authorization`, and
`consumption_required: true`; it remains inert until passed to `apply`.

When the plan requires a hub restart, add the exact PID already in the plan:

```bash
synapse setup authorize \
  --plan ./setup-plan.json \
  --confirm-digest PLAN_DIGEST_FROM_THE_REVIEWED_PLAN \
  --nonce UNIQUE_URL_SAFE_TOKEN_OF_AT_LEAST_22_CHARACTERS \
  --authorize-restart-pid 4321 \
  --json > setup-authorization.json
```

A different PID, or any PID for a first start, is refused.

## Apply the authorized Linux effects

Review both files, confirm the digest again, and declare any additional process
that must remain alive:

```bash
synapse setup apply \
  --plan ./setup-plan.json \
  --authorization ./setup-authorization.json \
  --confirm-digest PLAN_DIGEST_FROM_THE_REVIEWED_PLAN \
  --protect-pid 12345 \
  --receipt "$PWD/setup-receipt.json" \
  --json
```

`--receipt` must be an absolute path whose parent already exists. A new receipt
is owner-only (`0600`); an existing symlink or non-regular leaf is refused.
`--protect-pid` is repeatable. The executor protects its direct parent
automatically. An authorized restart target cannot simultaneously be a
preservation target.

Immediately before mutation, `apply` takes a non-blocking owner-only host lock,
re-inspects the exact target, and compares the plan-bound generation. A new or
blocked effect, changed executable, package, platform, target, or service
manager, expired or replayed authorization, and absent protected PID all fail
closed. When an authorized effect became satisfied, the receipt says
`already_satisfied` and no command runs for it.

The initial adapter is deliberately narrow:

- Linux with an answering systemd user manager only;
- `establish_local_loopback_hub` atomically installs the package-rendered
  `synapse-hub.service`, then starts it or restarts only its freshly rechecked,
  authorized `MainPID`;
- `establish_identity_waiter` atomically installs `synapse-arm@.service`,
  escapes the exact identity through the generation-adjacent `systemd-escape`,
  and enables only that instance;
- each systemd command runs without a shell, with fixed argv, closed stdin
  and a ten-second subprocess deadline;
- setup directories are traversed component by component without following
  symlink leaves; each managed child directory must be owner-controlled and may
  not be writable by others or by a group shared with other accounts. A
  directory only your private group can write, as Ubuntu's umask 0002 creates
  it, passes (`SECURITY.md`, group-writable paths of your private group);
- existing unit leaves must be bounded, regular, owner-controlled files.

When a required directory is refused, the receipt names it in `refusal`, and
`apply` prints one line on standard error, in both its human and its `--json`
form. `refusal` is `null` on success. Otherwise it holds:

- `path`: the absolute path of the refused directory or component;
- `reason`: the first that holds, in this order: `not_a_directory` (a file or a
  symbolic link where a directory belongs), `foreign_owner` (another user owns
  it), `group_or_world_writable`;
- `mode`: its four-digit octal permission bits, for example `0775`;
- `remedy`: `remove_group_other_write` for a writable directory you own, and
  `none` otherwise. Nothing is ever changed on a directory that already exists.

For example, on a host whose umask 0002 left `~/.local` at mode 0775 and whose
primary group is shared with other accounts:

```text
refused: /home/you/.local is writable by group or others (mode 0775); fix: chmod go-w -- /home/you/.local
```

A directory owned by another user, root included, is never offered a fix, even
when it is also writable.

The owner-only SQLite ledger stores a domain-separated SHA-256 nonce digest,
never the nonce. `BEGIN IMMEDIATE` reserves the nonce and authorization/plan
digests after fresh validation and before the first service-file write. Replay
is refused across processes and connections.

On success, the ledger stores the `applied` receipt digest. On partial failure,
the executor records `failed`, restores prior unit bytes and modes, restores
the prior enabled/active service state, removes only package-created empty
directories, checks protected PIDs again, and records `recovered`. If exact
restoration cannot be proven, the receipt says `recovery_failed` and the ledger
remains `failed`; this is never reported as success.

## Prove strict end-to-end operation

A successful application receipt proves that the executor established and
checked the services. It does not prove that a directed message reaches the
exact waiter or that the hub replays it after restart. Build a fresh
verification plan from all three application documents:

```bash
synapse setup verification-plan \
  --plan ./setup-plan.json \
  --authorization ./setup-authorization.json \
  --application-receipt ./setup-receipt.json \
  --json > setup-verification-plan.json
```

This command validates the original plan, historical authorization, and exact
successful application receipt. It then performs a fresh inspection and binds
the current target, executable generation, application evidence digests, and
active hub PID into `verification_plan_digest`. Any failed or recovered
receipt, changed target or generation, absent waiter, or unavailable hub PID
fails closed.

Review the verification plan and separately authorize its exact restart PID:

```bash
synapse setup authorize-verification \
  --verification-plan ./setup-verification-plan.json \
  --confirm-digest VERIFICATION_PLAN_DIGEST_FROM_THE_REVIEWED_PLAN \
  --nonce A_NEW_UNIQUE_URL_SAFE_TOKEN_OF_AT_LEAST_22_CHARACTERS \
  --expires-in 300 \
  --authorize-restart-pid HUB_PID_FROM_THE_VERIFICATION_PLAN \
  --json > setup-verification-authorization.json
```

Use a new nonce; do not reuse the application nonce. The authorization lasts
30–900 seconds, binds the exact verification plan and PID, and remains inert
until `verify` consumes it.

Run verification only after reviewing both documents. Declare every additional
terminal or provider process that must remain alive; the executor always
protects its direct parent process:

```bash
synapse setup verify \
  --verification-plan ./setup-verification-plan.json \
  --verification-authorization ./setup-verification-authorization.json \
  --confirm-digest VERIFICATION_PLAN_DIGEST_FROM_THE_REVIEWED_PLAN \
  --protect-pid 12345 \
  --receipt "$PWD/setup-verification-receipt.json" \
  --json
```

`verify` takes a non-blocking owner-only host lock and reserves the
authorization before its first write. It then:

- sends a receipt-requested canary to the exact target without including a
  credential or user payload;
- requires the durable chat row and the target waiter's exact
  `mailbox_watermark` ACK;
- restarts only `synapse-hub.service` through fixed argv. Verification's
  systemd queries and restart request each have a ten-second subprocess
  deadline and run with stdin closed;
- requires a different live `MainPID`, a hub history snapshot containing the
  exact canary, and unchanged durable event digests;
- freshly re-inspects the target and bound executable generation;
- checks each protected PID for liveness before and at the documented probe
  checkpoints, including after verification.

These are sampled PID checks, not continuous process monitoring or a bound
process-start identity. They cannot prove uninterrupted lifetime or exclude
PID reuse between checks. The mailbox watermark proves client acceptance,
not that a model read or acted on the canary.

The owner-only verification ledger stores a domain-separated nonce digest,
never the nonce, and rejects replay across processes. A successful receipt has
`outcome: verified`, `ledger_state: verified`, five passing checks, both hub
PIDs, and redacted event digests. A failed probe records `outcome: failed` and
the first stable `failure_code`; it never claims rollback or recovery because
the canary append and authorized restart are deliberate verification effects.
The receipt contains no token or canary payload.

`verify` supports the package-owned local Linux/systemd-user profile and its
local plaintext SQLite event store. A secured local hub may use the existing
`SYNAPSE_TOKEN` environment value; the verifier never emits it. Remote hubs,
SQLCipher stores, containers, macOS launchd, and native Windows services remain
outside this verifier.

`inspect` exits `0` when required checks pass and `1` when inspection completes
but the profile is not ready. Valid planning and authorization output exits `0`.
`apply` exits `0` only for `applied`, `1` after a proven `recovered` failure,
and `2` for a precondition, authorization, receipt, or unrecoverable executor
error. `verify` exits `0` only for `verified`, `1` for a recorded verification
failure, and `2` for an invalid document, rejected precondition, or unavailable
receipt. Consumers should parse `schema_version`, `document_kind`, `code`,
`outcome`, `refusal`, and per-check status, not human text. The strict
verification reads a successful application receipt of either version: a
`synapse-setup.v1` receipt under its own fields, and a `synapse-setup-receipt.v2`
receipt whose `refusal` is `null`.

## Validate output from an installed wheel

<!-- example: illustrates cli-subprocess -->
```python
import json
import subprocess
from importlib.resources import files

from jsonschema import Draft202012Validator

result = subprocess.run(
    ["synapse", "setup", "inspect", "--profile", "local-single-user", "--json"],
    check=False,
    capture_output=True,
    text=True,
)
document = json.loads(result.stdout)
schema_path = files("synapse_channel").joinpath("schemas", "synapse-setup-v1.schema.json")
Draft202012Validator(json.loads(schema_path.read_text())).validate(document)
```

`jsonschema` belongs to this consumer example; the Synapse base installation
does not require it.

## Compatibility and readiness evidence

Consumers must refuse unknown schema or profile versions. Incompatible field
changes require a new schema version. Inspection and plans are evidence, never
permission. Authorization is bounded input for the separate executor, not an
executable script or general capability.

An `applied` receipt is service-application evidence, not strict readiness
evidence. Consumers that require end-to-end readiness must require a valid
`verified` receipt from the exact plan lineage. macOS launchd, native Windows
services, containers, remote hubs, encrypted event stores, secret provisioning,
package replacement, and identity persistence remain unsupported by this
executor and verifier.
