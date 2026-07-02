"""Optional PostgreSQL memory store integration tests.

Run with:
MEMORY_POSTGRES_TEST_DSN=postgresql://... uv run --extra postgres pytest tests/test_postgres_memory.py
"""

from __future__ import annotations

import os
import uuid

import pytest

from mini_agent.memory.models import MemoryEntry
from mini_agent.memory.stores.postgres_store import PostgresMemoryStore, PostgresSessionStore


@pytest.fixture
def postgres_dsn() -> str:
    dsn = os.getenv("MEMORY_POSTGRES_TEST_DSN", "")
    if not dsn:
        pytest.skip("MEMORY_POSTGRES_TEST_DSN is not configured")
    return dsn


@pytest.fixture
def scope() -> dict[str, str]:
    value = uuid.uuid4().hex
    return {
        "tenant_id": f"test_tenant_{value}",
        "user_id": f"test_user_{value}",
        "app": "pytest",
        "namespace": "default",
    }


async def test_postgres_session_messages_are_normalized(postgres_dsn: str, scope: dict[str, str]):
    store = PostgresSessionStore(dsn=postgres_dsn)
    try:
        await store.append_messages(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(5)],
            **scope,
        )
        await store.append_messages("s1", [{"role": "assistant", "content": "m5"}], **scope)

        meta = await store.get("s1", include_messages=False, **scope)
        full = await store.get("s1", **scope)
        ranged = await store.get_messages("s1", 2, 4, **scope)
        recent = await store.get_recent_messages("s1", 2, **scope)

        assert meta is not None
        assert meta.messages == []
        assert meta.message_count == 6
        assert full is not None
        assert [m["content"] for m in full.messages] == ["m0", "m1", "m2", "m3", "m4", "m5"]
        assert [m["content"] for m in ranged] == ["m2", "m3", "m4"]
        assert [m["content"] for m in recent] == ["m4", "m5"]

        pool = await store._ensure_pool()
        async with pool.acquire() as conn:
            columns = await conn.fetch(
                """SELECT column_name FROM information_schema.columns
                   WHERE table_name='sessions'"""
            )
        assert "messages" not in {row["column_name"] for row in columns}
    finally:
        await store.delete("s1", **scope)
        await store.close()


async def test_postgres_memory_crud_and_scope_isolation(postgres_dsn: str, scope: dict[str, str]):
    store = PostgresMemoryStore(dsn=postgres_dsn)
    other_scope = {**scope, "user_id": f"{scope['user_id']}_other"}
    try:
        await store.add(MemoryEntry(id="m1", content="primary", tags=["work"], **scope))
        await store.add(MemoryEntry(id="m1", content="other", tags=["work"], **other_scope))

        primary = await store.get("m1", **scope)
        other = await store.get("m1", **other_scope)
        listed = await store.list_memories(tags=["work"], **scope)

        assert primary is not None
        assert other is not None
        assert primary.content == "primary"
        assert other.content == "other"
        assert [entry.content for entry in listed] == ["primary"]
    finally:
        await store.delete("m1", **scope)
        await store.delete("m1", **other_scope)
        await store.close()
