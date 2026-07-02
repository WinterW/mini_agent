from __future__ import annotations

from fastapi.testclient import TestClient

from mini_agent.agent.messages import Event
from mini_agent.api import chat, health, sessions
from mini_agent.api.chat import ChatRequest, _incoming_messages
from mini_agent.config import get_settings
from mini_agent.extensions import include_service_modules
from mini_agent.main import app
from mini_agent.memory.compactor import RecentWindowCompactor, SummaryCompactor
from mini_agent.memory.manager import MemoryManager
from mini_agent.memory.models import MemoryEntry
from mini_agent.memory.stores.memory_store import InMemoryMemoryStore, InMemorySessionStore


class _ApiSummarizer:
    async def summarize(self, existing_summary, delta_messages):
        return "summary"


def test_chat_rejects_invalid_max_steps():
    client = TestClient(app)
    resp = client.post(
        "/api/chat",
        json={"messages": [{"role": "user", "content": "hi"}], "max_steps": 0},
    )
    assert resp.status_code == 422


def test_personal_chat_rejects_client_scope_override():
    client = TestClient(app)
    resp = client.post(
        "/api/chat",
        json={
            "messages": [{"role": "user", "content": "hi"}],
            "tenant_id": "evil",
        },
    )
    assert resp.status_code == 422


def test_tools_endpoint_respects_tool_mode_none(monkeypatch):
    monkeypatch.setenv("TOOL_MODE", "none")
    get_settings.cache_clear()

    client = TestClient(app)
    resp = client.get("/api/tools")

    assert resp.status_code == 200
    assert resp.json() == {"tools": []}


def test_add_memory_rejects_empty_content():
    client = TestClient(app)
    resp = client.post("/api/memories", json={"content": ""})
    assert resp.status_code == 422


def test_session_chat_uses_only_latest_user_message():
    req = ChatRequest.model_validate(
        {
            "session_id": "s1",
            "messages": [
                {"role": "user", "content": "old"},
                {"role": "assistant", "content": "old reply"},
                {"role": "user", "content": "new"},
            ],
        }
    )

    incoming = _incoming_messages(req)

    assert len(incoming) == 1
    assert incoming[0].role == "user"
    assert incoming[0].content == "new"


def test_session_api_scope_filters(monkeypatch):
    manager = MemoryManager(sessions=InMemorySessionStore(), memories=InMemoryMemoryStore())

    async def setup():
        await manager.create_session(tenant_id="t1", user_id="u1", app="job", title="u1")
        await manager.create_session(tenant_id="t1", user_id="u2", app="job", title="u2")

    import asyncio

    asyncio.run(setup())
    monkeypatch.setattr("mini_agent.api.sessions.get_memory_manager", lambda: manager)

    client = TestClient(app)
    resp = client.get("/api/sessions?tenant_id=t1&user_id=u1&app=job")

    assert resp.status_code == 200
    sessions = resp.json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["user_id"] == "u1"


def test_session_list_does_not_return_full_messages(monkeypatch):
    manager = MemoryManager(sessions=InMemorySessionStore(), memories=InMemoryMemoryStore())

    async def setup():
        session = await manager.create_session(title="chat")
        await manager.save_turn(
            session.id,
            [{"role": "user", "content": f"m{i}"} for i in range(3)],
        )

    import asyncio

    asyncio.run(setup())
    monkeypatch.setattr("mini_agent.api.sessions.get_memory_manager", lambda: manager)

    client = TestClient(app)
    resp = client.get("/api/sessions")

    assert resp.status_code == 200
    sessions = resp.json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["message_count"] == 3
    assert sessions[0]["messages"] == []


def test_memory_api_scope_filters(monkeypatch):
    manager = MemoryManager(sessions=InMemorySessionStore(), memories=InMemoryMemoryStore())

    async def setup():
        await manager.add_memory(
            MemoryEntry(tenant_id="t1", user_id="u1", app="job", content="Python")
        )
        await manager.add_memory(
            MemoryEntry(tenant_id="t1", user_id="u2", app="job", content="Python")
        )

    import asyncio

    asyncio.run(setup())
    monkeypatch.setattr("mini_agent.api.sessions.get_memory_manager", lambda: manager)

    client = TestClient(app)
    resp = client.get("/api/memories?tenant_id=t1&user_id=u1&app=job")

    assert resp.status_code == 200
    memories = resp.json()["memories"]
    assert len(memories) == 1
    assert memories[0]["user_id"] == "u1"


