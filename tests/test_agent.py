"""End-to-end agent loop test using a mock provider.

We script a deterministic provider that:

1. First turn: emits tokens "Working" and a tool_call to ``fs_list``.
2. Second turn: emits tokens "Done." and finishes.

This exercises:
- token streaming
- tool_call dispatch
- tool_result message threading
- final ``done`` event
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from mini_agent.agent import Agent, Message, ToolCall
from mini_agent.agent.messages import Event
from mini_agent.config import get_settings


class ScriptedProvider:
    """Replays canned event scripts in order, one per call to ``stream``."""

    def __init__(self, scripts: list[list[Event]]) -> None:
        self.scripts = list(scripts)
        self.calls: list[tuple[list[Message], list[dict]]] = []

    async def stream(
        self, messages: list[Message], tools: list[dict]
    ) -> AsyncIterator[Event]:
        self.calls.append(([Message.from_dict(m.to_dict()) for m in messages], list(tools)))
        if not self.scripts:
            yield Event("done", None)
            return
        script = self.scripts.pop(0)
        for ev in script:
            yield ev


@pytest.mark.asyncio
async def test_agent_full_loop(tmp_path):
    (tmp_path / "a.txt").write_text("alpha")

    provider = ScriptedProvider(
        [
            [
                Event("token", {"text": "Working "}),
                Event("tool_call", ToolCall(id="c1", name="fs_list", arguments={"path": str(tmp_path)})),
                Event("done", None),
            ],
            [
                Event("token", {"text": "Done."}),
                Event("done", None),
            ],
        ]
    )

    agent = Agent(provider=provider, max_steps=5, tool_timeout=10)

    events: list[Event] = []
    async for ev in agent.run("Please list the dir."):
        events.append(ev)

    types = [e.type for e in events]
    assert "step" in types
    assert "token" in types
    assert "tool_call" in types
    assert "tool_result" in types
    assert types[-1] == "done"

    assert len(provider.calls) == 2
    second_messages, _ = provider.calls[1]
    roles = [m.role for m in second_messages]
    assert "tool" in roles, "tool result message should be threaded back"

    tool_msg = next(m for m in second_messages if m.role == "tool")
    assert "a.txt" in tool_msg.content


@pytest.mark.asyncio
async def test_agent_max_steps():
    """If the model keeps requesting tools, the loop must give up cleanly."""
    looping_event = [
        Event("tool_call", ToolCall(id="c1", name="fs_list", arguments={"path": "."})),
        Event("done", None),
    ]
    provider = ScriptedProvider([list(looping_event) for _ in range(20)])
    agent = Agent(provider=provider, max_steps=3, tool_timeout=5)

    events = [ev async for ev in agent.run("loop forever")]
    assert events[-1].type == "error"
    assert "max_steps" in str(events[-1].data)


@pytest.mark.asyncio
async def test_agent_no_tool_call_finishes_immediately():
    provider = ScriptedProvider(
        [
            [
                Event("token", {"text": "Hello "}),
                Event("token", {"text": "world."}),
                Event("done", None),
            ]
        ]
    )
    agent = Agent(provider=provider, max_steps=3)
    events = [ev async for ev in agent.run("hi")]
    assert events[-1].type == "done"
    assert any(e.type == "token" for e in events)


@pytest.mark.asyncio
async def test_agent_tool_mode_none_blocks_unadvertised_tool_calls(monkeypatch):
    monkeypatch.setenv("TOOL_MODE", "none")
    get_settings.cache_clear()
    provider = ScriptedProvider(
        [
            [
                Event("tool_call", ToolCall(id="c1", name="fs_list", arguments={"path": "."})),
                Event("done", None),
            ],
            [Event("done", None)],
        ]
    )

    agent = Agent(provider=provider, max_steps=2)
    events = [ev async for ev in agent.run("try a tool")]

    assert provider.calls[0][1] == []
    result = next(e for e in events if e.type == "tool_result")
    assert "Unknown tool: fs_list" in result.data["result"]


@pytest.mark.asyncio
async def test_agent_propagates_provider_error():
    provider = ScriptedProvider([[Event("error", "boom")]])
    agent = Agent(provider=provider, max_steps=3)
    events = [ev async for ev in agent.run("hi")]
    assert events[-1].type == "error"
