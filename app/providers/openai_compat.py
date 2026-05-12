"""OpenAI-compatible provider.

A single adapter covers OpenAI, DeepSeek, Qwen DashScope, vLLM, and Ollama
(which serves an OpenAI-compatible endpoint at ``/v1``). The differences
collapse to ``base_url`` and ``api_key``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from openai import AsyncOpenAI

from ..agent.messages import Event, Message, ToolCall

logger = logging.getLogger(__name__)


def _to_openai_messages(messages: list[Message]) -> list[dict[str, Any]]:
    """Translate internal messages into OpenAI Chat Completions format."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": m.tool_call_id or "",
                    "content": m.content,
                }
            )
            continue
        msg: dict[str, Any] = {"role": m.role, "content": m.content or ""}
        if m.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                    },
                }
                for tc in m.tool_calls
            ]
            if not msg["content"]:
                msg["content"] = None
        out.append(msg)
    return out


class OpenAICompatProvider:
    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str | None = None,
    ) -> None:
        self.model = model
        self.client = AsyncOpenAI(api_key=api_key or "EMPTY", base_url=base_url or None)

    async def stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[Event]:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": _to_openai_messages(messages),
            "stream": True,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        try:
            resp = await self.client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001
            yield Event("error", f"openai request failed: {exc}")
            return

        # Accumulate streamed tool_call deltas keyed by index.
        pending: dict[int, dict[str, Any]] = {}

        try:
            async for chunk in resp:
                choice = chunk.choices[0] if chunk.choices else None
                if choice is None:
                    continue
                delta = choice.delta

                if getattr(delta, "content", None):
                    yield Event("token", {"text": delta.content})

                for tc_delta in getattr(delta, "tool_calls", None) or []:
                    idx = tc_delta.index
                    slot = pending.setdefault(
                        idx,
                        {"id": "", "name": "", "arguments": ""},
                    )
                    if tc_delta.id:
                        slot["id"] = tc_delta.id
                    fn = getattr(tc_delta, "function", None)
                    if fn is not None:
                        if getattr(fn, "name", None):
                            slot["name"] = fn.name
                        if getattr(fn, "arguments", None):
                            slot["arguments"] += fn.arguments

                if choice.finish_reason:
                    break
        except Exception as exc:  # noqa: BLE001
            yield Event("error", f"openai stream broke: {exc}")
            return

        for idx in sorted(pending):
            slot = pending[idx]
            if not slot["name"]:
                continue
            try:
                args = json.loads(slot["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {"_raw": slot["arguments"]}
            yield Event(
                "tool_call",
                ToolCall(id=slot["id"] or f"call_{idx}", name=slot["name"], arguments=args),
            )

        yield Event("done", None)
