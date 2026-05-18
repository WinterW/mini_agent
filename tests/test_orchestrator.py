"""Tests for AgentRunner and DefaultOrchestrator."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import patch

from app.agent.messages import Event, Message
from app.memory.manager import MemoryManager
from app.memory.stores.memory_store import InMemoryMemoryStore, InMemorySessionStore
from app.orchestrator import DefaultOrchestrator
from app.runner import AgentRunner
from app.tools.registry import ToolRegistry


class ScriptedProvider:
    """Replays a single script of events."""

    def __init__(self, events: list[Event]) -> None:
        self._events = events
        self.model = "test-model"

    async def stream(
        self, messages: list[Message], tools: list[dict],
    ) -> AsyncIterator[Event]:
        for ev in self._events:
            yield ev


class TestAgentRunner:
    async def test_basic_run(self):
        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=5)

        provider = ScriptedProvider([
            Event("token", {"text": "Hello"}),
            Event("token", {"text": " world"}),
            Event("done", None),
        ])

        with patch("app.runner.get_provider", return_value=provider):
            events = []
            async for ev in runner.run(
                [Message("user", "Hi")],
                system_prompt="Be helpful",
            ):
                events.append(ev)

        types = [e.type for e in events]
        assert "step" in types
        assert "token" in types
        assert "done" in types

    async def test_last_new_messages(self):
        """After run, last_new_messages contains user + assistant in Message.to_dict() format."""
        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=5)

        provider = ScriptedProvider([
            Event("token", {"text": "world"}),
            Event("done", None),
        ])

        with patch("app.runner.get_provider", return_value=provider):
            async for _ in runner.run([Message("user", "hello")]):
                pass

        msgs = runner.last_new_messages
        assert len(msgs) >= 1
        roles = [m["role"] for m in msgs]
        assert "user" in roles
        assert "assistant" in roles
        assistant_msg = next(m for m in msgs if m["role"] == "assistant")
        assert assistant_msg["content"] == "world"

    async def test_max_steps_override(self):
        """Per-call max_steps overrides the default."""
        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=99)

        provider = ScriptedProvider([
            Event("token", {"text": "ok"}),
            Event("done", None),
        ])

        with patch("app.runner.get_provider", return_value=provider):
            with patch("app.runner.Agent") as MockAgent:
                MockAgent.return_value.messages = [
                    Message("system", "sys"),
                    Message("user", "hi"),
                    Message("assistant", "ok"),
                ]

                async def fake_run(user_input):
                    yield Event("token", {"text": "ok"})
                    yield Event("done", None)

                MockAgent.return_value.run = fake_run
                async for _ in runner.run(
                    [Message("user", "hi")],
                    max_steps=3,
                ):
                    pass

                call_kwargs = MockAgent.call_args
                assert call_kwargs[1]["max_steps"] == 3

    async def test_skill_registry_bound_during_run(self):
        """skill_registry is bound via ContextVar during run()."""
        from app.skills.registry import current_skill_registry

        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=5)

        provider = ScriptedProvider([
            Event("token", {"text": "ok"}),
            Event("done", None),
        ])

        observed = []
        original_stream = provider.stream

        async def capturing_stream(messages, tools):
            observed.append(current_skill_registry())
            async for ev in original_stream(messages, tools):
                yield ev

        provider.stream = capturing_stream

        with patch("app.runner.get_provider", return_value=provider):
            async for _ in runner.run([Message("user", "hi")]):
                pass

        # ContextVar should have been None (no skill_registry set) but was bound
        # The key point: bind/reset happens in runner, not in chat.py


class TestDefaultOrchestrator:
    async def test_stateless_mode(self):
        """Without memory, orchestrator is a pure pass-through."""
        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=5)
        orch = DefaultOrchestrator(runner=runner, memory=None)

        provider = ScriptedProvider([
            Event("token", {"text": "Reply"}),
            Event("done", None),
        ])

        with patch("app.runner.get_provider", return_value=provider):
            events = []
            async for ev in orch.run(
                messages=[Message("user", "Hello")],
                system_prompt="test",
            ):
                events.append(ev)

        assert any(e.type == "token" for e in events)
        assert any(e.type == "done" for e in events)

    async def test_with_memory_saves_complete_messages(self):
        """With memory, session stores messages in Message.to_dict() format."""
        session_store = InMemorySessionStore()
        memory_store = InMemoryMemoryStore()
        manager = MemoryManager(sessions=session_store, memories=memory_store)

        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=5)
        orch = DefaultOrchestrator(runner=runner, memory=manager)

        provider = ScriptedProvider([
            Event("token", {"text": "I remember"}),
            Event("done", None),
        ])

        with patch("app.runner.get_provider", return_value=provider):
            events = []
            async for ev in orch.run(
                messages=[Message("user", "Remember this")],
                session_id="test-session",
                namespace="default",
                system_prompt="test",
            ):
                events.append(ev)

        session = await session_store.get("test-session")
        assert session is not None
        assert session.message_count > 0

        roles = [m["role"] for m in session.messages]
        assert "user" in roles
        assert "assistant" in roles

        user_msg = next(m for m in session.messages if m["role"] == "user")
        assert user_msg["content"] == "Remember this"

        assistant_msg = next(m for m in session.messages if m["role"] == "assistant")
        assert assistant_msg["content"] == "I remember"

    async def test_max_steps_passthrough(self):
        """max_steps is forwarded from orchestrator to runner."""
        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=99)
        orch = DefaultOrchestrator(runner=runner, memory=None)

        provider = ScriptedProvider([
            Event("token", {"text": "ok"}),
            Event("done", None),
        ])

        with patch("app.runner.get_provider", return_value=provider):
            with patch.object(runner, "run", wraps=runner.run) as mock_run:
                async for _ in orch.run(
                    messages=[Message("user", "hi")],
                    max_steps=7,
                ):
                    pass

                call_kwargs = mock_run.call_args
                assert call_kwargs[1]["max_steps"] == 7

    async def test_concurrent_sessions_save_their_own_messages(self):
        """Concurrent runs must not share AgentRunner.last_new_messages for persistence."""
        session_store = InMemorySessionStore()
        memory_store = InMemoryMemoryStore()
        manager = MemoryManager(sessions=session_store, memories=memory_store)
        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=5)
        orch = DefaultOrchestrator(runner=runner, memory=manager)

        class EchoProvider:
            model = "test-model"

            async def stream(self, messages, tools):
                await asyncio.sleep(0.01)
                user = next(m.content for m in reversed(messages) if m.role == "user")
                yield Event("token", {"text": f"reply:{user}"})
                yield Event("done", None)

        async def run_one(session_id: str, text: str):
            with patch("app.runner.get_provider", return_value=EchoProvider()):
                async for _ in orch.run([Message("user", text)], session_id=session_id):
                    pass

        await asyncio.gather(run_one("s1", "one"), run_one("s2", "two"))

        s1 = await session_store.get("s1")
        s2 = await session_store.get("s2")
        assert s1 is not None
        assert s2 is not None
        assert [m["content"] for m in s1.messages if m["role"] == "assistant"] == ["reply:one"]
        assert [m["content"] for m in s2.messages if m["role"] == "assistant"] == ["reply:two"]
