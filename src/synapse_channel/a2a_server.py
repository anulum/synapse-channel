# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Agent2Agent bridge orchestration
"""Agent2Agent bridge orchestration for SYNAPSE.

This module owns task creation, SYNAPSE correlation, JSON-RPC dispatch, lifecycle
state, timeout handling, subscriptions, and task-store coordination. The stdlib
HTTP edge and push delivery helpers live in focused sibling modules.
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
import uuid
from collections.abc import Callable, Coroutine, Sequence
from concurrent.futures import CancelledError as FutureCancelledError
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import replace
from typing import TYPE_CHECKING, Any, ClassVar

from synapse_channel import a2a_errors
from synapse_channel.a2a import JsonMap
from synapse_channel.a2a_access import A2AAccessPolicy
from synapse_channel.a2a_events import A2ATaskEvents
from synapse_channel.a2a_http_protocol import (
    endpoint_authorities,
    non_negative_int,
)
from synapse_channel.a2a_outcome import protocol_observation
from synapse_channel.a2a_push import A2APushNotifier, PushDeliverer, http_push_deliverer
from synapse_channel.a2a_push_delivery import (
    DEFAULT_PUSH_RETRY_DELAYS_SECONDS,
    Clock,
    Sleeper,
    validate_retry_delays,
)
from synapse_channel.a2a_rpc import dispatch_json_rpc
from synapse_channel.a2a_runtime import build_a2a_runtime
from synapse_channel.a2a_store import A2ATaskStore
from synapse_channel.a2a_task_flow import (
    build_working_task,
    exact_project_seat,
    resolve_target,
)
from synapse_channel.a2a_task_flow import (
    prepare_continuation as prepare_continuation,
)
from synapse_channel.a2a_task_flow import (
    stored_task_target as stored_task_target,
)
from synapse_channel.a2a_task_flow import (
    user_status_message as user_status_message,
)
from synapse_channel.a2a_validation import (
    OPEN_TASK_STATES,
    TERMINAL_TASK_STATES,
    validate_bridge_id,
    validate_message_parts,
    validate_webhook_url,
)
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.numeric_coercion import safe_float

if TYPE_CHECKING:
    from websockets.asyncio.client import ClientConnection


def _agent_card_http_authorities(agent_card: JsonMap) -> tuple[str, ...]:
    """Derive exact authorities from advertised HTTP+JSON interfaces."""
    interfaces = agent_card.get("supportedInterfaces")
    authorities: list[str] = []
    urls: list[str] = []
    if isinstance(interfaces, list):
        for interface in interfaces:
            if not isinstance(interface, dict):
                continue
            if str(interface.get("protocolBinding") or "").upper() != "HTTP+JSON":
                continue
            url = interface.get("url")
            if not isinstance(url, str) or not url.strip():
                raise ValueError("an advertised HTTP+JSON interface requires an endpoint URL")
            urls.append(url)
    legacy_url = agent_card.get("url")
    if isinstance(legacy_url, str) and legacy_url.strip():
        urls.append(legacy_url)
    for url in urls:
        for authority in endpoint_authorities(url):
            if authority not in authorities:
                authorities.append(authority)
    return tuple(authorities)


class SynapseAgentRuntime:
    """Background event-loop owner for a live ``SynapseAgent`` connection."""

    def __init__(
        self,
        agent: SynapseAgent,
        *,
        operation_timeout_seconds: float = 30.0,
    ) -> None:
        if not math.isfinite(operation_timeout_seconds) or operation_timeout_seconds <= 0.0:
            raise ValueError("operation_timeout_seconds must be finite and > 0")
        self.agent = agent
        self.operation_timeout_seconds = float(operation_timeout_seconds)
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="synapse-a2a", daemon=True)

    def _run_loop(self) -> None:
        """Run the bridge event loop forever."""
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def start(self, *, ready_timeout: float = 5.0) -> bool:
        """Start the agent connection and wait for the hub welcome."""
        self._thread.start()
        asyncio.run_coroutine_threadsafe(self.agent.connect(), self.loop)
        ready = asyncio.run_coroutine_threadsafe(
            self.agent.wait_until_ready(timeout=ready_timeout), self.loop
        )
        return bool(ready.result(timeout=max(ready_timeout + 1.0, 1.0)))

    def run(
        self,
        coro: Coroutine[Any, Any, Any],
        *,
        timeout_seconds: float | None = None,
    ) -> Any:
        """Run one coroutine within the runtime and optional caller deadline."""
        timeout = self.operation_timeout_seconds
        if timeout_seconds is not None:
            if not math.isfinite(timeout_seconds) or timeout_seconds <= 0.0:
                coro.close()
                raise TimeoutError("A2A operation timed out")
            timeout = min(timeout, timeout_seconds)
        submitted = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return submitted.result(timeout=timeout)
        except FutureTimeoutError:
            submitted.cancel()
            raise TimeoutError("A2A operation timed out") from None

    def stop(self) -> None:
        """Drain private tasks and close the client transport before stopping its loop."""
        self.agent.running = False
        if self.loop.is_closed():
            return
        if not self.loop.is_running():
            self.loop.close()
            return
        connection = self.agent.connection
        drained = asyncio.run_coroutine_threadsafe(self._drain(), self.loop)
        try:
            drained.result(timeout=2.0)
        except FutureTimeoutError:
            # A cancelled cross-thread future doesn't join the loop's task.
            # Settle the transport and cancellations on the owning loop.
            drained.cancel()
            recovered = asyncio.run_coroutine_threadsafe(
                self._finish_timed_out_drain(connection), self.loop
            )
            try:
                recovered.result(timeout=2.0)
            except (FutureTimeoutError, FutureCancelledError):
                recovered.cancel()
        if self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=5.0)
        if self._thread.is_alive() or self.loop.is_running():
            return
        if not self.loop.is_closed():
            self.loop.close()

    async def _drain(self) -> None:
        """Retain the socket even if cancellation interrupts the SDK close handshake."""
        connection = self.agent.connection
        await self._cancel_pending_tasks()
        await self._settle_transport(connection)
        await asyncio.get_running_loop().shutdown_asyncgens()

    async def _finish_timed_out_drain(self, connection: ClientConnection | None) -> None:
        """Close TCP and give cancelled tasks time to settle before loop shutdown."""
        if connection is None:
            connection = self.agent.connection
        await asyncio.sleep(0)
        await self._settle_transport(connection)
        await self._cancel_pending_tasks()
        await asyncio.get_running_loop().shutdown_asyncgens()

    @staticmethod
    async def _settle_transport(connection: ClientConnection | None) -> None:
        """Join TCP teardown on the owning loop, aborting an unfinished handshake."""
        if connection is not None:
            connection.transport.abort()
            await connection.wait_closed()

    @staticmethod
    async def _cancel_pending_tasks() -> None:
        """Cancel and await every task owned by the private agent loop."""
        current = asyncio.current_task()
        pending = [task for task in asyncio.all_tasks() if task is not current]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


class A2ABridge:
    """Translate A2A HTTP operations into SYNAPSE operations.

    Notes
    -----
    A production bridge forwards every send into SYNAPSE. Canned official TCK
    residual answers exist only in the separate
    :class:`synapse_channel.a2a_conformance_backend.ConformanceA2ABridge`,
    selected once at start; message ids, metadata and send configuration
    cannot switch them on.
    """

    conformance_backend: ClassVar[bool] = False
    """Whether this bridge class answers TCK residual scenarios without forwarding."""

    def __init__(
        self,
        *,
        agent: Any,
        agent_card: JsonMap,
        target: str,
        store: A2ATaskStore | None = None,
        submit: Callable[..., Any] | None = None,
        push_deliverer: PushDeliverer | None = None,
        push_retry_delays_seconds: Sequence[float] = DEFAULT_PUSH_RETRY_DELAYS_SECONDS,
        push_sleep: Sleeper = time.sleep,
        push_clock: Clock = time.time,
        auth_token: str | None = None,
        allowed_origins: Sequence[str] = (),
        allowed_authorities: Sequence[str] | None = None,
        task_timeout_seconds: float = 300.0,
        subscribe_wait_seconds: float = 0.0,
        target_allow: Sequence[str] = (),
    ) -> None:
        self.agent_card = agent_card
        self.target = target
        if isinstance(target_allow, (str, bytes)) or any(
            not isinstance(item, str) or not exact_project_seat(item) for item in target_allow
        ):
            raise ValueError("target_allow must list exact PROJECT/seat values")
        self.target_allow = tuple(target_allow)
        self.store = store or A2ATaskStore()
        self._submit = submit
        self._notifier = A2APushNotifier(
            store=self.store,
            deliverer=push_deliverer or http_push_deliverer,
            retry_delays_seconds=validate_retry_delays(push_retry_delays_seconds),
            sleep=push_sleep,
            clock=push_clock,
            create_config=self.create_push_notification_config,
        )
        authority_source = (
            _agent_card_http_authorities(agent_card)
            if allowed_authorities is None
            else allowed_authorities
        )
        origins, authorities = A2AAccessPolicy.normalised(allowed_origins, authority_source)
        self._access = A2AAccessPolicy(
            auth_token=auth_token,
            allowed_origins=origins,
            allowed_authorities=authorities,
        )
        self.task_timeout_seconds = max(task_timeout_seconds, 0.0)
        self.subscribe_wait_seconds = max(subscribe_wait_seconds, 0.0)
        # Durable event history is shared with the task store so a restarted
        # bridge can replay prior lifecycle snapshots for open tasks.
        self._events = A2ATaskEvents(durable_store=self.store)
        self._task_creation_lock = threading.RLock()
        runtime = build_a2a_runtime(
            agent=agent,
            store=self.store,
            run=self._run,
            write_status=self._set_task_status,
            publish=self._publish_task_update,
        )
        self._correlator = runtime.correlator
        self.execution = runtime.execution
        self._recover_stale_open_tasks(now=time.time())

    @property
    def agent(self) -> Any:
        """Return the agent the next forward calls."""
        return self._correlator.agent

    @agent.setter
    def agent(self, agent: Any) -> None:
        """Use ``agent`` for the next forward."""
        self._correlator.agent = agent

    @property
    def auth_token(self) -> str | None:
        """Return the bearer token checked on each request."""
        return self._access.auth_token

    @property
    def allowed_origins(self) -> tuple[str, ...]:
        """Return the Origin allow-list checked on each request."""
        return self._access.allowed_origins

    @property
    def allowed_authorities(self) -> tuple[str, ...]:
        """Return the Host authorities checked on each request."""
        return self._access.allowed_authorities

    @allowed_authorities.setter
    def allowed_authorities(self, allowed_authorities: Any) -> None:
        """Store ``allowed_authorities`` as given for the next request."""
        self._access = replace(self._access, allowed_authorities=allowed_authorities)

    def _gc_retained_tasks(self, *, now: float | None = None) -> list[str]:
        """Prune expired terminal tasks and drop bridge-local indexes."""
        removed = self.store.prune_expired(now=time.time() if now is None else now)
        if not removed:
            return []
        for task_id in removed:
            self._correlator.remove_pending(task_id)
        self._events.drop(removed)
        return removed

    def _run(
        self,
        coro: Coroutine[Any, Any, Any],
        *,
        timeout_seconds: float | None = None,
    ) -> Any:
        """Run ``coro`` through the submitter and propagate a caller deadline."""
        if self._submit is not None:
            if timeout_seconds is not None:
                return self._submit(coro, timeout_seconds=timeout_seconds)
            return self._submit(coro)
        if timeout_seconds is not None:
            return asyncio.run(asyncio.wait_for(coro, timeout=timeout_seconds))
        return asyncio.run(coro)

    def create_working_task(
        self,
        message: JsonMap,
        *,
        target: str | None = None,
        operation_timeout_seconds: float | None = None,
    ) -> JsonMap:
        """Create a working A2A task and forward the request into SYNAPSE."""
        with self._task_creation_lock:
            self._gc_retained_tasks()
            raw_task_id = message.get("taskId")
            raw_context_id = message.get("contextId")
            validate_bridge_id(raw_task_id, field="taskId")
            validate_bridge_id(raw_context_id, field="contextId")
            task_id = str(raw_task_id or uuid.uuid4())
            context_id = str(raw_context_id or uuid.uuid4())
            if raw_task_id is not None and self.store.get(task_id) is not None:
                raise a2a_errors.A2AConflictError("message.taskId already exists")
            resolved_target = resolve_target(
                message,
                default=target or self.target,
                allow=self.target_allow,
            )
            task = build_working_task(
                message,
                task_id=task_id,
                context_id=context_id,
                target=resolved_target,
                now=time.time(),
            )
            # The task id is reserved once its working state is durable; the
            # slow hand-off then runs without blocking unrelated task creation.
            prepared = self.execution.prepare(task, message, target=resolved_target)
        return self.execution.forward_prepared(
            prepared, operation_timeout_seconds=operation_timeout_seconds
        )

    def create_completed_task(self, message: JsonMap, *, target: str | None = None) -> JsonMap:
        """Create a task for compatibility with older callers."""
        return self.create_working_task(message, target=target)

    def send_message(
        self,
        payload: JsonMap,
        *,
        protocol_version: str | None = None,
        operation_timeout_seconds: float | None = None,
    ) -> JsonMap:
        """Handle an A2A ``message:send`` request.

        A working Task is returned and the message is forwarded into SYNAPSE.
        Only the separate conformance bridge, chosen at start, answers
        official TCK residual scenarios with canned results; request content
        alone can never select that path.
        """
        message, configuration = self._validated_send_inputs(payload)
        answer = self._conformance_answer(payload, message, configuration)
        if answer is not None:
            return answer
        task = self._send_message_task(
            protocol_version=protocol_version,
            message=message,
            operation_timeout_seconds=operation_timeout_seconds,
        )
        self._notifier.store_request_config(payload, task_id=str(task["id"]))
        return {"task": task}

    def stream_message(self, payload: JsonMap, *, protocol_version: str | None = None) -> JsonMap:
        """Handle an A2A ``message:stream`` request as an immediate lifecycle stream.

        Scenario answers follow the same start-time rule as :meth:`send_message`.
        """
        message, configuration = self._validated_send_inputs(payload)
        answer = self._conformance_answer(payload, message, configuration)
        if answer is not None:
            return answer
        task = self._send_message_task(
            protocol_version=protocol_version,
            message=message,
        )
        self._notifier.store_request_config(payload, task_id=str(task["id"]))
        return {"task": task}

    def _conformance_answer(
        self, payload: JsonMap, message: JsonMap, configuration: JsonMap | None
    ) -> JsonMap | None:
        """Return no canned answer: a production bridge forwards every send.

        :class:`~synapse_channel.a2a_conformance_backend.ConformanceA2ABridge`
        overrides this hook for an explicit conformance run.
        """
        return None

    def _validated_send_inputs(self, payload: JsonMap) -> tuple[JsonMap, JsonMap | None]:
        """Validate the send envelope and return ``(message, configuration)``."""
        message = payload.get("message")
        if not isinstance(message, dict):
            raise a2a_errors.A2AValidationError("message must be an object")
        if not message.get("messageId"):
            raise a2a_errors.A2AValidationError("message.messageId is required")
        if message.get("role") != "ROLE_USER":
            raise a2a_errors.A2AValidationError("message.role must be ROLE_USER")
        validate_message_parts(message.get("parts"))
        validate_bridge_id(message.get("taskId"), field="taskId")
        validate_bridge_id(message.get("contextId"), field="contextId")
        configuration = payload.get("configuration")
        if configuration is not None and not isinstance(configuration, dict):
            raise a2a_errors.A2AValidationError("configuration must be an object")
        return message, configuration if isinstance(configuration, dict) else None

    def _send_message_task(
        self,
        *,
        protocol_version: str | None = None,
        message: JsonMap,
        operation_timeout_seconds: float | None = None,
    ) -> JsonMap:
        """Create the working task for an already validated send message."""
        task_id = message.get("taskId")
        existing = self.store.get(str(task_id)) if task_id is not None else None
        if protocol_version == "1.0" and task_id is not None:
            if existing is None:
                raise a2a_errors.A2ANotFoundError(f"Unknown task: {task_id}")
            return self._continue_working_task(
                existing,
                message,
                operation_timeout_seconds=operation_timeout_seconds,
            )
        if task_id is not None and existing is not None:
            raise a2a_errors.A2AConflictError("message.taskId already exists")
        return self.create_working_task(
            message,
            operation_timeout_seconds=operation_timeout_seconds,
        )

    def _continue_working_task(
        self,
        task: JsonMap,
        message: JsonMap,
        *,
        operation_timeout_seconds: float | None = None,
    ) -> JsonMap:
        """Continue a non-terminal task under A2A 1.0 task-id semantics."""
        stored = self.execution.send(
            task,
            message,
            target=self.target,
            operation_timeout_seconds=operation_timeout_seconds,
            continue_existing=True,
        )
        self._notifier.deliver_all(stored)
        return stored

    def _store_request_push_config(self, payload: JsonMap, *, task_id: str) -> JsonMap | None:
        """Forward one send-time push config to the notifier.

        The conformance bridge calls this name, and that module is outside
        this move, so the name stays as one forwarding line.
        """
        return self._notifier.store_request_config(payload, task_id=task_id)

    def _set_task_status(
        self,
        task: JsonMap,
        *,
        state: str,
        message: JsonMap | None = None,
        publish: bool = True,
    ) -> JsonMap:
        """Persist a detached protocol state and its scoped execution observation."""
        task = protocol_observation(task, state)
        status: JsonMap = {"state": state}
        if message is not None:
            status["message"] = message
        task["status"] = status
        # protocol_observation always attaches a detached metadata dict.
        task["metadata"]["updatedAt"] = time.time()
        stored = self.store.put(task)
        if publish:
            self._publish_task_update(stored)
        return stored

    def _publish_task_update(self, task: JsonMap, *, deliver_push: bool = True) -> None:
        """Publish one task update to local subscribers and configured webhooks."""
        self._events.publish(str(task["id"]), task)
        if deliver_push:
            self._notifier.deliver_all(task)

    def handle_synapse_frame(self, data: JsonMap) -> None:
        """Correlate an inbound SYNAPSE chat frame to an open A2A task."""
        self._correlator.handle_frame(data)

    def expire_timed_out_tasks(self, *, now: float | None = None) -> list[JsonMap]:
        """Fail open tasks whose reply deadline has elapsed."""
        return self._fail_stale_open_tasks(
            now=time.time() if now is None else now,
            detail="Timed out waiting for correlated SYNAPSE reply.",
        )

    def _recover_stale_open_tasks(self, *, now: float) -> list[JsonMap]:
        """Fail persisted open tasks that were stale before bridge startup."""
        return self._fail_stale_open_tasks(
            now=now,
            detail="Recovered stale A2A task from persisted bridge state.",
        )

    def _fail_stale_open_tasks(self, *, now: float, detail: str) -> list[JsonMap]:
        """Fail open tasks older than the configured timeout."""
        if self.task_timeout_seconds <= 0.0:
            return []
        failed: list[JsonMap] = []
        with self._correlator.lock:
            for task in self.store.list_tasks():
                status = task.get("status", {})
                if not isinstance(status, dict) or status.get("state") not in OPEN_TASK_STATES:
                    continue
                metadata = task.get("metadata", {})
                updated_at = 0.0
                if isinstance(metadata, dict):
                    # Unusable timestamps are stale; they cannot bypass the timeout.
                    updated_at = safe_float(
                        metadata.get("updatedAt") or metadata.get("createdAt") or 0.0,
                        default=0.0,
                    )
                if now - updated_at < self.task_timeout_seconds:
                    continue
                task_id = str(task["id"])
                message = {
                    "messageId": str(uuid.uuid4()),
                    "role": "ROLE_AGENT",
                    "parts": [{"text": detail, "mediaType": "text/plain"}],
                }
                self._correlator.remove_pending(task_id)
                failed.append(
                    self._set_task_status(
                        task, state="TASK_STATE_FAILED", message=message, publish=False
                    )
                )
        for stored in failed:
            self._publish_task_update(stored)
        return failed

    def list_tasks(
        self,
        *,
        state: str | None = None,
        page_size: int | None = None,
        page_token: str | None = None,
    ) -> JsonMap:
        """Return an A2A task-list response."""
        self._gc_retained_tasks()
        tasks = self.store.list_tasks(state=state)
        total = len(tasks)
        start = non_negative_int(page_token, default=0)
        if page_size is None:
            page_size = total
        page_size = max(page_size, 0)
        end = start + page_size
        page = tasks[start:end]
        next_page_token = str(end) if end < total else ""
        return {
            "tasks": page,
            "nextPageToken": next_page_token,
            "pageSize": len(page),
            "totalSize": total,
        }

    def get_task(self, task_id: str, *, history_length: int | None = None) -> JsonMap | None:
        """Return one A2A task by id."""
        self._gc_retained_tasks()
        task = self.store.get(task_id)
        if task is None or history_length is None:
            return task
        trimmed = dict(task)
        history = task.get("history")
        if isinstance(history, list):
            trimmed["history"] = history[-history_length:] if history_length > 0 else []
        return trimmed

    def cancel_task(self, task_id: str) -> JsonMap | None:
        """Cancel a stored A2A task."""
        with self._correlator.lock:
            task = self.store.get(task_id)
            if task is None:
                return None
            status = task.get("status", {})
            if isinstance(status, dict) and status.get("state") in TERMINAL_TASK_STATES:
                return task
            self._correlator.remove_pending(task_id)
            stored = self._set_task_status(task, state="TASK_STATE_CANCELED", publish=False)
        self._publish_task_update(stored)
        return stored

    def subscribe_task(self, task_id: str) -> JsonMap | None:
        """Return a task snapshot for SSE subscription, or ``None`` when unknown."""
        self._gc_retained_tasks()
        return self.store.get(task_id)

    def subscribe_task_events(
        self,
        task_id: str,
        *,
        wait_seconds: float | None = None,
    ) -> list[JsonMap] | None:
        """Return durable lifecycle replay (and optional live wait) for one task.

        After a multi-process restart that reloads the state file, open tasks
        are recovered as failed, but prior durable history is still replayed
        through this entry so stream/subscribe clients observe ordered
        lifecycle events from before the restart.
        """
        self._gc_retained_tasks()
        task = self.store.get(task_id)
        if task is None:
            return None
        return self._events.subscribe(
            task_id,
            task,
            wait_seconds=wait_seconds,
            default_wait_seconds=self.subscribe_wait_seconds,
        )

    def create_push_notification_config(self, task_id: str, config: JsonMap) -> JsonMap | None:
        """Create a push notification config for a known task."""
        self._gc_retained_tasks()
        if self.store.get(task_id) is None:
            return None
        webhook = config.get("webhookUrl") or config.get("url")
        if not webhook:
            raise a2a_errors.A2AValidationError("pushNotificationConfig.webhookUrl is required")
        stored = dict(config)
        stored["webhookUrl"] = validate_webhook_url(webhook)
        return self.store.put_push_config(task_id, stored)

    def list_push_notification_configs(self, task_id: str) -> JsonMap:
        """Return all push notification configs for ``task_id``."""
        self._gc_retained_tasks()
        return {"pushNotificationConfigs": self.store.list_push_configs(task_id)}

    def list_push_notification_deliveries(self, task_id: str) -> JsonMap:
        """Return durable, credential-free delivery attempts for ``task_id``."""
        self._gc_retained_tasks()
        return {"pushNotificationDeliveries": self.store.list_push_delivery_attempts(task_id)}

    def get_push_notification_config(self, task_id: str, config_id: str) -> JsonMap | None:
        """Return one push notification config."""
        self._gc_retained_tasks()
        return self.store.get_push_config(task_id, config_id)

    def delete_push_notification_config(self, task_id: str, config_id: str) -> JsonMap:
        """Delete one push notification config and report whether it existed."""
        self._gc_retained_tasks()
        return {"deleted": self.store.delete_push_config(task_id, config_id)}

    def handle_json_rpc(
        self,
        request_body: JsonMap,
        *,
        protocol_version: str | None = None,
    ) -> JsonMap:
        """Dispatch one JSON-RPC 2.0 A2A request."""
        return dispatch_json_rpc(
            self,
            request_body,
            protocol_version=protocol_version,
        )
