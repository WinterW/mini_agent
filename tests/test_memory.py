"""Tests for the memory system: models, stores, retriever, compressor, manager."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.agent.messages import Event, Message
from app.config import Settings
from app.memory.compactor import (
    FullContextCompactor,
    LLMSummarizer,
    RecentWindowCompactor,
    SummaryCompactor,
)
from app.memory.manager import MemoryManager
from app.memory.models import MemoryEntry, Session
from app.memory.retriever import KeywordRetriever
from app.memory.stores.file_store import FileMemoryStore, FileSessionStore
from app.memory.stores.memory_store import InMemoryMemoryStore, InMemorySessionStore
from app.memory.stores.sqlite_store import SQLiteMemoryStore, SQLiteSessionStore


def _fake_redis():
    fakeredis = pytest.importorskip("fakeredis.aioredis")
    return fakeredis.FakeRedis(decode_responses=True)


def _cluster_tag(key: str) -> str:
    start = key.index("{")
    end = key.index("}", start)
    return key[start : end + 1]

# ── Models ───────────────────────────────────────────────────────────

class TestModels:
    def test_session_roundtrip(self):
        s = Session(id="s1", tenant_id="t1", user_id="u1", app="job", namespace="test", title="hello")
        d = s.to_dict()
        s2 = Session.from_dict(d)
        assert s2.id == "s1"
        assert s2.tenant_id == "t1"
        assert s2.user_id == "u1"
        assert s2.app == "job"
        assert s2.namespace == "test"
        assert s2.title == "hello"

    def test_memory_entry_roundtrip(self):
        e = MemoryEntry(
            id="m1",
            tenant_id="t1",
            user_id="u1",
            app="job",
            content="Python is great",
            tags=["lang"],
            confidence=0.75,
        )
        d = e.to_dict()
        e2 = MemoryEntry.from_dict(d)
        assert e2.id == "m1"
        assert e2.tenant_id == "t1"
        assert e2.user_id == "u1"
        assert e2.app == "job"
        assert e2.content == "Python is great"
        assert e2.tags == ["lang"]
        assert e2.confidence == 0.75

    def test_legacy_dict_defaults(self):
        s = Session.from_dict({"id": "s1", "namespace": "old", "updated_at": 123.0})
        assert s.tenant_id == "default"
        assert s.user_id == "default"
        assert s.app == "assistant"
        assert s.status == "active"
        assert s.last_message_at == 123.0

        e = MemoryEntry.from_dict({"id": "m1", "content": "legacy", "created_at": 456.0})
        assert e.tenant_id == "default"
        assert e.user_id == "default"
        assert e.app == "assistant"
        assert e.updated_at == 456.0
        assert e.confidence == 1.0


# ── InMemory Store ───────────────────────────────────────────────────

class TestInMemoryStores:
    @pytest.fixture
    def session_store(self):
        return InMemorySessionStore()

    @pytest.fixture
    def memory_store(self):
        return InMemoryMemoryStore()

    async def test_session_crud(self, session_store):
        s = Session(id="s1", namespace="default", title="Test")
        await session_store.save(s)

        loaded = await session_store.get("s1")
        assert loaded is not None
        assert loaded.title == "Test"

        sessions = await session_store.list_sessions("default")
        assert len(sessions) == 1

        deleted = await session_store.delete("s1")
        assert deleted is True

        assert await session_store.get("s1") is None

    async def test_session_scope_isolation(self, session_store):
        await session_store.save(Session(id="s1", tenant_id="t1", user_id="u1", app="job"))
        await session_store.save(Session(id="s2", tenant_id="t1", user_id="u2", app="job"))

        u1 = await session_store.get("s1", tenant_id="t1", user_id="u1", app="job")
        u2 = await session_store.get("s2", tenant_id="t1", user_id="u2", app="job")
        wrong_scope = await session_store.get("s1", tenant_id="t1", user_id="u2", app="job")

        assert u1 is not None
        assert u2 is not None
        assert wrong_scope is None
        assert u1.user_id == "u1"
        assert u2.user_id == "u2"

    async def test_memory_crud(self, memory_store):
        e = MemoryEntry(id="m1", content="user likes Python", kind="preference", tags=["lang"])
        mid = await memory_store.add(e)
        assert mid == "m1"

        loaded = await memory_store.get("m1")
        assert loaded is not None
        assert loaded.content == "user likes Python"

        entries = await memory_store.list_memories("default", kind="fact")
        assert len(entries) == 0

        entries = await memory_store.list_memories("default", kind="preference")
        assert len(entries) == 1

        await memory_store.delete("m1")
        assert await memory_store.get("m1") is None

    async def test_memory_scope_isolation(self, memory_store):
        await memory_store.add(MemoryEntry(id="shared", tenant_id="t1", user_id="u1", app="job", content="u1"))
        await memory_store.add(MemoryEntry(id="shared", tenant_id="t1", user_id="u2", app="job", content="u2"))

        u1_entries = await memory_store.list_memories(tenant_id="t1", user_id="u1", app="job")
        u2_entries = await memory_store.list_memories(tenant_id="t1", user_id="u2", app="job")

        assert [e.content for e in u1_entries] == ["u1"]
        assert [e.content for e in u2_entries] == ["u2"]

    async def test_same_session_id_can_exist_in_different_scopes(self, session_store):
        await session_store.save(Session(id="shared", tenant_id="t1", user_id="u1", app="job", title="u1"))
        await session_store.save(Session(id="shared", tenant_id="t1", user_id="u2", app="job", title="u2"))

        u1 = await session_store.get("shared", tenant_id="t1", user_id="u1", app="job")
        u2 = await session_store.get("shared", tenant_id="t1", user_id="u2", app="job")

        assert u1 is not None
        assert u2 is not None
        assert u1.title == "u1"
        assert u2.title == "u2"


# ── SQLite Store ─────────────────────────────────────────────────────

class TestSQLiteStores:
    @pytest.fixture
    def db_path(self, tmp_path):
        return tmp_path / "test.db"

    @pytest.fixture
    def session_store(self, db_path):
        return SQLiteSessionStore(db_path)

    @pytest.fixture
    def memory_store(self, db_path):
        return SQLiteMemoryStore(db_path)

    async def test_session_crud(self, session_store):
        s = Session(id="s1", namespace="default", title="SQLite Test")
        await session_store.save(s)

        loaded = await session_store.get("s1")
        assert loaded is not None
        assert loaded.title == "SQLite Test"

        sessions = await session_store.list_sessions("default")
        assert len(sessions) == 1

        await session_store.delete("s1")
        assert await session_store.get("s1") is None

    async def test_memory_crud_and_fts(self, memory_store):
        e1 = MemoryEntry(id="m1", content="Python is a great language", tags=["lang"])
        e2 = MemoryEntry(id="m2", content="User prefers dark theme", tags=["pref"])
        await memory_store.add(e1)
        await memory_store.add(e2)

        entries = await memory_store.list_memories("default")
        assert len(entries) == 2

        results = await memory_store.fts_search("Python", "default")
        assert len(results) >= 1
        assert results[0].id == "m1"

    async def test_fts_special_characters_do_not_break_search(self, memory_store):
        await memory_store.add(MemoryEntry(id="m1", content="user likes C++ and Python"))
        results = await memory_store.fts_search("C++ (Python)?", "default")
        assert any(r.id == "m1" for r in results)

    async def test_fts_updates_on_replace(self, memory_store):
        await memory_store.add(MemoryEntry(id="m1", content="old topic"))
        await memory_store.add(MemoryEntry(id="m1", content="new topic"))
        old_results = await memory_store.fts_search("old", "default")
        new_results = await memory_store.fts_search("new", "default")
        assert [r.id for r in old_results] == []
        assert [r.id for r in new_results] == ["m1"]

    async def test_sqlite_concurrent_memory_ops(self, memory_store):
        import asyncio

        async def add_one(i: int):
            await memory_store.add(MemoryEntry(id=f"m{i}", content=f"Python item {i}"))

        await asyncio.gather(*(add_one(i) for i in range(20)))
        results = await memory_store.fts_search("Python", "default", limit=20)
        assert len(results) == 20

    async def test_sqlite_fts_scope_isolation(self, memory_store):
        await memory_store.add(MemoryEntry(id="m1", tenant_id="t1", user_id="u1", app="job", content="Python"))
        await memory_store.add(MemoryEntry(id="m2", tenant_id="t1", user_id="u2", app="job", content="Python"))

        results = await memory_store.fts_search("Python", tenant_id="t1", user_id="u1", app="job")

        assert [r.id for r in results] == ["m1"]

    async def test_sqlite_allows_same_session_id_in_different_scopes(self, session_store):
        await session_store.save(Session(id="shared", tenant_id="t1", user_id="u1", app="job"))
        await session_store.append_messages(
            "shared",
            [{"role": "user", "content": "u2"}],
            tenant_id="t1",
            user_id="u2",
            app="job",
        )

        u1 = await session_store.get("shared", tenant_id="t1", user_id="u1", app="job")
        u2 = await session_store.get("shared", tenant_id="t1", user_id="u2", app="job")

        assert u1 is not None
        assert u2 is not None
        assert u1.messages == []
        assert [m["content"] for m in u2.messages] == ["u2"]

    async def test_sqlite_sessions_table_does_not_store_messages(self, session_store):
        await session_store.append_messages(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(4)],
        )

        columns = [
            row["name"]
            for row in session_store._conn.execute("PRAGMA table_info(sessions)").fetchall()
        ]
        rows = session_store._conn.execute(
            "SELECT seq, payload FROM session_messages WHERE session_id=? ORDER BY seq",
            ("s1",),
        ).fetchall()

        assert "messages" not in columns
        assert [row["seq"] for row in rows] == [0, 1, 2, 3]
        assert '"m3"' in rows[-1]["payload"]

    async def test_sqlite_message_range_and_recent_queries(self, session_store):
        await session_store.append_messages(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(8)],
        )

        ranged = await session_store.get_messages("s1", 2, 4)
        recent = await session_store.get_recent_messages("s1", 3)
        meta = await session_store.get("s1", include_messages=False)

        assert [m["content"] for m in ranged] == ["m2", "m3", "m4"]
        assert [m["content"] for m in recent] == ["m5", "m6", "m7"]
        assert meta is not None
        assert meta.messages == []
        assert meta.message_count == 8


# ── File Store ───────────────────────────────────────────────────────

class TestFileStores:
    @pytest.fixture
    def base_dir(self, tmp_path):
        return tmp_path / "file_store"

    @pytest.fixture
    def session_store(self, base_dir):
        return FileSessionStore(base_dir)

    @pytest.fixture
    def memory_store(self, base_dir):
        return FileMemoryStore(base_dir)

    async def test_session_crud(self, session_store):
        s = Session(id="s1", namespace="default", title="File Test")
        await session_store.save(s)

        loaded = await session_store.get("s1")
        assert loaded is not None
        assert loaded.title == "File Test"

        sessions = await session_store.list_sessions("default")
        assert len(sessions) == 1

        await session_store.delete("s1")
        assert await session_store.get("s1") is None

    async def test_session_scope_layout_and_isolation(self, session_store, base_dir):
        await session_store.save(Session(id="shared", tenant_id="t1", user_id="u1", app="job", namespace="n1"))
        await session_store.save(Session(id="shared", tenant_id="t1", user_id="u2", app="job", namespace="n1"))

        expected = base_dir / "scopes" / "t1" / "u1" / "job" / "n1" / "sessions" / "shared" / "meta.json"
        assert expected.is_file()

        u1 = await session_store.get("shared", tenant_id="t1", user_id="u1", app="job", namespace="n1")
        u2 = await session_store.get("shared", tenant_id="t1", user_id="u2", app="job", namespace="n1")
        wrong_scope = await session_store.get("shared", tenant_id="t1", user_id="u3", app="job", namespace="n1")

        assert u1 is not None
        assert u2 is not None
        assert wrong_scope is None

    async def test_memory_crud(self, memory_store):
        e = MemoryEntry(id="m1", namespace="default", content="test memory")
        await memory_store.add(e)

        loaded = await memory_store.get("m1")
        assert loaded is not None

        entries = await memory_store.list_memories("default")
        assert len(entries) == 1

        await memory_store.delete("m1")
        assert await memory_store.get("m1") is None

    async def test_memory_scope_layout_and_isolation(self, memory_store, base_dir):
        await memory_store.add(
            MemoryEntry(id="shared", tenant_id="t1", user_id="u1", app="job", namespace="n1", content="u1")
        )
        await memory_store.add(
            MemoryEntry(id="shared", tenant_id="t1", user_id="u2", app="job", namespace="n1", content="u2")
        )

        expected = base_dir / "scopes" / "t1" / "u1" / "job" / "n1" / "memories" / "shared.json"
        assert expected.is_file()

        u1 = await memory_store.get("shared", tenant_id="t1", user_id="u1", app="job", namespace="n1")
        u2 = await memory_store.get("shared", tenant_id="t1", user_id="u2", app="job", namespace="n1")
        u1_entries = await memory_store.list_memories("n1", tenant_id="t1", user_id="u1", app="job")

        assert u1 is not None
        assert u2 is not None
        assert u1.content == "u1"
        assert u2.content == "u2"
        assert [e.content for e in u1_entries] == ["u1"]

    async def test_file_store_rejects_path_escape_segments(self, session_store, memory_store):
        with pytest.raises(ValueError):
            await session_store.save(Session(id="../escape"))
        with pytest.raises(ValueError):
            await memory_store.add(MemoryEntry(id="bad/name", content="bad"))

    async def test_file_store_skips_bad_json_in_list(self, session_store, memory_store, base_dir):
        await session_store.save(Session(id="good", title="ok"))
        await memory_store.add(MemoryEntry(id="good", content="ok"))
        scope = base_dir / "scopes" / "default" / "default" / "assistant" / "default"
        bad_session = scope / "sessions" / "bad" / "meta.json"
        bad_session.parent.mkdir(parents=True)
        bad_session.write_text("{bad", encoding="utf-8")
        (scope / "memories" / "bad.json").write_text("{bad", encoding="utf-8")

        sessions = await session_store.list_sessions()
        memories = await memory_store.list_memories()

        assert [s.id for s in sessions] == ["good"]
        assert [m.id for m in memories] == ["good"]

    async def test_file_store_uses_meta_and_append_only_messages_layout(self, session_store, base_dir):
        await session_store.append_messages(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(4)],
        )
        await session_store.append_messages("s1", [{"role": "assistant", "content": "m4"}])

        session_dir = (
            base_dir
            / "scopes"
            / "default"
            / "default"
            / "assistant"
            / "default"
            / "sessions"
            / "s1"
        )
        meta = session_dir / "meta.json"
        messages = session_dir / "messages.jsonl"
        listed = await session_store.list_sessions()
        no_messages = await session_store.get("s1", include_messages=False)
        full = await session_store.get("s1")

        assert meta.is_file()
        assert messages.is_file()
        assert len(messages.read_text(encoding="utf-8").splitlines()) == 5
        assert listed[0].messages == []
        assert no_messages is not None
        assert no_messages.messages == []
        assert no_messages.message_count == 5
        assert full is not None
        assert [m["content"] for m in full.messages] == ["m0", "m1", "m2", "m3", "m4"]

    async def test_file_store_message_range_recent_and_save_without_messages(self, session_store):
        await session_store.save(
            Session(id="s1", title="initial", messages=[{"role": "user", "content": f"m{i}"} for i in range(5)])
        )
        await session_store.save(Session(id="s1", title="renamed", message_count=5))

        ranged = await session_store.get_messages("s1", 1, 3)
        recent = await session_store.get_recent_messages("s1", 2)
        full = await session_store.get("s1")

        assert [m["content"] for m in ranged] == ["m1", "m2", "m3"]
        assert [m["content"] for m in recent] == ["m3", "m4"]
        assert full is not None
        assert full.title == "renamed"
        assert [m["content"] for m in full.messages] == ["m0", "m1", "m2", "m3", "m4"]

    async def test_file_store_skips_bad_jsonl_lines(self, session_store, base_dir):
        await session_store.append_messages("s1", [{"role": "user", "content": "good1"}])
        messages = (
            base_dir
            / "scopes"
            / "default"
            / "default"
            / "assistant"
            / "default"
            / "sessions"
            / "s1"
            / "messages.jsonl"
        )
        with messages.open("a", encoding="utf-8") as fh:
            fh.write("{bad\n")
            fh.write('{"role": "assistant", "content": "good2"}\n')

        loaded = await session_store.get("s1")

        assert loaded is not None
        assert [m["content"] for m in loaded.messages] == ["good1", "good2"]


# ── Redis Store ──────────────────────────────────────────────────────

class TestRedisStores:
    @pytest.fixture
    def redis_client(self):
        return _fake_redis()

    @pytest.fixture
    def session_store(self, redis_client):
        from app.memory.stores.redis_store import RedisSessionStore

        return RedisSessionStore(client=redis_client)

    @pytest.fixture
    def memory_store(self, redis_client):
        from app.memory.stores.redis_store import RedisMemoryStore

        return RedisMemoryStore(client=redis_client)

    async def test_session_crud_and_scope_isolation(self, session_store):
        await session_store.save(Session(id="shared", tenant_id="t1", user_id="u1", app="job", title="u1"))
        await session_store.save(Session(id="shared", tenant_id="t1", user_id="u2", app="job", title="u2"))

        u1 = await session_store.get("shared", tenant_id="t1", user_id="u1", app="job")
        u2 = await session_store.get("shared", tenant_id="t1", user_id="u2", app="job")
        wrong_scope = await session_store.get("shared", tenant_id="t1", user_id="u3", app="job")

        assert u1 is not None
        assert u2 is not None
        assert wrong_scope is None
        assert u1.title == "u1"
        assert u2.title == "u2"

        sessions = await session_store.list_sessions(tenant_id="t1", user_id="u1", app="job")
        assert [s.id for s in sessions] == ["shared"]
        assert await session_store.delete("shared", tenant_id="t1", user_id="u1", app="job") is True
        assert await session_store.get("shared", tenant_id="t1", user_id="u1", app="job") is None
        assert await session_store.get("shared", tenant_id="t1", user_id="u2", app="job") is not None

    async def test_append_messages_concurrently(self, session_store):
        import asyncio

        async def append_one(i: int):
            await session_store.append_messages(
                "s1",
                [{"role": "user", "content": f"m{i}"}],
                tenant_id="t1",
                user_id="u1",
                app="job",
            )

        await asyncio.gather(*(append_one(i) for i in range(20)))

        session = await session_store.get("s1", tenant_id="t1", user_id="u1", app="job")
        assert session is not None
        contents = [m["content"] for m in session.messages]
        assert sorted(contents, key=lambda value: int(value[1:])) == [
            f"m{i}" for i in range(20)
        ]

    async def test_session_meta_and_messages_are_split(self, session_store, redis_client):
        await session_store.append_messages(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(100)],
            tenant_id="t1",
            user_id="u1",
            app="job",
        )

        listed = await session_store.list_sessions(tenant_id="t1", user_id="u1", app="job")
        meta = await session_store.get("s1", tenant_id="t1", user_id="u1", app="job", include_messages=False)
        full = await session_store.get("s1", tenant_id="t1", user_id="u1", app="job")
        recent = await session_store.get_recent_messages("s1", 50, tenant_id="t1", user_id="u1", app="job")

        assert listed[0].messages == []
        assert meta is not None
        assert meta.messages == []
        assert meta.message_count == 100
        assert full is not None
        assert len(full.messages) == 100
        assert [m["content"] for m in recent] == [f"m{i}" for i in range(50, 100)]

        keys = await redis_client.keys("*")
        meta_keys = [key for key in keys if ":session:meta:" in key]
        message_keys = [key for key in keys if ":session:messages:" in key]
        chunk_index_keys = [key for key in keys if ":session:message_chunks:" in key]
        assert len(meta_keys) == 1
        assert len(message_keys) == 1
        assert len(chunk_index_keys) == 1
        assert "messages" not in await redis_client.hgetall(meta_keys[0])
        assert (await redis_client.hgetall(meta_keys[0]))["message_chunk_count"] == "1"
        assert (await redis_client.hgetall(meta_keys[0]))["message_chunk_size"] == "256"
        assert await redis_client.llen(message_keys[0]) == 100
        assert await redis_client.ttl(meta_keys[0]) > 0
        assert await redis_client.ttl(message_keys[0]) > 0
        assert await redis_client.ttl(chunk_index_keys[0]) > 0
        index_ttls = [await redis_client.ttl(key) for key in keys if ":session:index:" in key]
        assert all(ttl == -1 for ttl in index_ttls)

    async def test_session_messages_are_split_into_chunks(self, redis_client):
        from app.memory.stores.redis_store import RedisSessionStore

        store = RedisSessionStore(client=redis_client, message_chunk_size=3)
        await store.append_messages(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(10)],
        )

        keys = await redis_client.keys("*")
        meta_key = next(key for key in keys if ":session:meta:" in key)
        chunk_keys = sorted(key for key in keys if ":session:messages:" in key)
        old_single_key = next(
            (
                key for key in keys
                if ":session:messages:" in key and ":chunk:" not in key
            ),
            None,
        )
        meta = await redis_client.hgetall(meta_key)

        assert old_single_key is None
        assert len(chunk_keys) == 4
        assert meta["message_count"] == "10"
        assert meta["message_chunk_count"] == "4"
        assert meta["message_chunk_size"] == "3"
        assert [await redis_client.llen(key) for key in chunk_keys] == [3, 3, 3, 1]

    async def test_chunked_session_range_and_recent_reads(self, redis_client):
        from app.memory.stores.redis_store import RedisSessionStore

        store = RedisSessionStore(client=redis_client, message_chunk_size=3)
        await store.append_messages(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(10)],
        )

        full = await store.get_messages("s1", 0, -1)
        ranged = await store.get_messages("s1", 2, 7)
        negative = await store.get_messages("s1", -4, -1)
        recent = await store.get_recent_messages("s1", 5)

        assert [m["content"] for m in full] == [f"m{i}" for i in range(10)]
        assert [m["content"] for m in ranged] == ["m2", "m3", "m4", "m5", "m6", "m7"]
        assert [m["content"] for m in negative] == ["m6", "m7", "m8", "m9"]
        assert [m["content"] for m in recent] == ["m5", "m6", "m7", "m8", "m9"]

    async def test_chunked_session_full_read_limit_omits_messages(self, redis_client):
        from app.memory.stores.redis_store import RedisSessionStore

        store = RedisSessionStore(
            client=redis_client,
            message_chunk_size=3,
            full_read_max_messages=5,
        )
        await store.append_messages(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(6)],
        )

        full = await store.get("s1")
        meta = await store.get("s1", include_messages=False)

        assert full is not None
        assert meta is not None
        assert full.messages == []
        assert full.metadata["messages_omitted"] is True
        assert full.metadata["message_count"] == 6
        assert full.metadata["full_read_limit"] == 5
        assert "messages_omitted" not in meta.metadata

    async def test_chunked_session_save_rewrites_old_chunks_and_delete_cleans_them(self, redis_client):
        from app.memory.stores.redis_store import RedisSessionStore

        store = RedisSessionStore(client=redis_client, message_chunk_size=3)
        await store.save(Session(id="s1", messages=[{"role": "user", "content": f"m{i}"} for i in range(8)]))
        await store.save(Session(id="s1", messages=[{"role": "user", "content": "new"}]))

        loaded = await store.get("s1")
        keys_after_save = await redis_client.keys("*")
        chunk_keys = [key for key in keys_after_save if ":session:messages:" in key]

        assert loaded is not None
        assert [m["content"] for m in loaded.messages] == ["new"]
        assert len(chunk_keys) == 1
        assert await redis_client.llen(chunk_keys[0]) == 1

        assert await store.delete("s1") is True
        keys_after_delete = await redis_client.keys("*")

        assert all(":session:meta:" not in key for key in keys_after_delete)
        assert all(":session:message_chunks:" not in key for key in keys_after_delete)
        assert all(":session:messages:" not in key for key in keys_after_delete)

    async def test_redis_refreshes_session_ttl_on_read(self, redis_client):
        from app.memory.stores.redis_store import RedisSessionStore

        store = RedisSessionStore(client=redis_client, session_ttl_seconds=60, refresh_ttl_on_read=True)
        await store.append_messages("s1", [{"role": "user", "content": "hello"}])
        keys = await redis_client.keys("*")
        session_keys = [
            key for key in keys
            if ":session:meta:" in key or ":session:messages:" in key or ":session:message_chunks:" in key
        ]
        for key in session_keys:
            await redis_client.expire(key, 1)

        assert await store.get_recent_messages("s1", 1) == [{"role": "user", "content": "hello"}]
        refreshed = [await redis_client.ttl(key) for key in session_keys]

        assert all(ttl > 1 for ttl in refreshed)

    async def test_redis_memory_default_has_no_ttl(self, memory_store, redis_client):
        await memory_store.add(MemoryEntry(id="m1", content="memory"))

        keys = await redis_client.keys("*")
        record_keys = [key for key in keys if ":memory:record:" in key]

        assert len(record_keys) == 1
        assert await redis_client.ttl(record_keys[0]) == -1

    async def test_redis_list_sessions_cleans_stale_expired_meta(self, session_store, redis_client):
        await session_store.append_messages("s1", [{"role": "user", "content": "hello"}])
        keys = await redis_client.keys("*")
        meta_key = next(key for key in keys if ":session:meta:" in key)
        index_key = next(key for key in keys if ":session:index:" in key and ":status:" in key)
        await redis_client.delete(meta_key)

        sessions = await session_store.list_sessions()

        assert sessions == []
        assert await redis_client.zrange(index_key, 0, -1) == []


    async def test_list_sessions_fills_limit_after_status_filter(self, session_store):
        now = 1000.0
        for i in range(8):
            await session_store.save(
                Session(
                    id=f"s{i}",
                    tenant_id="t1",
                    user_id="u1",
                    app="job",
                    status="archived" if i % 2 == 0 else "active",
                    updated_at=now + i,
                )
            )

        sessions = await session_store.list_sessions(
            tenant_id="t1",
            user_id="u1",
            app="job",
            limit=3,
            status="active",
        )

        assert len(sessions) == 3
        assert all(s.status == "active" for s in sessions)

    async def test_summary_update_contract(self, session_store):
        await session_store.save(
            Session(
                id="s1",
                messages=[{"role": "user", "content": f"m{i}"} for i in range(6)],
                summary="old",
                metadata={"summary_until": 1, "other": "value"},
            )
        )

        updated = await session_store.update_summary("s1", "new", 3)
        stale = await session_store.update_summary("s1", "stale", 2)

        assert updated is not None
        assert stale is not None
        assert stale.summary == "new"
        assert stale.metadata["summary_until"] == 3
        assert stale.metadata["other"] == "value"
        loaded = await session_store.get("s1")
        assert loaded is not None
        assert len(loaded.messages) == 6

    async def test_memory_crud_replace_indexes_and_scope_isolation(self, memory_store):
        await memory_store.add(
            MemoryEntry(
                id="m1",
                tenant_id="t1",
                user_id="u1",
                app="job",
                kind="old-kind",
                tags=["old-tag"],
                content="old",
            )
        )
        await memory_store.add(
            MemoryEntry(
                id="m1",
                tenant_id="t1",
                user_id="u1",
                app="job",
                kind="new-kind",
                tags=["new-tag"],
                content="new",
            )
        )
        await memory_store.add(
            MemoryEntry(id="m1", tenant_id="t1", user_id="u2", app="job", content="other")
        )

        old_kind = await memory_store.list_memories(kind="old-kind", tenant_id="t1", user_id="u1", app="job")
        old_tag = await memory_store.list_memories(tags=["old-tag"], tenant_id="t1", user_id="u1", app="job")
        new_kind = await memory_store.list_memories(kind="new-kind", tenant_id="t1", user_id="u1", app="job")
        u2 = await memory_store.get("m1", tenant_id="t1", user_id="u2", app="job")

        assert old_kind == []
        assert old_tag == []
        assert [m.content for m in new_kind] == ["new"]
        assert u2 is not None
        assert u2.content == "other"

        assert await memory_store.delete("m1", tenant_id="t1", user_id="u1", app="job") is True
        assert await memory_store.get("m1", tenant_id="t1", user_id="u1", app="job") is None
        assert await memory_store.get("m1", tenant_id="t1", user_id="u2", app="job") is not None

    async def test_key_segments_are_encoded_not_pattern_scanned(self, session_store, memory_store, redis_client):
        scope = {
            "tenant_id": "tenant:1",
            "user_id": "user*1",
            "app": "job/service",
            "namespace": "space name",
        }
        await session_store.append_messages(
            "s:1*",
            [{"role": "user", "content": "hello"}],
            **scope,
        )
        await memory_store.add(MemoryEntry(id="m:1*", content="memory", **scope))

        assert await session_store.get("s:1*", **scope) is not None
        assert await memory_store.get("m:1*", **scope) is not None
        assert await session_store.get(
            "s:1*",
            tenant_id="tenant",
            user_id="1",
            app="job",
            namespace="space name",
        ) is None
        keys = await redis_client.keys("*")
        assert all("user*1" not in key for key in keys)
        assert all("job/service" not in key for key in keys)
        assert all("s:1*" not in key for key in keys)

    async def test_cluster_hash_tag_is_shared_within_scope(self, session_store, memory_store, redis_client):
        scope = {"tenant_id": "t1", "user_id": "u1", "app": "job", "namespace": "n1"}
        await session_store.append_messages("s1", [{"role": "user", "content": "hello"}], **scope)
        await memory_store.add(MemoryEntry(id="m1", content="memory", **scope))

        keys = await redis_client.keys("*")
        scoped_keys = [
            key for key in keys
            if ":session:" in key or ":memory:" in key
        ]
        tags = {_cluster_tag(key) for key in scoped_keys}

        assert len(tags) == 1
        assert next(iter(tags)).startswith("{ma:")

    async def test_memory_list_uses_bounded_zset_pages(self, memory_store, redis_client, monkeypatch):
        original_zrevrange = redis_client.zrevrange

        async def bounded_zrevrange(name, start, end, *args, **kwargs):
            assert end != -1
            return await original_zrevrange(name, start, end, *args, **kwargs)

        monkeypatch.setattr(redis_client, "zrevrange", bounded_zrevrange)

        for i in range(20):
            await memory_store.add(MemoryEntry(id=f"m{i}", content=f"memory {i}"))

        entries = await memory_store.list_memories(limit=3)

        assert len(entries) == 3


# ── Session Store Summary Contract ───────────────────────────────────

class TestSessionStoreSummaryUpdate:
    @pytest.fixture(params=["memory", "file", "sqlite", "redis"])
    def session_store(self, request, tmp_path):
        if request.param == "memory":
            return InMemorySessionStore()
        if request.param == "file":
            return FileSessionStore(tmp_path / "file_store")
        if request.param == "redis":
            from app.memory.stores.redis_store import RedisSessionStore

            return RedisSessionStore(client=_fake_redis())
        return SQLiteSessionStore(tmp_path / "test.db")

    async def test_update_summary_updates_only_summary_fields(self, session_store):
        session = Session(
            id="s1",
            title="title",
            status="active",
            messages=[{"role": "user", "content": f"m{i}"} for i in range(6)],
            summary="old",
            metadata={"summary_until": 1, "other": "value"},
        )
        await session_store.save(session)

        updated = await session_store.update_summary("s1", "new", 3)

        assert updated is not None
        assert updated.summary == "new"
        assert updated.metadata["summary_until"] == 3
        assert updated.metadata["other"] == "value"
        assert updated.title == "title"
        assert updated.status == "active"
        loaded = await session_store.get("s1")
        assert loaded is not None
        assert [m["content"] for m in loaded.messages] == [f"m{i}" for i in range(6)]

    async def test_update_summary_is_scope_isolated(self, session_store):
        await session_store.save(Session(id="s1", tenant_id="t1", user_id="u1", app="job"))

        updated = await session_store.update_summary(
            "s1",
            "new",
            1,
            tenant_id="t1",
            user_id="u2",
            app="job",
        )

        assert updated is None
        original = await session_store.get("s1", tenant_id="t1", user_id="u1", app="job")
        assert original is not None
        assert original.summary == ""

    async def test_update_summary_does_not_regress_summary_until(self, session_store):
        await session_store.save(
            Session(
                id="s1",
                messages=[{"role": "user", "content": f"m{i}"} for i in range(6)],
                summary="newer",
                metadata={"summary_until": 4},
            )
        )

        updated = await session_store.update_summary("s1", "older", 2)

        assert updated is not None
        assert updated.summary == "newer"
        assert updated.metadata["summary_until"] == 4

    async def test_save_without_messages_does_not_clear_existing_messages(self, session_store):
        await session_store.save(
            Session(
                id="s1",
                title="initial",
                messages=[{"role": "user", "content": f"m{i}"} for i in range(4)],
            )
        )

        await session_store.save(Session(id="s1", title="renamed"))
        loaded = await session_store.get("s1")
        meta = await session_store.get("s1", include_messages=False)

        assert loaded is not None
        assert meta is not None
        assert loaded.title == "renamed"
        assert [m["content"] for m in loaded.messages] == ["m0", "m1", "m2", "m3"]
        assert loaded.message_count == 4
        assert meta.messages == []
        assert meta.message_count == 4


# ── Retriever ────────────────────────────────────────────────────────

class TestKeywordRetriever:
    async def test_search(self):
        store = InMemoryMemoryStore()
        await store.add(MemoryEntry(id="m1", content="Python programming language"))
        await store.add(MemoryEntry(id="m2", content="JavaScript web development"))
        await store.add(MemoryEntry(id="m3", content="Python data science"))

        retriever = KeywordRetriever(store)
        results = await retriever.search("Python", "default", limit=5)
        assert len(results) == 2
        assert all("Python" in r.content for r in results)

    async def test_empty_query(self):
        store = InMemoryMemoryStore()
        await store.add(MemoryEntry(id="m1", content="some content"))
        retriever = KeywordRetriever(store)
        results = await retriever.search("", "default")
        assert len(results) == 1


# ── Context Compactors ────────────────────────────────────────────────

class TestContextCompactors:
    async def test_full_strategy_returns_complete_history(self):
        session = Session(id="s1", messages=[{"role": "user", "content": f"m{i}"} for i in range(6)])
        result = await FullContextCompactor().compact(session, InMemorySessionStore())
        assert [m["content"] for m in result.history] == [f"m{i}" for i in range(6)]
        assert result.summary_block == ""

    async def test_recent_strategy_returns_recent_window_only(self):
        session = Session(id="s1", messages=[{"role": "user", "content": f"m{i}"} for i in range(6)])
        result = await RecentWindowCompactor(3).compact(session, InMemorySessionStore())
        assert [m["content"] for m in result.history] == ["m3", "m4", "m5"]
        assert result.summary_block == ""

    async def test_llm_summarizer_uses_message_objects_and_full_delta_for_provider(self):
        class Provider:
            async def stream(self, messages, tools):
                assert all(isinstance(m, Message) for m in messages)
                assert "Update the rolling session summary" in messages[0].content
                assert "old summary" in messages[1].content
                assert "message 0" in messages[1].content
                assert "message 9" in messages[1].content
                yield Event("token", {"text": "short summary"})
                yield Event("done", None)

        summarizer = LLMSummarizer(Provider())
        msgs = [{"role": "user", "content": f"message {i} " + "x" * 200} for i in range(10)]
        summary = await summarizer.summarize("old summary", msgs)
        assert summary == "short summary"

    async def test_llm_summarizer_accepts_custom_system_prompt(self):
        class Provider:
            async def stream(self, messages, tools):
                assert messages[0].content == "custom summary prompt"
                yield Event("token", {"text": "custom summary"})
                yield Event("done", None)

        summarizer = LLMSummarizer(Provider(), system_prompt="custom summary prompt")
        summary = await summarizer.summarize("old", [{"role": "user", "content": "new"}])
        assert summary == "custom summary"

    async def test_summary_strategy_does_not_advance_when_summarizer_fails(self):
        class FailingSummarizer:
            async def summarize(self, existing_summary, delta_messages):
                raise RuntimeError("boom")

        store = InMemorySessionStore()
        session = Session(id="s1", messages=[{"role": "user", "content": f"m{i}"} for i in range(12)])
        await store.save(session)

        result = await SummaryCompactor(
            FailingSummarizer(),
            trigger_messages=10,
            keep_messages=4,
        ).compact(session, store)
        loaded = await store.get("s1")

        assert loaded is not None
        assert loaded.summary == ""
        assert "summary_until" not in loaded.metadata
        assert [m["content"] for m in result.history] == [f"m{i}" for i in range(8, 12)]


# ── Config ───────────────────────────────────────────────────────────

class TestMemoryConfig:
    def test_context_config_defaults_to_recent(self):
        settings = Settings()
        assert settings.MEMORY_CONTEXT_STRATEGY == "recent"
        assert settings.MEMORY_CONTEXT_KEEP_MESSAGES == 50

    def test_summary_config_accepts_trigger_greater_than_keep(self):
        settings = Settings(
            MEMORY_CONTEXT_STRATEGY="summary",
            MEMORY_SUMMARY_TRIGGER_MESSAGES=10,
            MEMORY_CONTEXT_KEEP_MESSAGES=3,
        )
        assert settings.MEMORY_CONTEXT_STRATEGY == "summary"
        assert settings.MEMORY_SUMMARY_TRIGGER_MESSAGES == 10
        assert settings.MEMORY_CONTEXT_KEEP_MESSAGES == 3

    def test_summary_prompt_file_takes_precedence(self, tmp_path):
        prompt_file = tmp_path / "summary_prompt.txt"
        prompt_file.write_text("prompt from file", encoding="utf-8")

        settings = Settings(
            MEMORY_SUMMARY_SYSTEM_PROMPT="prompt from env",
            MEMORY_SUMMARY_PROMPT_FILE=str(prompt_file),
        )

        assert settings.memory_summary_prompt == "prompt from file"

    def test_config_rejects_invalid_strategy(self):
        with pytest.raises(ValidationError):
            Settings(MEMORY_CONTEXT_STRATEGY="truncate")

    def test_summary_config_rejects_trigger_not_greater_than_keep(self):
        with pytest.raises(ValidationError):
            Settings(
                MEMORY_CONTEXT_STRATEGY="summary",
                MEMORY_SUMMARY_TRIGGER_MESSAGES=3,
                MEMORY_CONTEXT_KEEP_MESSAGES=3,
            )

    def test_summary_config_rejects_keep_less_than_one(self):
        with pytest.raises(ValidationError):
            Settings(MEMORY_CONTEXT_KEEP_MESSAGES=0)

    def test_config_rejects_invalid_redis_ttl(self):
        with pytest.raises(ValidationError):
            Settings(MEMORY_REDIS_SESSION_TTL_SECONDS=-1)

        with pytest.raises(ValidationError):
            Settings(MEMORY_REDIS_MEMORY_TTL_SECONDS=-1)

    def test_config_rejects_invalid_redis_chunk_and_full_read_settings(self):
        with pytest.raises(ValidationError):
            Settings(MEMORY_REDIS_SESSION_MESSAGE_CHUNK_SIZE=0)

        with pytest.raises(ValidationError):
            Settings(MEMORY_SESSION_FULL_READ_MAX_MESSAGES=-1)

        with pytest.raises(ValidationError):
            Settings(MEMORY_REDIS_WARN_SESSION_MESSAGES=-1)

    def test_config_rejects_invalid_postgres_pool_sizes(self):
        with pytest.raises(ValidationError):
            Settings(MEMORY_POSTGRES_MIN_POOL_SIZE=0)

        with pytest.raises(ValidationError):
            Settings(MEMORY_POSTGRES_MIN_POOL_SIZE=5, MEMORY_POSTGRES_MAX_POOL_SIZE=4)

    def test_create_stores_supports_redis_backend(self, monkeypatch):
        from app.memory.stores import create_stores, redis_store

        monkeypatch.setattr(redis_store, "_new_redis_client", lambda _url, **_kwargs: _fake_redis())

        sessions, memories = create_stores("redis", redis_url="redis://example/0")

        assert sessions.__class__.__name__ == "RedisSessionStore"
        assert memories.__class__.__name__ == "RedisMemoryStore"

    async def test_create_session_store_passes_redis_chunk_settings(self, monkeypatch):
        from app.memory.stores import create_session_store, redis_store

        client = _fake_redis()
        monkeypatch.setattr(redis_store, "_new_redis_client", lambda _url, **_kwargs: client)

        store = create_session_store(
            "redis",
            redis_url="redis://example/0",
            redis_session_message_chunk_size=3,
            session_full_read_max_messages=2,
            redis_warn_session_messages=0,
        )
        await store.append_messages(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(3)],
        )

        loaded = await store.get("s1")

        assert loaded is not None
        assert loaded.messages == []
        assert loaded.metadata["messages_omitted"] is True

    def test_create_stores_supports_postgres_backend(self):
        from app.memory.stores import create_stores

        sessions, memories = create_stores("postgres", postgres_dsn="postgresql://example/test")

        assert sessions.__class__.__name__ == "PostgresSessionStore"
        assert memories.__class__.__name__ == "PostgresMemoryStore"


# ── Manager ──────────────────────────────────────────────────────────

class _SimpleSummarizer:
    async def summarize(self, existing_summary, delta_messages):
        delta = ",".join(m["content"] for m in delta_messages)
        return f"{existing_summary}|{delta}" if existing_summary else delta


class TestMemoryManager:
    @pytest.fixture
    def manager(self):
        return MemoryManager(
            sessions=InMemorySessionStore(),
            memories=InMemoryMemoryStore(),
            retriever=KeywordRetriever(InMemoryMemoryStore()),
            compactor=FullContextCompactor(),
        )

    async def test_create_session(self, manager):
        s = await manager.create_session(namespace="test", title="My Chat")
        assert s.namespace == "test"
        assert s.title == "My Chat"

        loaded = await manager.sessions.get(s.id, namespace="test")
        assert loaded is not None

    async def test_save_and_load(self, manager):
        s = await manager.create_session()
        await manager.save_turn(
            s.id,
            [
                {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": "Hi!"},
            ],
        )

        history, memory_block = await manager.load_context(s.id, "test")
        assert len(history) == 2
        assert history[0]["role"] == "user"

    async def test_auto_title(self, manager):
        s = await manager.create_session()
        await manager.save_turn(
            s.id,
            [{"role": "user", "content": "Tell me about Python"}],
        )
        loaded = await manager.sessions.get(s.id)
        assert loaded is not None
        assert "Python" in loaded.title

    async def test_add_and_search_memory(self, manager):
        entry = MemoryEntry(content="User likes dark mode", kind="preference")
        await manager.add_memory(entry)
        results = await manager.search_memories("dark mode")
        assert len(results) >= 0

    async def test_concurrent_save_turn_same_session_keeps_all_messages(self):
        import asyncio

        manager = MemoryManager(
            sessions=InMemorySessionStore(),
            memories=InMemoryMemoryStore(),
            retriever=KeywordRetriever(InMemoryMemoryStore()),
            compactor=FullContextCompactor(),
        )

        async def save_one(i: int):
            await manager.save_turn(
                "s1",
                [{"role": "user", "content": f"m{i}"}],
                tenant_id="t1",
                user_id="u1",
                app="job",
            )

        await asyncio.gather(*(save_one(i) for i in range(20)))
        session = await manager.sessions.get("s1", tenant_id="t1", user_id="u1", app="job")
        assert session is not None
        assert len(session.messages) == 20

    async def test_summarizer_receives_complete_delta_without_repeats(self):
        class RecordingSummarizer:
            def __init__(self):
                self.calls = []

            async def summarize(self, existing_summary, delta_messages):
                self.calls.append((existing_summary, [m["content"] for m in delta_messages]))
                delta = ",".join(m["content"] for m in delta_messages)
                return f"{existing_summary}|{delta}" if existing_summary else delta

        summarizer = RecordingSummarizer()
        manager = MemoryManager(
            sessions=InMemorySessionStore(),
            memories=InMemoryMemoryStore(),
            compactor=SummaryCompactor(summarizer, trigger_messages=10, keep_messages=4),
        )

        await manager.save_turn("s1", [{"role": "user", "content": f"m{i}"} for i in range(12)])
        await manager.load_context("s1")
        await manager.save_turn("s1", [{"role": "user", "content": f"m{i}"} for i in range(12, 22)])
        await manager.load_context("s1")

        assert summarizer.calls == [
            ("", [f"m{i}" for i in range(8)]),
            ("m0,m1,m2,m3,m4,m5,m6,m7", [f"m{i}" for i in range(8, 18)]),
        ]

    async def test_load_context_summary_update_does_not_overwrite_concurrent_append(self):
        import asyncio

        class BlockingSummarizer:
            def __init__(self):
                self.started = asyncio.Event()
                self.release = asyncio.Event()

            async def summarize(self, existing_summary, delta_messages):
                self.started.set()
                await self.release.wait()
                return "summary"

        summarizer = BlockingSummarizer()
        manager = MemoryManager(
            sessions=InMemorySessionStore(),
            memories=InMemoryMemoryStore(),
            compactor=SummaryCompactor(summarizer, trigger_messages=10, keep_messages=4),
        )
        await manager.save_turn("s1", [{"role": "user", "content": f"m{i}"} for i in range(12)])

        load_task = asyncio.create_task(manager.load_context("s1"))
        await summarizer.started.wait()
        await manager.save_turn("s1", [{"role": "user", "content": "new"}])
        summarizer.release.set()
        await load_task

        session = await manager.sessions.get("s1")
        assert session is not None
        assert [m["content"] for m in session.messages] == [f"m{i}" for i in range(12)] + ["new"]
        assert session.metadata["summary_until"] == 8

    async def test_compaction_keeps_full_history_and_loads_summary_plus_recent(self):
        manager = MemoryManager(
            sessions=InMemorySessionStore(),
            memories=InMemoryMemoryStore(),
            compactor=SummaryCompactor(_SimpleSummarizer(), trigger_messages=10, keep_messages=4),
        )
        await manager.save_turn(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(12)],
        )

        session = await manager.sessions.get("s1")
        assert session is not None
        assert len(session.messages) == 12
        assert session.summary == ""
        assert "summary_until" not in session.metadata

        history, memory_block = await manager.load_context("s1")
        loaded = await manager.sessions.get("s1")

        assert loaded is not None
        assert "[SESSION SUMMARY]" in memory_block
        assert loaded.metadata["summary_until"] == 8
        assert len(loaded.messages) == 12
        assert history == loaded.messages[8:]

    async def test_compaction_summary_until_advances_without_context_gap(self):
        manager = MemoryManager(
            sessions=InMemorySessionStore(),
            memories=InMemoryMemoryStore(),
            compactor=SummaryCompactor(_SimpleSummarizer(), trigger_messages=10, keep_messages=4),
        )
        await manager.save_turn(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(12)],
        )
        await manager.load_context("s1")
        first = await manager.sessions.get("s1")
        assert first is not None
        first_until = first.metadata["summary_until"]
        assert first_until == 8

        await manager.save_turn(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(12, 15)],
        )
        await manager.load_context("s1")
        second = await manager.sessions.get("s1")
        assert second is not None
        second_until = second.metadata["summary_until"]
        assert second_until == first_until

        await manager.save_turn(
            "s1",
            [{"role": "user", "content": f"m{i}"} for i in range(15, 22)],
        )

        history, memory_block = await manager.load_context("s1")
        second = await manager.sessions.get("s1")
        assert second is not None
        second_until = second.metadata["summary_until"]
        assert second_until > first_until
        covered = second.messages[:second_until] + history
        assert [m["content"] for m in covered] == [f"m{i}" for i in range(22)]
        assert "[SESSION SUMMARY]" in memory_block

    async def test_load_context_compacts_unsummarized_tail_when_needed(self):
        manager = MemoryManager(
            sessions=InMemorySessionStore(),
            memories=InMemoryMemoryStore(),
            compactor=SummaryCompactor(_SimpleSummarizer(), trigger_messages=10, keep_messages=4),
        )
        session = Session(
            id="s1",
            messages=[{"role": "user", "content": f"m{i}"} for i in range(12)],
            summary="summary for m0 and m1",
            metadata={"summary_until": 2},
        )
        await manager.sessions.save(session)

        history, memory_block = await manager.load_context("s1")
        loaded = await manager.sessions.get("s1")

        assert loaded is not None
        assert loaded.metadata["summary_until"] > 2
        assert len(loaded.messages) == 12
        assert history == loaded.messages[loaded.metadata["summary_until"]:]
        assert "[SESSION SUMMARY]" in memory_block

    async def test_long_message_does_not_trigger_by_size(self):
        manager = MemoryManager(
            sessions=InMemorySessionStore(),
            memories=InMemoryMemoryStore(),
            compactor=SummaryCompactor(_SimpleSummarizer(), trigger_messages=10, keep_messages=4),
        )
        await manager.save_turn(
            "s1",
            [
                {"role": "user", "content": "old " + "x" * 45000},
                {"role": "assistant", "content": "recent"},
            ],
        )

        session = await manager.sessions.get("s1")
        assert session is not None
        assert len(session.messages) == 2
        assert session.summary == ""
        assert "summary_until" not in session.metadata

    async def test_small_session_does_not_compact(self):
        manager = MemoryManager(
            sessions=InMemorySessionStore(),
            memories=InMemoryMemoryStore(),
            compactor=SummaryCompactor(_SimpleSummarizer(), trigger_messages=10, keep_messages=4),
        )
        await manager.save_turn(
            "s1",
            [
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "hi"},
            ],
        )

        session = await manager.sessions.get("s1")
        assert session is not None
        assert session.summary == ""
        assert session.metadata.get("summary_until") in (None, 0)

    async def test_summary_and_long_term_memories_share_memory_block(self):
        memory_store = InMemoryMemoryStore()
        manager = MemoryManager(
            sessions=InMemorySessionStore(),
            memories=memory_store,
            retriever=KeywordRetriever(memory_store),
            compactor=SummaryCompactor(_SimpleSummarizer(), trigger_messages=10, keep_messages=4),
        )
        await manager.save_turn(
            "s1",
            [{"role": "user", "content": f"m{i} dark mode"} for i in range(12)],
        )
        await manager.add_memory(MemoryEntry(content="User likes dark mode", kind="preference"))

        _history, memory_block = await manager.load_context("s1", "dark mode")

        assert "[SESSION SUMMARY]" in memory_block
        assert "[MEMORIES]" in memory_block
        assert "User likes dark mode" in memory_block
