<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The `docs` extra takes only the repaired `pymdown-extensions`.** Versions 5.0 to 13.1.2 can be brought to a standstill by a crafted code fence (GHSA-c48q-f8xx-rh7r). The extra got such a version on Python 3.11.0 to 3.11.4, because the repaired 14.0 needs Python 3.11.5. It now asks for 14.0 or newer, so an installation with this extra on the older interpreters is refused. The package itself still runs on every Python 3.11.
