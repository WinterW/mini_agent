"""Tests for AgentRunner and DefaultOrchestrator."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import patch

from mini_agent.agent.messages import Event, Message
from mini_agent.memory.manager import MemoryManager
from mini_agent.memory.stores.memory_store import InMemoryMemoryStore, InMemorySessionStore
from mini_agent.orchestrator import DefaultOrchestrator
from mini_agent.orchestrators.personal import (
    PERSONAL_APP,
    PERSONAL_TENANT,
    PERSONAL_USER,
    PersonalAssistantOrchestrator,
)
from mini_agent.runner import AgentRunner
from mini_agent.skills.registry import SkillRegistry
from mini_agent.tools.registry import ToolRegistry
from services.zhaopin.orchestrator import (
    ZHAOPIN_APP,
    ZHAOPIN_NAMESPACE,
    ZHAOPIN_TENANT,
    ZhaopinServiceOrchestrator,
)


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

        with patch("mini_agent.runner.get_provider", return_value=provider):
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

        with patch("mini_agent.runner.get_provider", return_value=provider):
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

        with patch("mini_agent.runner.get_provider", return_value=provider):
            with patch("mini_agent.runner.Agent") as MockAgent:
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
        from mini_agent.skills.registry import current_skill_registry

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

        with patch("mini_agent.runner.get_provider", return_value=provider):
            async for _ in runner.run([Message("user", "hi")]):
                pass

        assert observed == [None]

    async def test_run_aclose_with_skill_registry_does_not_raise_context_reset_error(self):
        """Closing a streaming run early must not leak ContextVar reset errors."""
        runner = AgentRunner(
            tool_registry=ToolRegistry(),
            skill_registry=SkillRegistry(),
            max_steps=5,
        )

        provider = ScriptedProvider([
            Event("token", {"text": "partial"}),
            Event("token", {"text": "still going"}),
            Event("done", None),
        ])

        with patch("mini_agent.runner.get_provider", return_value=provider):
            stream = runner.run([Message("user", "hi")])
            first = await anext(stream)
            assert first.type == "step"
            await stream.aclose()


class TestDefaultOrchestrator:
    async def test_stateless_mode(self):
        """Without memory, orchestrator is a pure pass-through."""
        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=5)
        orch = DefaultOrchestrator(runner=runner, memory=None)

        provider = ScriptedProvider([
            Event("token", {"text": "Reply"}),
            Event("done", None),
        ])

        with patch("mini_agent.runner.get_provider", return_value=provider):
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

        with patch("mini_agent.runner.get_provider", return_value=provider):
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

        with patch("mini_agent.runner.get_provider", return_value=provider):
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
            with patch("mini_agent.runner.get_provider", return_value=EchoProvider()):
                async for _ in orch.run([Message("user", text)], session_id=session_id):
                    pass

        await asyncio.gather(run_one("s1", "one"), run_one("s2", "two"))

        s1 = await session_store.get("s1")
        s2 = await session_store.get("s2")
        assert s1 is not None
        assert s2 is not None
        assert [m["content"] for m in s1.messages if m["role"] == "assistant"] == ["reply:one"]
        assert [m["content"] for m in s2.messages if m["role"] == "assistant"] == ["reply:two"]

    async def test_memory_scope_passed_through_orchestrator(self):
        session_store = InMemorySessionStore()
        memory_store = InMemoryMemoryStore()
        manager = MemoryManager(sessions=session_store, memories=memory_store)
        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=5)
        orch = DefaultOrchestrator(runner=runner, memory=manager)

        provider = ScriptedProvider([
            Event("token", {"text": "scoped"}),
            Event("done", None),
        ])

        with patch("mini_agent.runner.get_provider", return_value=provider):
            async for _ in orch.run(
                messages=[Message("user", "hello")],
                session_id="s1",
                tenant_id="tenant-a",
                user_id="user-a",
                app="job_recommendation",
                namespace="project-a",
            ):
                pass

        scoped = await session_store.get(
            "s1",
            tenant_id="tenant-a",
            user_id="user-a",
            app="job_recommendation",
            namespace="project-a",
        )
        default_scope = await session_store.get("s1")
        assert scoped is not None
        assert default_scope is None


class TestScenarioOrchestrators:
    async def test_personal_assistant_uses_fixed_scope(self):
        session_store = InMemorySessionStore()
        manager = MemoryManager(sessions=session_store, memories=InMemoryMemoryStore())
        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=5)
        orch = PersonalAssistantOrchestrator(runner=runner, memory=manager)

        provider = ScriptedProvider([
            Event("token", {"text": "personal"}),
            Event("done", None),
        ])

        with patch("mini_agent.runner.get_provider", return_value=provider):
            async for _ in orch.run(
                messages=[Message("user", "hello")],
                session_id="personal-session",
            ):
                pass

        scoped = await session_store.get(
            "personal-session",
            tenant_id=PERSONAL_TENANT,
            user_id=PERSONAL_USER,
            app=PERSONAL_APP,
        )
        default_scope = await session_store.get("personal-session")
        assert scoped is not None
        assert default_scope is None

    async def test_zhaopin_reuses_current_session_for_user(self):
        session_store = InMemorySessionStore()
        manager = MemoryManager(sessions=session_store, memories=InMemoryMemoryStore())
        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=5)
        orch = ZhaopinServiceOrchestrator(runner=runner, memory=manager)

        class EchoProvider:
            model = "test-model"

            async def stream(self, messages, tools):
                user = next(m.content for m in reversed(messages) if m.role == "user")
                yield Event("token", {"text": f"reply:{user}"})
                yield Event("done", None)

        async def run_once(text: str):
            events = []
            with patch("mini_agent.runner.get_provider", return_value=EchoProvider()):
                async for event in orch.run([Message("user", text)], user_id="u1"):
                    events.append(event)
            return events

        first = await run_once("one")
        second = await run_once("two")

        first_session = first[0].data["session_id"]
        second_session = second[0].data["session_id"]
        assert first[0].type == "session"
        assert first[0].data["created"] is True
        assert second[0].data["created"] is False
        assert second_session == first_session

        session = await session_store.get(
            first_session,
            tenant_id=ZHAOPIN_TENANT,
            user_id="u1",
            app=ZHAOPIN_APP,
            namespace=ZHAOPIN_NAMESPACE,
        )
        assert session is not None
        assert [m["content"] for m in session.messages if m["role"] == "user"] == ["one", "two"]

    async def test_zhaopin_new_session_archives_previous_and_does_not_replay_raw_history(self):
        session_store = InMemorySessionStore()
        manager = MemoryManager(sessions=session_store, memories=InMemoryMemoryStore())
        runner = AgentRunner(tool_registry=ToolRegistry(), max_steps=5)
        orch = ZhaopinServiceOrchestrator(runner=runner, memory=manager)
        observed_user_messages: list[list[str]] = []

        class CapturingProvider:
            model = "test-model"

            async def stream(self, messages, tools):
                observed_user_messages.append([m.content for m in messages if m.role == "user"])
                yield Event("token", {"text": "ok"})
                yield Event("done", None)

        async def run_once(text: str, *, new_session: bool = False):
            events = []
            with patch("mini_agent.runner.get_provider", return_value=CapturingProvider()):
                async for event in orch.run(
                    [Message("user", text)],
                    user_id="u1",
                    new_session=new_session,
                ):
                    events.append(event)
            return events

        first = await run_once("old")
        second = await run_once("new", new_session=True)

        assert first[0].data["session_id"] != second[0].data["session_id"]
        assert second[0].data["created"] is True
        assert observed_user_messages == [["old"], ["new"]]

        active = await session_store.list_sessions(
            ZHAOPIN_NAMESPACE,
            tenant_id=ZHAOPIN_TENANT,
            user_id="u1",
            app=ZHAOPIN_APP,
            status="active",
        )
        archived = await session_store.list_sessions(
            ZHAOPIN_NAMESPACE,
            tenant_id=ZHAOPIN_TENANT,
            user_id="u1",
            app=ZHAOPIN_APP,
            status="archived",
        )
        assert [s.id for s in active] == [second[0].data["session_id"]]
        assert [s.id for s in archived] == [first[0].data["session_id"]]
