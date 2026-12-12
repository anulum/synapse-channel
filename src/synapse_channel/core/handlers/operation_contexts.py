# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — operation contexts
"""Static capabilities for operation attempts, level changes, stops and triggers."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Any, Protocol

    from synapse_channel.core.acl import AclPolicy
    from synapse_channel.core.handler_context import HandlerContext
    from synapse_channel.core.operation_records import OperationLedger
    from synapse_channel.core.persistence import EventStore
    from synapse_channel.core.role_grants import RoleGrants
    from synapse_channel.core.state import SynapseState
    from synapse_channel.core.state_transaction import SerializedStateMutationActor
    from synapse_channel.core.verdict_hub import VerdictHubPolicy

    class OperationAttemptContext(HandlerContext, Protocol):
        """Capabilities the attempt handler consumes beyond the shared ones."""

        @property
        def state(self) -> SynapseState:
            """Return the live claim state."""
            ...

        @property
        def verdict_policy(self) -> VerdictHubPolicy:
            """Return this hub's verdict rules."""
            ...

        @property
        def operation_records(self) -> OperationLedger:
            """Return the declared operations and their attempts."""
            ...

        @property
        def ladder_enabled(self) -> bool:
            """Return whether ``--ladder`` refuses an automated approval at A1."""
            ...

    class LevelLowerContext(HandlerContext, Protocol):
        """Capabilities the step-down handler consumes beyond the shared ones."""

        @property
        def operation_records(self) -> OperationLedger:
            """Return the declared operations, their attempts, stops and levels."""
            ...

    class LevelRaiseContext(HandlerContext, Protocol):
        """Capabilities the raise handlers consume beyond the shared ones."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the loaded access file, or ``None``."""
            ...

        @property
        def role_grants(self) -> RoleGrants | None:
            """Return the role grants, which tell a person from an automated role."""
            ...

        @property
        def operation_records(self) -> OperationLedger:
            """Return the declared operations, their attempts, stops and levels."""
            ...

    class OperationLevelContext(HandlerContext, Protocol):
        """Capabilities the level handler consumes beyond the shared ones."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the loaded access file, or ``None``."""
            ...

        @property
        def operation_records(self) -> OperationLedger:
            """Return the declared operations, their attempts, stops and levels."""
            ...

        @property
        def ladder_enabled(self) -> bool:
            """Return whether ``--ladder on`` routes every raise through judgement."""
            ...

        @property
        def role_grants(self) -> RoleGrants | None:
            """Return the role grants that tell a person from an automated identity."""
            ...

    class OperationRecordContext(Protocol):
        """Capabilities consumed by the operation record handler."""

        @property
        def journal(self) -> EventStore | None:
            """Return the hub journal, or ``None`` when the hub keeps none."""
            ...

        @property
        def state(self) -> SynapseState:
            """Return the live claim state."""
            ...

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the loaded ACL policy, or ``None``."""
            ...

        @property
        def operation_records(self) -> OperationLedger:
            """Return the declared operations restored from the journal."""
            ...

        @property
        def state_mutations(self) -> SerializedStateMutationActor:
            """Return the hub's single mutation actor."""
            ...

        @property
        def ladder_enabled(self) -> bool:
            """Return whether ``--ladder`` is on, which lets an incorrect acceptance trigger."""
            ...

        async def send_json(self, websocket: Any, frame: dict[str, Any]) -> None:
            """Send one frame to one socket."""
            ...

        def system(self, payload: str, **fields: Any) -> dict[str, Any]:
            """Build one hub frame."""
            ...

    class OperationStateContext(Protocol):
        """Capabilities the state handler consumes."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the loaded ACL policy, or ``None``."""
            ...

        @property
        def operation_records(self) -> OperationLedger:
            """Return the declared operations and their attempts."""
            ...

        async def send_json(self, websocket: Any, frame: dict[str, Any]) -> None:
            """Send one frame to one socket."""
            ...

        def system(self, payload: str, **fields: Any) -> dict[str, Any]:
            """Build one hub frame."""
            ...

    class OperationStopContext(HandlerContext, Protocol):
        """Capabilities the stop and resume handlers consume beyond the shared ones."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the loaded access file, or ``None``."""
            ...

        @property
        def operation_records(self) -> OperationLedger:
            """Return the declared operations, their attempts and the stops."""
            ...

    class TriggerWatchContext(Protocol):
        """What the watcher reads of the hub."""

        @property
        def journal(self) -> EventStore | None:
            """Return the hub's journal, or ``None``."""
            ...

        @property
        def operation_records(self) -> OperationLedger:
            """Return the declared operations, their attempts, stops and levels."""
            ...

        @property
        def state_mutations(self) -> SerializedStateMutationActor:
            """Return the actor whose lock orders every durable mutation."""
            ...

        @property
        def stop_bound_seconds(self) -> float:
            """Return the seconds a stop may stay ``stop requested``."""
            ...

        @property
        def ladder_enabled(self) -> bool:
            """Return whether ``--ladder`` is on; the watcher runs only then."""
            ...
