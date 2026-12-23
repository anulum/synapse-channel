<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A release that fixes a vulnerability carries its advisory as a CSAF 2.0
document.** `SECURITY.md` promised this file; now the release build writes it from
a reviewed register, `.github/security-advisories.json`, beside the SBOM, VEX and
lifecycle documents. It calculates the CVSS v3.1 score and the SSVC decision,
and checks the register and the document against the published schemas of OASIS
and FIRST. The register is empty: no advisory has been published so far.
