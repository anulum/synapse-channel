<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Change log

Entries describe source changes and their maintained acceptance scenarios.
They do not qualify an arbitrary VSIX or Marketplace version: that requires
the exact packaged artifact and recorded editor-host run. Unreleased changes
remain separate from the historical version entries below.

## Unreleased

- Give Git ten seconds instead of one to name the worktree of a file that is
  claimed or released. On a busy machine one second was not always enough, and
  the claim was refused as if the file lay outside every workspace. A Git that
  does not answer at all is now named as the reason.
- Name the lease's fencing epoch when releasing the active file's claim.
  - The editor remembers the epoch from its own `claim_granted` or
    `handoff_granted`, never from a state snapshot.
  - A hub started with `--require-fencing-epoch` refuses epoch-less releases.
    `--team-secure` and `--secure` force that flag.
  - The maintained Extension Host acceptance scenario uses such a hub.
- Require VS Code 1.101 or newer for its Node 22 extension host; build with
  Node 22.12 or newer and the current VSIX packaging tools.
- Add a read-only coordination evidence view that distinguishes self-attested
  approval and release-receipt claims, pending relay quorum, mailbox backlog,
  consume-liveness, retained delivery failures, and connection freshness.
- Add explicit evidence refresh and a versioned read-only extension API for
  integration consumers.
- Extend real token-gated Extension Host acceptance through ledger-claim,
  retained-delivery, authentication-failure, reconnect, command, and rendered
  tree-item paths.
- Take a hub's wire version below one for a missing one, as the hub and the Python
  client do. The editor refuses such a hub as too old, as before.

## 0.3.0

- Add distinct own/other gutter and overview-ruler claim markers with hover
  ownership and non-colour shape cues.
- Add exact semantic-symbol scope without false whole-file fallback.
- Add strict protocol-v2 decoding, compatibility negotiation, freshness state,
  bounded reconnect, and terminal authentication/identity failure handling.
- Add canonical multi-root claim identity and exact per-file release.
- Add per-hub SecretStorage reconnect ordering and real two-hub Extension Host
  acceptance.
- Add reproducible VSIX packaging and Marketplace/Open VSX package validation.

## 0.2.0

- Add one SecretStorage credential per canonical hub URI.
- Refuse non-loopback plaintext WebSocket connections.
- Split authentication and controller responsibilities into focused modules.

## 0.1.0

- Add the status bar, shared board, current-file claim/release commands, and the
  first installable VSIX preview.
