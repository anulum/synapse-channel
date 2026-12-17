# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — on-channel worker that answers with a chat backend
"""On-channel worker that turns inbound messages into model replies.

:class:`SynapseLLMWorker` joins the hub as a named agent, watches the channel,
and replies through a :mod:`~synapse_channel.client.chat_backends` backend when a
message is addressed to it (by target, by mention, or from ``USER``). It keeps a
short rolling transcript for context, throttles its own output, and filters out
system and sidecar noise so it never answers itself or coordination chatter.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from collections import deque
from collections.abc import Sequence
from typing import Any

from synapse_channel.client.agent import DEFAULT_HUB_URI, SynapseAgent
from synapse_channel.client.chat_backends import (
    ChatBackend,
    OpenAIChatClient,
    RuleBasedClient,
    sanitize_text,
)
from synapse_channel.client.local_endpoints import (
    LocalEndpointError,
    endpoint_is_listed,
    load_local_endpoints,
)
from synapse_channel.client.provider_budget import EstimatedSpendGuard, ProviderQuote
from synapse_channel.client.provider_http import ProviderHTTPClient, ProviderWorkerBackend
from synapse_channel.client.provider_profiles import PROFILES, provider_profile
from synapse_channel.core.capability_card_signing import (
    DEFAULT_CAPABILITY_CARD_LIFETIME_SECONDS,
)
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.terminal_text import terminal_text

DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434/v1"
OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"

SYSTEM_PROMPT = (
    "You are an engineering teammate in a multi-agent Synapse chat. "
    "Give short, direct, technically useful replies. No fluff."
)

_SERVICE_MESSAGE_TYPES = frozenset(
    {
        MessageType.PRESENCE_UPDATE,
        MessageType.WELCOME,
        MessageType.WHO_SNAPSHOT,
        MessageType.STATE_SNAPSHOT,
        MessageType.HISTORY_SNAPSHOT,
        MessageType.RESOURCE_OFFERED,
        MessageType.TASK_UPDATED,
        MessageType.CLAIM_GRANTED,
        MessageType.CLAIM_DENIED,
    }
)
_SERVICE_PAYLOAD_PREFIXES = ("[ACK", "[ROUTE]", "[MAIN]")


def is_service_message(sender: str, payload: str, msg_type: str = "chat") -> bool:
    """Return whether a message is system/sidecar noise the worker should skip.

    Parameters
    ----------
    sender : str
        Name of the message sender.
    payload : str
        Message text.
    msg_type : str, default="chat"
        Message type. Defaults to ``"chat"``.

    Returns
    -------
    bool
        ``True`` for hub messages, ``*_LITE``/``*_CORE`` sidecars, system
        snapshot/notification types, and ``[ACK]``/``[ROUTE]``/``[MAIN]`` relay
        markers; ``False`` otherwise.
    """
    if sender == "SynapseHub":
        return True
    if sender.endswith("_LITE") or sender.endswith("_CORE"):
        return True
    if msg_type in _SERVICE_MESSAGE_TYPES:
        return True
    text = payload.lstrip()
    return text.startswith(_SERVICE_PAYLOAD_PREFIXES)


class SynapseLLMWorker:
    """A hub agent that answers addressed messages via a chat backend.

    Parameters
    ----------
    name : str
        Agent name presented on the channel.
    uri : str, default=DEFAULT_HUB_URI
        Hub URI. Defaults to :data:`~synapse_channel.client.agent.DEFAULT_HUB_URI`.
    provider : str, default="ollama"
        Backend provider: ``ollama`` (default), ``rule``, ``tiered``, or a
        named paid profile from :mod:`synapse_channel.client.provider_profiles`.
    model : str, default="llama3"
        Model identifier for HTTP providers. Defaults to ``"llama3"``.
    base_url : str, default=DEFAULT_OLLAMA_BASE_URL
        OpenAI-compatible base URL. Defaults to the local Ollama endpoint.
    api_key_env : str, default="OPENAI_API_KEY"
        Environment variable holding the API key. Named paid profiles use their
        own default when this is left at ``"OPENAI_API_KEY"``.
    allow_paid_api : bool, default=False
        Explicit opt-in for paid provider calls.
    paid_budget_usd : float | None, default=None
        Local estimated spend ceiling for a paid worker.
    price_quote_file : str | None, default=None
        Dated operator quote for the exact provider and model.
    max_context : int, default=8
        Number of recent messages retained for prompt context (floored at 2).
    reply_target_mode : str, default="all"
        ``"all"`` to answer the room or ``"sender"`` to answer privately.
    min_reply_interval : float, default=0.7
        Minimum seconds between replies (floored at 0). Defaults to ``0.7``.
    ready_timeout : float, default=5.0
        Seconds to wait for the hub handshake in :meth:`run`. Defaults to ``5.0``.
    token : str | None, default=None
        Shared-secret token presented to a hub that requires authentication;
        ``None`` for an open hub.
    task_classes : tuple[str, ...] | list[str], default=("chat",)
        Routing classes this worker advertises on its capability card; defaults
        to ``("chat",)``.
    heavy_model : str, default=""
        Model used for the ``heavy`` tier when ``provider="tiered"``; defaults to
        ``model`` when empty.
    capability_card_key_path : str | None, default=None
        Separate Ed25519 card-signing key; ``None`` keeps unsigned advisory
        discovery.
    capability_card_key_id : str, default=""
        Trust-bundle id of that card-signing key.
    capability_card_project : str, default=""
        Project the signed card is bound to.
    capability_card_lifetime_seconds : float, default=DEFAULT_CAPABILITY_CARD_LIFETIME_SECONDS
        Lifetime recorded in each signed advertisement.
    local_endpoints : Sequence[str] | None, default=None
        The base URLs the ``ollama`` and ``tiered`` providers may reach. ``None``
        reads the operator's list at its default path, or declares only the local
        Ollama default when there is none (see
        :mod:`synapse_channel.client.local_endpoints`). A hosted model is reached
        only through a named paid profile.
    """

    def __init__(
        self,
        *,
        name: str,
        uri: str = DEFAULT_HUB_URI,
        provider: str = "ollama",
        model: str = "llama3",
        base_url: str = DEFAULT_OLLAMA_BASE_URL,
        api_key_env: str = "OPENAI_API_KEY",
        allow_paid_api: bool = False,
        paid_budget_usd: float | None = None,
        price_quote_file: str | None = None,
        max_context: int = 8,
        reply_target_mode: str = "all",
        min_reply_interval: float = 0.7,
        ready_timeout: float = 5.0,
        token: str | None = None,
        task_classes: tuple[str, ...] | list[str] = ("chat",),
        heavy_model: str = "",
        capability_card_key_path: str | None = None,
        capability_card_key_id: str = "",
        capability_card_project: str = "",
        capability_card_lifetime_seconds: float = DEFAULT_CAPABILITY_CARD_LIFETIME_SECONDS,
        local_endpoints: Sequence[str] | None = None,
    ) -> None:
        self.name = name
        self.uri = uri
        self.provider = provider
        self.model = model
        self.heavy_model = heavy_model or model
        self.base_url = base_url
        self.api_key_env = api_key_env
        self.allow_paid_api = allow_paid_api
        self.paid_budget_usd = paid_budget_usd
        self.price_quote_file = price_quote_file
        self.reply_target_mode = reply_target_mode
        self.min_reply_interval = max(float(min_reply_interval), 0.0)
        self.ready_timeout = max(float(ready_timeout), 0.1)
        self.task_classes = tuple(task_classes)
        self.context: deque[tuple[str, str]] = deque(maxlen=max(max_context, 2))
        self.inbox: asyncio.Queue[dict[str, str]] = asyncio.Queue()
        self.last_reply_ts = 0.0
        self._local_endpoints = None if local_endpoints is None else tuple(local_endpoints)

        self.agent = SynapseAgent(
            self.name,
            on_message_callback=self.on_message,
            uri=self.uri,
            token=token,
            capability_card_key_path=capability_card_key_path,
            capability_card_key_id=capability_card_key_id,
            capability_card_project=capability_card_project,
            capability_card_lifetime_seconds=capability_card_lifetime_seconds,
        )
        self.client: ChatBackend = self._build_client()

    def _build_client(self) -> ChatBackend:
        """Construct the chat backend named by ``provider``.

        Returns
        -------
        ChatBackend
            A rule, Ollama, tiered, or paid provider backend.

        Raises
        ------
        RuntimeError
            If ``provider`` has no registered profile.
        LocalEndpointError
            If an ``ollama`` or ``tiered`` endpoint is not a declared local one.
        """
        if self.provider == "rule":
            return RuleBasedClient()
        if self.provider == "ollama":
            return self._http_client(self.model, tier="ollama")
        if self.provider in PROFILES:
            profile = provider_profile(self.provider)
            key_env = self.api_key_env if self.api_key_env != "OPENAI_API_KEY" else profile.key_env
            key = os.getenv(key_env, "").strip()
            if not self.allow_paid_api or self.paid_budget_usd is None or not self.price_quote_file:
                raise ValueError(
                    "paid provider requires --allow-paid-api, "
                    "--paid-budget-usd and --price-quote-file"
                )
            quote = ProviderQuote.load(self.price_quote_file)
            budget = EstimatedSpendGuard(quote, budget_usd=self.paid_budget_usd)
            effective_base = (
                profile.base_url if self.base_url == DEFAULT_OLLAMA_BASE_URL else self.base_url
            )
            client = ProviderHTTPClient(profile, api_key=key, base_url=effective_base)
            return ProviderWorkerBackend(client, model=self.model, budget=budget)
        if self.provider == "tiered":
            return self._build_tiered_client()
        raise RuntimeError(
            f"Unsupported provider '{self.provider}'. Use a named profile, rule, or tiered."
        )

    def _http_client(self, model: str, *, tier: str) -> OpenAIChatClient:
        """Build an OpenAI-compatible HTTP client for ``model`` on a declared local endpoint.

        ``tier`` names the provider or the tiered backend's tier in a refusal.
        """
        api_key = os.getenv(self.api_key_env, "").strip() or "ollama"
        effective_base = self.base_url
        # A local Ollama preset left on the OpenAI default is redirected to the
        # local server, which speaks the same /v1 protocol.
        if self.provider in ("ollama", "tiered") and self.base_url == OPENAI_DEFAULT_BASE_URL:
            effective_base = DEFAULT_OLLAMA_BASE_URL
        if self._local_endpoints is None:
            self._local_endpoints = load_local_endpoints()
        if not endpoint_is_listed(effective_base, self._local_endpoints):
            raise LocalEndpointError(
                f"the {tier} endpoint {terminal_text(effective_base)} is not a declared local "
                "endpoint; list it in the local endpoint list (--local-endpoints), or reach a "
                "hosted model through a paid profile with --allow-paid-api"
            )
        return OpenAIChatClient(
            api_key=api_key, model=model, base_url=effective_base, timeout_seconds=60.0
        )

    def _build_tiered_client(self) -> ChatBackend:
        """Build a tiered backend: a rule path plus SLM and heavy HTTP models."""
        from synapse_channel.client.routing import TaskClass, TieredChatClient

        return TieredChatClient(
            {
                TaskClass.RULE: RuleBasedClient(),
                TaskClass.SLM: self._http_client(self.model, tier="SLM"),
                TaskClass.HEAVY: self._http_client(self.heavy_model, tier="HEAVY"),
            }
        )

    async def on_message(self, data: dict[str, Any]) -> None:
        """Filter an inbound message and queue it when a reply is warranted.

        Parameters
        ----------
        data : dict[str, Any]
            A decoded inbound message envelope.
        """
        if str(data.get("type", MessageType.CHAT)) != MessageType.CHAT:
            return
        sender = str(data.get("sender", "?"))
        payload = str(data.get("payload", ""))

        if sender == self.name:
            return
        if is_service_message(sender, payload, MessageType.CHAT):
            return
        if not payload.strip():
            return

        self.context.append((sender, sanitize_text(payload, max_len=260)))
        target = str(data.get("target", "all"))
        if self._should_reply(sender=sender, payload=payload, target=target):
            await self.inbox.put({"sender": sender, "payload": payload})

    def _should_reply(self, *, sender: str, payload: str, target: str) -> bool:
        """Decide whether a message warrants a reply from this worker.

        Parameters
        ----------
        sender : str
            Message sender.
        payload : str
            Message text.
        target : str
            Declared recipient of the message.

        Returns
        -------
        bool
            ``True`` when addressed directly, mentioned by name, or sent by
            ``USER``; ``False`` otherwise.
        """
        if sender == self.name:
            return False
        if target == self.name:
            return True
        if self.name.lower() in payload.lower():
            return True
        return sender == "USER"

    def _build_user_prompt(self, sender: str, payload: str) -> str:
        """Render the recent transcript and latest message into a prompt."""
        recent = list(self.context)[-6:]
        lines_text = "\n".join(f"{s}: {p}" for s, p in recent)
        return (
            "Conversation excerpt:\n"
            f"{lines_text}\n\n"
            f"Latest from {sender}: {payload}\n\n"
            "Reply briefly, concretely, and action-oriented for team engineering coordination."
        )

    async def _process_item(self, item: dict[str, str]) -> None:
        """Throttle, generate, and send a reply for one queued message.

        Parameters
        ----------
        item : dict[str, str]
            A ``{"sender", "payload"}`` work item from the inbox.
        """
        gap = time.time() - self.last_reply_ts
        if gap < self.min_reply_interval:
            await asyncio.sleep(self.min_reply_interval - gap)

        sender = item["sender"]
        payload = item["payload"]
        prompt = self._build_user_prompt(sender, payload)
        try:
            text = await asyncio.to_thread(
                self.client.generate, system_prompt=SYSTEM_PROMPT, user_prompt=prompt
            )
            text = sanitize_text(text, max_len=420)
        except Exception as exc:
            text = f"{self.name}: model error -> {exc}"

        target = sender if self.reply_target_mode == "sender" else "all"
        await self.agent.chat(text, target=target)
        self.last_reply_ts = time.time()

    async def _advertise(self) -> None:
        """Advertise this worker's capability card to the hub."""
        await self.agent.advertise(
            description=f"{self.provider} chat worker",
            skills=(self.provider,),
            task_classes=self.task_classes,
            model=self.model,
        )

    async def _worker_loop(self) -> None:
        """Process queued work items until the agent stops running."""
        while self.agent.running:
            item = await self.inbox.get()
            await self._process_item(item)

    async def run(self) -> None:
        """Connect, wait for the handshake, and run the worker loop.

        The connection and worker tasks run concurrently; when either finishes
        the other is cancelled and any terminal error is reported.
        """
        conn_task = asyncio.create_task(self.agent.connect())
        ready = await self.agent.wait_until_ready(timeout=self.ready_timeout)
        if not ready:
            print(f"[{self.name}] Warning: handshake timeout.")
        else:
            await self._advertise()
        worker_task = asyncio.create_task(self._worker_loop())
        done, pending = await asyncio.wait(
            {conn_task, worker_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
            # Await the cancellation so the survivor's cleanup runs before this
            # coroutine returns — a merely-scheduled cancel would leak a pending
            # task into event-loop shutdown.
            with contextlib.suppress(asyncio.CancelledError):
                await task
        for task in done:
            try:
                task.result()
            except Exception as exc:
                print(f"[{self.name}] worker stopped: {exc}")
