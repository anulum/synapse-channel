# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the hub's admission contract for a configured authenticator
"""A configured authenticator must name a quota principal for every connection it admits.

``HubAuthConfig`` accepts any :class:`TokenAuthenticator`, a subclass included. The
hub charges an admitted connection's claims to the principal the authenticator
returns. These tests run a real hub built through ``SynapseHub.from_config`` with an
authenticator that reports success without a principal, and connect a real client:

- the connection is never admitted, no name is bound and no quota principal is set;
- the same hub still refuses a wrong token through its normal denial.
"""

from __future__ import annotations

import asyncio

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import Recorder, running_hub
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.hub_config import HubConfig
from synapse_channel.core.hub_config_auth import HubAuthConfig
from synapse_channel.core.protocol import MessageType


class _PrincipalLessAuthenticator(TokenAuthenticator):
    """A token authenticator that breaks the contract: success without a principal."""

    def authenticate_with_principal(self, token: str, agent: str) -> tuple[bool, str, str | None]:
        """Return the base verdict with the principal removed."""
        ok, reason, _principal = super().authenticate_with_principal(token, agent)
        return ok, reason, None


async def _refused(uri: str, name: str, token: str) -> Recorder:
    """Connect a real client and return what it received once the hub has closed the connection."""
    recorder = Recorder()
    agent = SynapseAgent(
        name, recorder, uri=uri, heartbeat_interval=60.0, verbose=False, token=token
    )
    await asyncio.wait_for(agent.connect(), HANG_GUARD_SECONDS)
    return recorder


async def test_success_without_a_principal_is_never_admitted() -> None:
    """The hub refuses an admission it cannot charge to a principal, and keeps serving."""
    config = HubConfig(auth=HubAuthConfig(authenticator=_PrincipalLessAuthenticator(["secret"])))
    async with running_hub(SynapseHub.from_config(config)) as (hub, uri):
        recorder = await _refused(uri, "P/principal-less", "secret")

        assert not any(m.get("type") == MessageType.WELCOME for m in recorder.messages)
        assert hub.clients.socket_agent == {}
        assert hub.clients.socket_quota_principals == {}

        denied = await _refused(uri, "P/wrong-token", "wrong")

        assert not any(m.get("type") == MessageType.WELCOME for m in denied.messages)
        assert any(m.get("type") == MessageType.AUTH_DENIED for m in denied.messages)
        assert hub.clients.socket_agent == {}
