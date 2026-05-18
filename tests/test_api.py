from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.chat import ChatRequest, _incoming_messages
from app.main import app


def test_chat_rejects_invalid_max_steps():
    client = TestClient(app)
    resp = client.post(
        "/api/chat",
        json={"messages": [{"role": "user", "content": "hi"}], "max_steps": 0},
    )
    assert resp.status_code == 422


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
