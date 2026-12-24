<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The verdict of an author no longer approves the author's own work.** The approval gate asked
for an accepted verdict on a SHA-256 subject and did not look who gave it, so one seat could
record a verdict on its own object and approve it. Now at least one accepted, fresh verdict has
to come from a seat that no verdict on this object names as its author. `synapse verdict status`
marks such a verdict as `self-review` and lists under "granted then stale" the approvals that
the gate would refuse today. `--author` names the seat that made the object, not the reviewer:
an integration that names the reviewer there is refused and has to name the real author. Whoever
works alone switches the gate off with `--verdict-gate off`; each approval is then journalled as
a bypass.
