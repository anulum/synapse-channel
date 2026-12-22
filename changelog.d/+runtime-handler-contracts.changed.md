<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
SYNAPSE CHANNEL — news fragment
-->

**Internal handler contracts are now runtime protocols with abstract members.** Eleven
modules kept them inside `if TYPE_CHECKING:` blocks, where no test could reach them. A
test now compares each handler contract with a real hub, and the coverage gate counts
these definitions. Dispatch still imports none of them.

Two contracts now call the parameter `data`, as the hub does, no longer `frame`:
`synapse_channel.core.handlers.operation_contexts.OperationRecordContext.send_json` and
`synapse_channel.core.handlers.operation_contexts.OperationStateContext.send_json`. An
implementation of either contract has to rename it.
