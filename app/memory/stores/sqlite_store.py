"""SQLite-backed store with FTS5 full-text indexing."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from pathlib import Path

from ..models import MemoryEntry, Session

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    namespace TEXT NOT NULL DEFAULT 'default',
    title TEXT NOT NULL DEFAULT '',
    messages TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    message_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_ns ON sessions(namespace, updated_at DESC);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    namespace TEXT NOT NULL DEFAULT 'default',
    kind TEXT NOT NULL DEFAULT 'fact',
    content TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    source_session_id TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_ns ON memories(namespace, created_at DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    id UNINDEXED, content, tags, content=memories, content_rowid=rowid
);

CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, id, content, tags)
    VALUES (new.rowid, new.id, new.content, new.tags);
END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, id, content, tags)
    VALUES ('delete', old.rowid, old.id, old.content, old.tags);
END;
CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, id, content, tags)
    VALUES ('delete', old.rowid, old.id, old.content, old.tags);
    INSERT INTO memories_fts(rowid, id, content, tags)
    VALUES (new.rowid, new.id, new.content, new.tags);
END;
"""


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(_SCHEMA)
    return conn


class SQLiteSessionStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = _connect(self._db_path)
        self._lock = asyncio.Lock()

    async def get(self, session_id: str) -> Session | None:
        def _do() -> Session | None:
            row = self._conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            if not row:
                return None
            return _row_to_session(row)
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def save(self, session: Session) -> None:
        def _do() -> None:
            session.updated_at = time.time()
            self._conn.execute(
                """INSERT OR REPLACE INTO sessions
                   (id, namespace, title, messages, summary, metadata, created_at, updated_at, message_count)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session.id, session.namespace, session.title,
                    json.dumps(session.messages, ensure_ascii=False),
                    session.summary,
                    json.dumps(session.metadata, ensure_ascii=False),
                    session.created_at, session.updated_at, session.message_count,
                ),
            )
            self._conn.commit()
        async with self._lock:
            await asyncio.to_thread(_do)

    async def list_sessions(self, namespace: str = "default", limit: int = 50) -> list[Session]:
        def _do() -> list[Session]:
            rows = self._conn.execute(
                "SELECT * FROM sessions WHERE namespace=? ORDER BY updated_at DESC LIMIT ?",
                (namespace, limit),
            ).fetchall()
            return [_row_to_session(r) for r in rows]
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def delete(self, session_id: str) -> bool:
        def _do() -> bool:
            cur = self._conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self._conn.commit()
            return cur.rowcount > 0
        async with self._lock:
            return await asyncio.to_thread(_do)


class SQLiteMemoryStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = _connect(self._db_path)
        self._lock = asyncio.Lock()

    async def add(self, entry: MemoryEntry) -> str:
        def _do() -> str:
            self._conn.execute(
                """INSERT INTO memories
                   (id, namespace, kind, content, tags, source_session_id, metadata, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       namespace=excluded.namespace,
                       kind=excluded.kind,
                       content=excluded.content,
                       tags=excluded.tags,
                       source_session_id=excluded.source_session_id,
                       metadata=excluded.metadata,
                       created_at=excluded.created_at""",
                (
                    entry.id, entry.namespace, entry.kind, entry.content,
                    json.dumps(entry.tags, ensure_ascii=False),
                    entry.source_session_id,
                    json.dumps(entry.metadata, ensure_ascii=False),
                    entry.created_at,
                ),
            )
            self._conn.commit()
            return entry.id
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def get(self, memory_id: str) -> MemoryEntry | None:
        def _do() -> MemoryEntry | None:
            row = self._conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
            if not row:
                return None
            return _row_to_memory(row)
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def delete(self, memory_id: str) -> bool:
        def _do() -> bool:
            cur = self._conn.execute("DELETE FROM memories WHERE id=?", (memory_id,))
            self._conn.commit()
            return cur.rowcount > 0
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def list_memories(
        self,
        namespace: str = "default",
        kind: str | None = None,
        tags: list[str] | None = None,
        limit: int = 50,
    ) -> list[MemoryEntry]:
        def _do() -> list[MemoryEntry]:
            clauses = ["namespace=?"]
            params: list[object] = [namespace]
            if kind:
                clauses.append("kind=?")
                params.append(kind)
            sql = f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?"
            params.append(limit)
            rows = self._conn.execute(sql, params).fetchall()
            results = [_row_to_memory(r) for r in rows]
            if tags:
                tag_set = set(tags)
                results = [e for e in results if tag_set.intersection(e.tags)]
            return results
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def fts_search(self, query: str, namespace: str = "default", limit: int = 10) -> list[MemoryEntry]:
        """Full-text search using FTS5."""
        fts_query = _to_fts_query(query)
        if not fts_query:
            return []

        def _do() -> list[MemoryEntry]:
            rows = self._conn.execute(
                """SELECT m.* FROM memories m
                   JOIN memories_fts f ON m.id = f.id
                   WHERE memories_fts MATCH ? AND m.namespace = ?
                   ORDER BY rank LIMIT ?""",
                (fts_query, namespace, limit),
            ).fetchall()
            return [_row_to_memory(r) for r in rows]
        async with self._lock:
            return await asyncio.to_thread(_do)


def _to_fts_query(query: str) -> str:
    terms = re.findall(r"[\w-]+", query, flags=re.UNICODE)
    quoted = []
    for term in terms:
        escaped = term.replace('"', '""')
        quoted.append(f'"{escaped}"')
    return " OR ".join(quoted)


def _row_to_session(row: sqlite3.Row) -> Session:
    return Session(
        id=row["id"],
        namespace=row["namespace"],
        title=row["title"],
        messages=json.loads(row["messages"]),
        summary=row["summary"],
        metadata=json.loads(row["metadata"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        message_count=row["message_count"],
    )


def _row_to_memory(row: sqlite3.Row) -> MemoryEntry:
    tags_raw = row["tags"]
    tags = json.loads(tags_raw) if isinstance(tags_raw, str) else tags_raw
    return MemoryEntry(
        id=row["id"],
        namespace=row["namespace"],
        kind=row["kind"],
        content=row["content"],
        tags=tags,
        source_session_id=row["source_session_id"],
        metadata=json.loads(row["metadata"]) if isinstance(row["metadata"], str) else row["metadata"],
        created_at=row["created_at"],
    )
