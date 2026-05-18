"""Personal assistant orchestration.

This scenario backs the built-in web UI. Client input may choose a session, but
the business scope is fixed by the server.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from ..agent.messages import Event, Message
from ..memory.manager import MemoryManager
from ..orchestrator import DefaultOrchestrator
from ..runner import AgentRunner

PERSONAL_TENANT = "personal"
PERSONAL_USER = "personal"
PERSONAL_APP = "assistant"
PERSONAL_NAMESPACE = "default"


class PersonalAssistantOrchestrator:
    """Personal assistant facade over the generic orchestration pipeline."""

    def __init__(
        self,
        runner: AgentRunner,
        memory: MemoryManager | None = None,
    ) -> None:
        self._delegate = DefaultOrchestrator(runner=runner, memory=memory)

    async def run(
        self,
        messages: list[Message],
        *,
        session_id: str | None = None,
        system_prompt: str = "",
        provider_name: str | None = None,
        model: str | None = None,
        max_steps: int | None = None,
    ) -> AsyncIterator[Event]:
        """Run a personal assistant turn with server-owned memory scope."""
        async for event in self._delegate.run(
            messages=messages,
            session_id=session_id,
            namespace=PERSONAL_NAMESPACE,
            tenant_id=PERSONAL_TENANT,
            user_id=PERSONAL_USER,
            app=PERSONAL_APP,
            system_prompt=system_prompt,
            provider_name=provider_name,
            model=model,
            max_steps=max_steps,
        ):
            yield event
