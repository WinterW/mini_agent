"""Zhaopin service orchestration.

The public service API only accepts a user id and messages. Tenant, app,
namespace, and session policy live here instead of in untrusted clients.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from mini_agent.agent.messages import Event, Message
from mini_agent.memory.manager import MemoryManager
from mini_agent.orchestrator import DefaultOrchestrator
from mini_agent.runner import AgentRunner

ZHAOPIN_TENANT = "ok"
ZHAOPIN_APP = "zhaopin"
ZHAOPIN_NAMESPACE = "default"
ZHAOPIN_ALLOWED_TOOLS = {"http_fetch", "list_skills", "load_skill"}


class ZhaopinServiceOrchestrator:
    """Service scenario facade with server-owned scope and session policy."""

    def __init__(
        self,
        runner: AgentRunner,
        memory: MemoryManager,
    ) -> None:
        self.memory = memory
        self._delegate = DefaultOrchestrator(runner=runner, memory=memory)

    async def run(
        self,
        messages: list[Message],
        *,
        user_id: str,
        new_session: bool = False,
        system_prompt: str = "",
    ) -> AsyncIterator[Event]:
        """Run a service turn using the user's current active session."""
        session, created = await self.memory.get_or_create_current_session(
            namespace=ZHAOPIN_NAMESPACE,
            tenant_id=ZHAOPIN_TENANT,
            user_id=user_id,
            app=ZHAOPIN_APP,
            new_session=new_session,
        )

        yield Event(
            "session",
            {
                "session_id": session.id,
                "tenant_id": ZHAOPIN_TENANT,
                "user_id": user_id,
                "app": ZHAOPIN_APP,
                "namespace": ZHAOPIN_NAMESPACE,
                "created": created,
            },
        )

        async for event in self._delegate.run(
            messages=messages,
            session_id=session.id,
            namespace=ZHAOPIN_NAMESPACE,
            tenant_id=ZHAOPIN_TENANT,
            user_id=user_id,
            app=ZHAOPIN_APP,
            system_prompt=system_prompt,
            tool_names=ZHAOPIN_ALLOWED_TOOLS,
        ):
            yield event
