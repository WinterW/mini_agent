"""LLM provider adapters.

This package is the ONLY place in the codebase allowed to import vendor SDKs
(``openai`` / ``anthropic``). Every adapter exposes the unified
:class:`LLMProvider` protocol that translates between vendor formats and the
agent's internal :class:`Message` / :class:`Event` model.
"""

from .base import LLMProvider, get_provider

__all__ = ["LLMProvider", "get_provider"]
