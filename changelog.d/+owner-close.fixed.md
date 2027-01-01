<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**Close a lock connection normally after a completed exchange.**
The client used to cancel its reader first. On the wire this reported an
internal error (1011) even when the operation had succeeded. The client
now allows a peer up to 250 milliseconds to finish the close handshake
within the existing deadline. A silent peer cannot extend that deadline.
The client counts each interval from the start of the attempt. It
refuses to launch a command if the first interval has already elapsed.
A listener that still holds its name without a socket also stops on
close. If a message handler misses a cancellation, the client tries
again after 250 milliseconds and gives the reader time to finish its
own cleanup.
