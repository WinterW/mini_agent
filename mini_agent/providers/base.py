"""LLM provider protocol and factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol, runtime_checkable

from ..agent.messages import Event, Message


@runtime_checkable
class LLMProvider(Protocol):
    """Streaming LLM client.

    Implementations MUST translate between vendor-specific formats and the
    agent's unified :class:`Message` / :class:`Event` model. They MAY raise
    on invalid configuration but SHOULD surface transport errors as
    ``Event(type='error', data=str)`` so the loop can decide what to do.
    """

    async def stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[Event]: ...


def get_provider(name: str | None = None, *, model: str | None = None) -> LLMProvider:
    """Factory: read .env and return the configured provider.

    ``name`` overrides ``LLM_PROVIDER`` if given. ``model`` overrides
    ``LLM_MODEL`` for this provider instance.
    """
    from ..config import get_settings

    settings = get_settings()
    provider_name = (name or settings.LLM_PROVIDER).lower().strip()

    if provider_name in {"openai", "openai_compat", "ollama", "deepseek", "qwen", "vllm"}:
        from .openai_compat import OpenAICompatProvider

        return OpenAICompatProvider(
            model=model or settings.LLM_MODEL,
            api_key=settings.LLM_API_KEY or "EMPTY",
            base_url=settings.LLM_BASE_URL or None,
        )
    if provider_name == "anthropic":
        from .anthropic_p import AnthropicProvider

        return AnthropicProvider(
            model=model or settings.LLM_MODEL,
            api_key=settings.ANTHROPIC_API_KEY,
        )
    raise ValueError(f"Unknown LLM provider: {provider_name}")