def test_session_detail_returns_full_messages_after_compaction(monkeypatch):
    manager = MemoryManager(
        sessions=InMemorySessionStore(),
        memories=InMemoryMemoryStore(),
        compactor=SummaryCompactor(_ApiSummarizer(), trigger_messages=10, keep_messages=4),
    )

    async def setup():
        await manager.save_turn(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(12)],
        )
        await manager.load_context("s1")

    import asyncio

    asyncio.run(setup())
    monkeypatch.setattr("mini_agent.api.sessions.get_memory_manager", lambda: manager)

    client = TestClient(app)
    resp = client.get("/api/sessions/s1")

    assert resp.status_code == 200
    body = resp.json()
    assert len(body["messages"]) == 12
    assert body["summary"]
    assert body["metadata"]["summary_until"] < len(body["messages"])


def test_session_compress_route_recent_strategy_does_not_update_summary(monkeypatch):
    manager = MemoryManager(
        sessions=InMemorySessionStore(),
        memories=InMemoryMemoryStore(),
        compactor=RecentWindowCompactor(4),
    )

    async def setup():
        await manager.save_turn(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(12)],
        )

    import asyncio

    asyncio.run(setup())
    monkeypatch.setattr("mini_agent.api.sessions.get_memory_manager", lambda: manager)

    client = TestClient(app)
    resp = client.post("/api/sessions/s1/compress")

    assert resp.status_code == 200
    assert resp.json() == {"message_count": 12, "summary": ""}
    session = asyncio.run(manager.sessions.get("s1"))
    assert session is not None
    assert "summary_until" not in session.metadata


def test_zhaopin_service_rejects_client_scope_override(monkeypatch):
    monkeypatch.setattr("services.zhaopin.api.get_memory_manager", lambda: object())
    client = TestClient(_app_with_zhaopin_service())
    resp = client.post(
        "/api/service/zhaopin/chat",
        json={
            "user_id": "u1",
            "tenant_id": "evil",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert resp.status_code == 422


def test_company_service_not_mounted_by_default():
    from fastapi import FastAPI

    test_app = FastAPI()
    include_service_modules(test_app, [])
    assert not any(
        getattr(route, "path", None) == "/api/service/zhaopin/chat"
        for route in test_app.routes
    )


def test_zhaopin_service_streams_session_event(monkeypatch):
    class FakeOrchestrator:
        async def run(self, messages, *, user_id, new_session=False, system_prompt=""):
            assert user_id == "u1"
            assert new_session is False
            assert [m.content for m in messages] == ["new"]
            yield Event(
                "session",
                {
                    "session_id": "s1",
                    "tenant_id": "ok",
                    "user_id": "u1",
                    "app": "zhaopin",
                    "namespace": "default",
                    "created": True,
                },
            )
            yield Event("done", None)

    monkeypatch.setattr("services.zhaopin.api.get_memory_manager", lambda: object())
    monkeypatch.setattr(
        "services.zhaopin.api.get_zhaopin_service_orchestrator",
        lambda: FakeOrchestrator(),
    )

    client = TestClient(_app_with_zhaopin_service())
    resp = client.post(
        "/api/service/zhaopin/chat",
        json={
            "user_id": "u1",
            "messages": [
                {"role": "user", "content": "old"},
                {"role": "assistant", "content": "old reply"},
                {"role": "user", "content": "new"},
            ],
        },
    )

    assert resp.status_code == 200
    assert "event: session" in resp.text
    assert '"session_id": "s1"' in resp.text


def test_service_extension_loader_mounts_router():
    client = TestClient(_app_with_zhaopin_service())
    resp = client.post(
        "/api/service/zhaopin/chat",
        json={"user_id": "u1", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 503


def _app_with_zhaopin_service():
    from fastapi import FastAPI

    test_app = FastAPI()
    test_app.include_router(health.router)
    test_app.include_router(chat.router)
    test_app.include_router(sessions.router)
    include_service_modules(test_app, ["services.zhaopin.api:router"])
    return test_app
