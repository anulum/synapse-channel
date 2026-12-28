<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**A waiter no longer stops for good when the hub reads its signed registration too
late.** After a stall longer than ten seconds the hub refused the late signature as
if the key were a foreign one, and an unbounded waiter ended with "identity recovery
required". The hub now closes such an attempt with `registration signature expired`
and names the age of the signature, and the client signs in again. A waiter of an
earlier version does so too. The same holds for a key of an operator's trust bundle
that has not itself expired. A missing or forged signature and a foreign key are
refused as before, however late they come.
