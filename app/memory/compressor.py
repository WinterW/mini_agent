"""Context compressors for managing conversation length."""

from __future__ import annotations

from typing import Any

from ..agent.messages import Message

_CHARS_PER_TOKEN = 4


class TruncateCompressor:
    """Keep system + most recent messages, generate a simple text summary of evicted ones.

    Zero external dependencies. Uses character count as a token estimate.
    """

    async def compress(
        self, messages: list[dict[str, Any]], max_tokens: int,
    ) -> tuple[list[dict[str, Any]], str]:
        if not messages:
            return messages, ""

        max_chars = max_tokens * _CHARS_PER_TOKEN

        system_msgs = [m for m in messages if m.get("role") == "system"]
        non_system = [m for m in messages if m.get("role") != "system"]

        system_chars = sum(len(m.get("content", "")) for m in system_msgs)
        budget = max_chars - system_chars
        if budget <= 0:
            return system_msgs, ""

        kept: list[dict[str, Any]] = []
        used = 0
        for m in reversed(non_system):
            size = len(m.get("content", ""))
            if used + size > budget and kept:
                break
            kept.append(m)
            used += size
        kept.reverse()

        evicted = non_system[: len(non_system) - len(kept)]
        if not evicted:
            return messages, ""

        summary = _summarize_evicted(evicted)
        return system_msgs + kept, summary


class SummaryCompressor:
    """Use an LLM to summarize evicted messages. Higher quality, requires a provider.

    Falls back to TruncateCompressor logic for splitting, then calls LLM for the summary.
    """

    def __init__(self, provider: Any) -> None:
        self._provider = provider
        self._fallback = TruncateCompressor()

    async def compress(
        self, messages: list[dict[str, Any]], max_tokens: int,
    ) -> tuple[list[dict[str, Any]], str]:
        kept, simple_summary = await self._fallback.compress(messages, max_tokens)
        if not simple_summary:
            return kept, ""

        try:
            summary = await self._llm_summarize(simple_summary)
        except Exception:  # noqa: BLE001
            summary = simple_summary

        return kept, summary

    async def _llm_summarize(self, evicted_summary: str) -> str:
        prompt_msgs = [
            Message("system", "Summarize the following conversation excerpt in 2-3 sentences. Be concise."),
            Message("user", evicted_summary),
        ]
        text_parts: list[str] = []
        async for ev in self._provider.stream(prompt_msgs, []):
            if ev.type == "token":
                text_parts.append(ev.data.get("text", ""))
            elif ev.type in ("done", "error"):
                break
        return "".join(text_parts).strip() or evicted_summary


def _summarize_evicted(evicted: list[dict[str, Any]]) -> str:
    """Generate a simple text summary of evicted messages."""
    topics: list[str] = []
    for m in evicted:
        content = m.get("content", "").strip()
        if not content or m.get("role") == "system":
            continue
        first_line = content.split("\n", 1)[0][:80]
        if first_line:
            topics.append(first_line)

    if not topics:
        return f"({len(evicted)} earlier messages omitted)"

    sample = topics[:5]
    suffix = f" and {len(topics) - 5} more" if len(topics) > 5 else ""
    return f"Earlier conversation ({len(evicted)} messages): {'; '.join(sample)}{suffix}"
