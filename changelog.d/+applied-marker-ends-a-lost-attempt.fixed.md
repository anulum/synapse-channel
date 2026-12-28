<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**An effect that landed ends the attempt of a lost worker by its own marker.** When a
worker had moved the branch together with the attempt's `applied` marker and stopped
before it reported, `synapse operation seal` sealed nothing, and the attempt had no end.
The only way out was to remove the true marker with `unmark` and to put a `sealed` one in
its place. `seal` now records the `applied` marker that it finds, which ends the attempt
as applied, and `unmark` leaves the marker where it is until a row of the journal has
ended the attempt. A judge can then refuse the attempt, or admit it after a new
observation.
