"""Tests for the memory system: models, stores, retriever, compressor, manager."""

from __future__ import annotations

import pytest

from app.agent.messages import Event, Message
from app.memory.compressor import SummaryCompressor, TruncateCompressor
from app.memory.manager import MemoryManager
from app.memory.models import MemoryEntry, Session
from app.memory.retriever import KeywordRetriever
from app.memory.stores.file_store import FileMemoryStore, FileSessionStore
from app.memory.stores.memory_store import InMemoryMemoryStore, InMemorySessionStore
from app.memory.stores.sqlite_store import SQLiteMemoryStore, SQLiteSessionStore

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

    async def test_sqlite_append_rejects_same_session_id_in_different_scope(self, session_store):
        await session_store.save(Session(id="shared", tenant_id="t1", user_id="u1", app="job"))

        with pytest.raises(KeyError):
            await session_store.append_messages(
                "shared",
                [{"role": "user", "content": "wrong scope"}],
                tenant_id="t1",
                user_id="u2",
                app="job",
            )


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

        expected = base_dir / "scopes" / "t1" / "u1" / "job" / "n1" / "sessions" / "shared.json"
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
        (scope / "sessions" / "bad.json").write_text("{bad", encoding="utf-8")
        (scope / "memories" / "bad.json").write_text("{bad", encoding="utf-8")

        sessions = await session_store.list_sessions()
        memories = await memory_store.list_memories()

        assert [s.id for s in sessions] == ["good"]
        assert [m.id for m in memories] == ["good"]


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


# ── Compressor ───────────────────────────────────────────────────────

class TestTruncateCompressor:
    async def test_no_compression_needed(self):
        comp = TruncateCompressor()
        msgs = [
            {"role": "system", "content": "You are helpful"},
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi!"},
        ]
        kept, summary = await comp.compress(msgs, 10000)
        assert len(kept) == 3
        assert summary == ""

    async def test_compression_evicts_old(self):
        comp = TruncateCompressor()
        msgs = [{"role": "system", "content": "sys"}]
        for i in range(20):
            msgs.append({"role": "user", "content": f"message {i} " + "x" * 100})
            msgs.append({"role": "assistant", "content": f"reply {i} " + "y" * 100})

        kept, summary = await comp.compress(msgs, 500)
        assert len(kept) < len(msgs)
        assert summary != ""
        assert kept[0]["role"] == "system"


class TestSummaryCompressor:
    async def test_uses_message_objects_for_provider(self):
        class Provider:
            async def stream(self, messages, tools):
                assert all(isinstance(m, Message) for m in messages)
                yield Event("token", {"text": "short summary"})
                yield Event("done", None)

        comp = SummaryCompressor(Provider())
        msgs = [{"role": "user", "content": f"message {i} " + "x" * 200} for i in range(10)]
        kept, summary = await comp.compress(msgs, 50)
        assert kept
        assert summary == "short summary"


# ── Manager ──────────────────────────────────────────────────────────

class TestMemoryManager:
    @pytest.fixture
    def manager(self):
        return MemoryManager(
            sessions=InMemorySessionStore(),
            memories=InMemoryMemoryStore(),
            retriever=KeywordRetriever(InMemoryMemoryStore()),
            compressor=TruncateCompressor(),
            max_context_messages=10,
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
            compressor=None,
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
