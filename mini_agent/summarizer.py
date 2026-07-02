"""LLM-backed adapter for the memory summarizer protocol.

This module is the composition boundary between the independent memory package
and the agent/provider message protocol.
"""

from __future__ import annotations

from typing import Any

from .agent.messages import Message
from .providers.base import LLMProvider

DEFAULT_SUMMARY_SYSTEM_PROMPT = (
    "Update the rolling session summary using the existing summary and the new conversation messages. "
    "Preserve important user facts, decisions, tasks, constraints, and unresolved context. Be concise."
)


class LLMSummarizer:
    """Adapt an LLMProvider to the memory package's Summarizer protocol."""

    def __init__(self, provider: LLMProvider, *, system_prompt: str = "") -> None:
        self._provider = provider
        self._system_prompt = system_prompt.strip() or DEFAULT_SUMMARY_SYSTEM_PROMPT

    async def summarize(
        self,
        existing_summary: str,
        delta_messages: list[dict[str, Any]],
    ) -> str:
        if not delta_messages:
            return existing_summary

        messages = [
            Message("system", self._system_prompt),
            Message("user", _format_summary_prompt(existing_summary, delta_messages)),
        ]
        text_parts: list[str] = []
        async for event in self._provider.stream(messages, []):
            if event.type == "token":
                text_parts.append(event.data.get("text", ""))
            elif event.type in ("done", "error"):
                break
        return "".join(text_parts).strip()


def _format_summary_prompt(
    existing_summary: str,
    delta_messages: list[dict[str, Any]],
) -> str:
    lines = ["Existing summary:", existing_summary.strip() or "(none)", "", "New messages:"]
    for message in delta_messages:
        role = str(message.get("role", "message"))
        content = str(message.get("content", "")).strip()
        if content:
            lines.append(f"{role}: {content}")
    return "\n".join(lines)
