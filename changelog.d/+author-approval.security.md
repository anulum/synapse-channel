<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**An author can no longer approve the own object.** Since 0.99.82 the approval gate asks
for an accepted verdict by a seat that is not an author of the object, but it still took
the approval itself from an author. It now refuses an approver whom a counted verdict on
the object names with `--author`, and answers `the approver is an author of the subject`.
The reviewer may approve, so two seats are enough. `synapse verdict status` lists earlier
approvals of that kind under `granted_then_stale`, and no operation attempt rests on them.
Rejections by an author stay possible. Whoever works alone uses `--verdict-gate off`, which
journals each approval as a bypass.
