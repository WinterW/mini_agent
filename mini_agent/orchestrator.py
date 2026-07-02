"""DefaultOrchestrator: built-in orchestrator for personal assistant / general chat.

Pipeline:
1. Load session history (if session_id provided)
2. Retrieve relevant memories
3. Assemble system prompt + memory block
4. AgentRunner.run()
5. Save new messages to session (format = Message.to_dict())

Other scenarios should create their own Orchestrator classes that compose
AgentRunner + MemoryManager + business-specific logic.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

from .agent.messages import Event, Message
from .memory.manager import MemoryManager
from .runner import AgentRunner

logger = logging.getLogger(__name__)


class DefaultOrchestrator:
    """Built-in orchestrator covering personal assistant and simple multi-turn chat."""

    def __init__(
        self,
        runner: AgentRunner,
        memory: MemoryManager | None = None,
    ) -> None:
        self.runner = runner
        self.memory = memory

    async def run(
        self,
        messages: list[Message],
        *,
        session_id: str | None = None,
        namespace: str = "default",
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        system_prompt: str = "",
        provider_name: str | None = None,
        model: str | None = None,
        max_steps: int | None = None,
        tool_names: set[str] | None = None,
    ) -> AsyncIterator[Event]:
        """Execute the full orchestration pipeline.

        If session_id is provided and memory is configured, session history
        is loaded and new messages are saved after the run.
        Without memory, it behaves like a stateless pass-through to AgentRunner.
        """
        full_messages = list(messages)
        memory_block = ""

        if self.memory is not None and session_id:
            user_query = ""
            for m in reversed(messages):
                if m.role == "user" and m.content:
                    user_query = m.content
                    break

            history_dicts, memory_block = await self.memory.load_context(
                session_id,
                user_query,
                namespace,
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
            )
            history_msgs = [Message.from_dict(d) for d in history_dicts]
            full_messages = history_msgs + messages

        final_system = system_prompt
        if memory_block:
            final_system = f"{system_prompt}\n\n{memory_block}" if system_prompt else memory_block

        run_new_messages: list[dict] = []

        async for ev in self.runner.run(
            full_messages,
            system_prompt=final_system,
            provider_name=provider_name,
            model=model,
            max_steps=max_steps,
            tool_names=tool_names,
            on_new_messages=run_new_messages.extend,
        ):
            yield ev

        if self.memory is not None and session_id:
            await self.memory.save_turn(
                session_id,
                run_new_messages,
                namespace,
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
            )
