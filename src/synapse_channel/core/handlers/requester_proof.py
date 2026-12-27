# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — which key proved the connection that asks
"""Tell a connection that proved its name from one that only holds it.

A hub that trusts a key on first use admits a free name without a proof. The owner of
that name may prove its key later, while the unproven connection still holds the name.
From then on the name has a pin, and the connection that holds it has proven nothing.
A governed request is therefore judged by the connection that sends it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from synapse_channel.core.handlers.identity_contexts import (
        ProvenRequesterContext as ProvenRequesterContext,
    )


def requester_key_id(hub: ProvenRequesterContext, websocket: Any, sender: str) -> str | None:
    """Return the key that proved ``sender`` on this connection, for gate and audit.

    Parameters
    ----------
    hub : ProvenRequesterContext
        The hub that admitted the connection.
    websocket : Any
        The connection the request came on.
    sender : str
        The name the connection is bound to.

    Returns
    -------
    str | None
        The pinned key when this connection proved it, ``"bundle"`` on a hub that
        checks every registration against the operator's trust bundle, and ``None``
        when the connection has proven no key.
    """
    signer = hub.frame_signing.signer(websocket, sender)
    pin = hub.identity_pins.pinned(sender)
    if signer is not None and pin is not None and signer.key_id == pin.key_id:
        return pin.key_id
    return "bundle" if hub.require_identity_binding else None
