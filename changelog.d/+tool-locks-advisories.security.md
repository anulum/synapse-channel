<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**The locks of three development tools leave releases with published advisories.**
The reviewed pins of the Pi host move to Undici 8.14.1, minimatch 11.0.27 and
brace-expansion 5.1.6; the older Undici checked some certificates wrongly
(GHSA-fgj4-8x8v-fqhm, GHSA-5p8q-mfqp-v63m). semver 7.8.6 (GHSA-rfgr-cjwv-66j6) is
now really installed there: 0.99.79 named it in the lock, but Pi's own shrinkwrap
kept 7.8.5. The check of the pins now refuses every package that differs from the lock. The Markdown linter takes markdown-it
15.2.1 (GHSA-fr4w-pm8g-6jv6) and the packager of the editor extension minimatch
11.0.23 (GHSA-69rp-mmxg-f33g). None of these packages is part of the Python package
or of the extension.
