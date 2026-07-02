"""AgentRunner: the minimal building block for creating and streaming an Agent."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Any

from .agent import Agent, Event, Message
from .providers import get_provider
from .skills.registry import bind_skill_registry, reset_skill_registry
from .tools import REGISTRY
from .tools.registry import ToolRegistry

if TYPE_CHECKING:
    from .skills.registry import SkillRegistry

logger = logging.getLogger(__name__)


class AgentRunner:
    """Stateless wrapper: create an Agent instance and stream its events.

    Does NOT handle sessions, memory, or any orchestration logic.
    Those responsibilities belong to Orchestrator classes that use this runner.
    """

    def __init__(
        self,
        tool_registry: ToolRegistry = REGISTRY,
        skill_registry: SkillRegistry | None = None,
        default_provider: str = "openai",
        default_model: str = "",
        max_steps: int = 10,
        tool_timeout: float = 60.0,
        skill_index_limit: int = 80,
        skill_preload: list[str] | None = None,
    ) -> None:
        self.tool_registry = tool_registry
        self.skill_registry = skill_registry
        self.default_provider = default_provider
        self.default_model = default_model
        self.max_steps = max_steps
        self.tool_timeout = tool_timeout
        self.skill_index_limit = skill_index_limit
        self.skill_preload = skill_preload or []
        self._last_new_messages: list[dict[str, Any]] = []

    @property
    def last_new_messages(self) -> list[dict[str, Any]]:
        """Messages produced during the last run, in Message.to_dict() format."""
        return self._last_new_messages

    async def run(
        self,
        messages: list[Message],
        *,
        system_prompt: str = "",
        provider_name: str | None = None,
        model: str | None = None,
        max_steps: int | None = None,
        tool_names: set[str] | None = None,
        on_new_messages: Callable[[list[dict[str, Any]]], None] | None = None,
    ) -> AsyncIterator[Event]:
        """Create an Agent with the given config and yield its events.

        Args:
            messages: Conversation history (excluding system prompt).
            system_prompt: System prompt text.
            provider_name: Override the default LLM provider.
            model: Override the default model.
            max_steps: Override the default max_steps for this run.
            tool_names: If set, only expose these tools to the model.
        """
        self._last_new_messages = []

        provider = get_provider(
            provider_name or self.default_provider,
            model=model or self.default_model or None,
        )

        registry = self.tool_registry
        if tool_names is not None:
            registry = self.tool_registry.subset(tool_names)

        last_user: str | None = None
        history: list[Message] = []
        if messages and messages[-1].role == "user":
            last_user = messages[-1].content
            history = messages[:-1]
        else:
            history = list(messages)

        agent = Agent(
            provider=provider,
            tool_registry=registry,
            skill_registry=self.skill_registry,
            system_prompt=system_prompt,
            max_steps=max_steps or self.max_steps,
            tool_timeout=self.tool_timeout,
            skill_index_limit=self.skill_index_limit,
            skill_preload=self.skill_preload,
            history=history,
        )

        input_count = len(agent.messages)

        token = bind_skill_registry(self.skill_registry) if self.skill_registry is not None else None
        try:
            async for ev in agent.run(last_user):
                yield ev
        finally:
            if token is not None:
                try:
                    reset_skill_registry(token)
                except ValueError:
                    logger.debug("skill registry context token was finalized in a different context")
            new_messages = [m.to_dict() for m in agent.messages[input_count:]]
            self._last_new_messages = new_messages
            if on_new_messages is not None:
                on_new_messages(new_messages)
