"""Anthropic (Claude) provider.

Translates between the internal Message/Event model and Anthropic's
Messages API, including ``tool_use`` / ``tool_result`` content blocks.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from anthropic import AsyncAnthropic

from ..agent.messages import Event, Message, ToolCall

logger = logging.getLogger(__name__)


def _to_anthropic_payload(
    messages: list[Message],
) -> tuple[str | None, list[dict[str, Any]]]:
    """Split off the system prompt, then translate the rest into Anthropic format."""
    system_chunks: list[str] = []
    out: list[dict[str, Any]] = []
    pending_tool_results: list[dict[str, Any]] = []

    def flush_tool_results() -> None:
        nonlocal pending_tool_results
        if pending_tool_results:
            out.append({"role": "user", "content": pending_tool_results})
            pending_tool_results = []

    for m in messages:
        if m.role == "system":
            if m.content:
                system_chunks.append(m.content)
            continue
        if m.role == "tool":
            pending_tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": m.tool_call_id or "",
                    "content": m.content,
                }
            )
            continue
        flush_tool_results()
        if m.role == "user":
            out.append({"role": "user", "content": m.content})
            continue
        # assistant
        blocks: list[dict[str, Any]] = []
        if m.content:
            blocks.append({"type": "text", "text": m.content})
        for tc in m.tool_calls:
            blocks.append(
                {
                    "type": "tool_use",
                    "id": tc.id,
                    "name": tc.name,
                    "input": tc.arguments,
                }
            )
        if not blocks:
            blocks = [{"type": "text", "text": ""}]
        out.append({"role": "assistant", "content": blocks})

    flush_tool_results()
    system = "\n\n".join(system_chunks) if system_chunks else None
    return system, out


def _openai_tools_to_anthropic(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for t in tools:
        fn = t.get("function") or {}
        out.append(
            {
                "name": fn.get("name"),
                "description": fn.get("description") or "",
                "input_schema": fn.get("parameters")
                or {"type": "object", "properties": {}},
            }
        )
    return out


class AnthropicProvider:
    def __init__(self, model: str, api_key: str) -> None:
        self.model = model
        self.client = AsyncAnthropic(api_key=api_key or "EMPTY")

    async def stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[Event]:
        system, payload = _to_anthropic_payload(messages)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": payload,
            "max_tokens": 4096,
        }
        if system:
            kwargs["system"] = system
        if tools:
            kwargs["tools"] = _openai_tools_to_anthropic(tools)

        # Tracks ``tool_use`` blocks being assembled across deltas, keyed by
        # content-block index.
        pending: dict[int, dict[str, Any]] = {}

        try:
            async with self.client.messages.stream(**kwargs) as stream:
                async for event in stream:
                    et = getattr(event, "type", None)

                    if et == "content_block_start":
                        block = getattr(event, "content_block", None)
                        if block is not None and getattr(block, "type", None) == "tool_use":
                            pending[event.index] = {
                                "id": getattr(block, "id", "") or "",
                                "name": getattr(block, "name", "") or "",
                                "arguments": "",
                            }

                    elif et == "content_block_delta":
                        delta = getattr(event, "delta", None)
                        dt = getattr(delta, "type", None) if delta else None
                        if dt == "text_delta":
                            text = getattr(delta, "text", "") or ""
                            if text:
                                yield Event("token", {"text": text})
                        elif dt == "input_json_delta":
                            slot = pending.get(event.index)
                            if slot is not None:
                                slot["arguments"] += getattr(delta, "partial_json", "") or ""

                    elif et == "message_stop":
                        break

        except Exception as exc:  # noqa: BLE001
            yield Event("error", f"anthropic stream broke: {exc}")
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
