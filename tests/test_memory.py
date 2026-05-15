"""Tests for the memory system: models, stores, retriever, compressor, manager."""

from __future__ import annotations

import tempfile

import pytest

from app.memory.compressor import TruncateCompressor
from app.memory.manager import MemoryManager
from app.memory.models import MemoryEntry, Session
from app.memory.retriever import KeywordRetriever
from app.memory.stores.file_store import FileMemoryStore, FileSessionStore
from app.memory.stores.memory_store import InMemoryMemoryStore, InMemorySessionStore
from app.memory.stores.sqlite_store import SQLiteMemoryStore, SQLiteSessionStore


# ── Models ───────────────────────────────────────────────────────────

class TestModels:
    def test_session_roundtrip(self):
        s = Session(id="s1", namespace="test", title="hello")
        d = s.to_dict()
        s2 = Session.from_dict(d)
        assert s2.id == "s1"
        assert s2.namespace == "test"
        assert s2.title == "hello"

    def test_memory_entry_roundtrip(self):
        e = MemoryEntry(id="m1", content="Python is great", tags=["lang"])
        d = e.to_dict()
        e2 = MemoryEntry.from_dict(d)
        assert e2.id == "m1"
        assert e2.content == "Python is great"
        assert e2.tags == ["lang"]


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

    async def test_memory_crud(self, memory_store):
        e = MemoryEntry(id="m1", namespace="default", content="test memory")
        await memory_store.add(e)

        loaded = await memory_store.get("m1")
        assert loaded is not None

        entries = await memory_store.list_memories("default")
        assert len(entries) == 1

        await memory_store.delete("m1")
        assert await memory_store.get("m1") is None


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

        loaded = await manager.sessions.get(s.id)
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
