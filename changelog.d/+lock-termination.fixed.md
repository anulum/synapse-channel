<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**Stop the supervised command when the lock client receives SIGTERM.**
With default POSIX signal handling, `synapse lock` stops its command's
process group, waits for the direct child and attempts to release the
confirmed lease. The parent still observes termination by the same signal.
