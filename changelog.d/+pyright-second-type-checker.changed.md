<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**pyright checks the package beside mypy.** CI runs pyright 1.1.414 in standard
mode over `src/`, installed from the integrity-hashed lock in `.github/pyright/`
with no install scripts; Dependabot proposes its updates monthly. Its first run
reported 245 findings, all fixed without an ignore. `Protocol` methods that
return a value are now abstract, so a class that inherits such a protocol and
leaves one out fails when it is instantiated instead of returning `None`. Setup
refusals carry their closed set of codes in the new attribute `refusal`; `code`
keeps its value.

`synapse_channel.a2a_http_handler.A2AHTTPHandler.log_message` calls its first parameter
`format`, as the standard library does, no longer `_format`. Only a call that names the
parameter has to change.
