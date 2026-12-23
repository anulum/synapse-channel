<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**`synapse identity keygen --hybrid --dry-run` says what is missing when OpenSSL offers
no Ed25519 or ML-DSA.** With an OpenSSL configuration that allows approved algorithms
only, but does not load their provider, the command ended in a traceback. It now prints
one line and returns exit code 2, as it does for an OpenSSL that is too old. Nothing is
written in either case.
