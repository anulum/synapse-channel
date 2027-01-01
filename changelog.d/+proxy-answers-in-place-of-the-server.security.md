<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2027 Miroslav Šotek. All rights reserved.
© Code 2020–2027 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->
The reviewed pins of the Pi host take `https-proxy-agent` 7.0.7 and 9.1.2 for
GHSA-vm7h-wv5r-wjv6 (high): an HTTPS proxy that answered the tunnel request with
something other than an error could reply in place of the server behind it, without
a certificate check. If you use the Pi extension from the source checkout, run
`npm ci --ignore-scripts` and `tools/sync_pi_dependency_pins.py` again. The Python
wheel does not contain the package.
