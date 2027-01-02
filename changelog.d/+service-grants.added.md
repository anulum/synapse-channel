<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**Let a program answer for a prefix by the operator's file.**
The hub has routed signed `service.call` requests to a program that the
operator grants a prefix, but only Python code could give that grant. Now
`synapse hub --service-grants FILE` names each program with its public key
and prefixes. The owner-only file is read again after every change, so a
grant can be given or withdrawn without a restart. A file that cannot be
used grants nothing. Without the option no prefix is granted, as before.
The lines about service frames now reach the hub's log at the level `INFO`;
they were written to a logger that no command had set up.
