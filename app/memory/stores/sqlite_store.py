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
    tenant_id TEXT NOT NULL DEFAULT 'default',
    user_id TEXT NOT NULL DEFAULT 'default',
    app TEXT NOT NULL DEFAULT 'assistant',
    namespace TEXT NOT NULL DEFAULT 'default',
    title TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    messages TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_message_at REAL NOT NULL,
    message_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_ns ON sessions(namespace, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_scope ON sessions(tenant_id, user_id, app, namespace, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    user_id TEXT NOT NULL DEFAULT 'default',
    app TEXT NOT NULL DEFAULT 'assistant',
    namespace TEXT NOT NULL DEFAULT 'default',
    kind TEXT NOT NULL DEFAULT 'fact',
    content TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    source_session_id TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS idx_memories_ns ON memories(namespace, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_scope ON memories(tenant_id, user_id, app, namespace, kind, created_at DESC);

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
    _migrate_schema(conn)
    return conn


def _migrate_schema(conn: sqlite3.Connection) -> None:
    session_cols = _table_columns(conn, "sessions")
    session_additions = {
        "tenant_id": "TEXT NOT NULL DEFAULT 'default'",
        "user_id": "TEXT NOT NULL DEFAULT 'default'",
        "app": "TEXT NOT NULL DEFAULT 'assistant'",
        "status": "TEXT NOT NULL DEFAULT 'active'",
        "last_message_at": "REAL NOT NULL DEFAULT 0",
    }
    for name, ddl in session_additions.items():
        if name not in session_cols:
            conn.execute(f"ALTER TABLE sessions ADD COLUMN {name} {ddl}")
    conn.execute(
        "UPDATE sessions SET last_message_at=updated_at WHERE last_message_at=0"
    )

    memory_cols = _table_columns(conn, "memories")
    memory_additions = {
        "tenant_id": "TEXT NOT NULL DEFAULT 'default'",
        "user_id": "TEXT NOT NULL DEFAULT 'default'",
        "app": "TEXT NOT NULL DEFAULT 'assistant'",
        "updated_at": "REAL NOT NULL DEFAULT 0",
        "confidence": "REAL NOT NULL DEFAULT 1.0",
    }
    for name, ddl in memory_additions.items():
        if name not in memory_cols:
            conn.execute(f"ALTER TABLE memories ADD COLUMN {name} {ddl}")
    conn.execute("UPDATE memories SET updated_at=created_at WHERE updated_at=0")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sessions_scope ON sessions(tenant_id, user_id, app, namespace, status, updated_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_memories_scope ON memories(tenant_id, user_id, app, namespace, kind, created_at DESC)"
    )
    conn.commit()


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {row["name"] for row in rows}


class SQLiteSessionStore:
    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = _connect(self._db_path)
        self._lock = asyncio.Lock()

    async def get(
        self,
        session_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
        include_messages: bool = True,
    ) -> Session | None:
        def _do() -> Session | None:
            row = self._conn.execute(
                """SELECT * FROM sessions
                   WHERE id=? AND tenant_id=? AND user_id=? AND app=? AND namespace=?""",
                (session_id, tenant_id, user_id, app, namespace),
            ).fetchone()
            if not row:
                return None
            session = _row_to_session(row)
            if not include_messages:
                session.messages = []
            return session
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def get_messages(
        self,
        session_id: str,
        start: int = 0,
        end: int = -1,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> list[dict]:
        def _do() -> list[dict]:
            row = self._conn.execute(
                """SELECT messages FROM sessions
                   WHERE id=? AND tenant_id=? AND user_id=? AND app=? AND namespace=?""",
                (session_id, tenant_id, user_id, app, namespace),
            ).fetchone()
            if not row:
                return []
            messages = json.loads(row["messages"])
            return _message_range(messages, start, end)
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def get_recent_messages(
        self,
        session_id: str,
        limit: int,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> list[dict]:
        if limit <= 0:
            return []
        return await self.get_messages(
            session_id,
            -limit,
            -1,
            tenant_id=tenant_id,
            user_id=user_id,
            app=app,
            namespace=namespace,
        )

    async def get_message_count(
        self,
        session_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> int:
        def _do() -> int:
            row = self._conn.execute(
                """SELECT message_count, messages FROM sessions
                   WHERE id=? AND tenant_id=? AND user_id=? AND app=? AND namespace=?""",
                (session_id, tenant_id, user_id, app, namespace),
            ).fetchone()
            if not row:
                return 0
            count = int(row["message_count"])
            if count:
                return count
            return len(json.loads(row["messages"]))
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def save(self, session: Session) -> None:
        def _do() -> None:
            _raise_on_session_scope_conflict(self._conn, session)
            session.updated_at = time.time()
            self._conn.execute(
                """INSERT OR REPLACE INTO sessions
                   (id, tenant_id, user_id, app, namespace, title, status, messages, summary,
                    metadata, created_at, updated_at, last_message_at, message_count)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session.id, session.tenant_id, session.user_id, session.app,
                    session.namespace, session.title, session.status,
                    json.dumps(session.messages, ensure_ascii=False),
                    session.summary,
                    json.dumps(session.metadata, ensure_ascii=False),
                    session.created_at, session.updated_at, session.last_message_at,
                    session.message_count,
                ),
            )
            self._conn.commit()
        async with self._lock:
            await asyncio.to_thread(_do)

    async def append_messages(
        self,
        session_id: str,
        messages: list[dict],
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
        title: str = "",
    ) -> Session:
        def _do() -> Session:
            row = self._conn.execute(
                """SELECT * FROM sessions
                   WHERE id=? AND tenant_id=? AND user_id=? AND app=? AND namespace=?""",
                (session_id, tenant_id, user_id, app, namespace),
            ).fetchone()
            if row:
                session = _row_to_session(row)
            else:
                conflict = self._conn.execute(
                    "SELECT id FROM sessions WHERE id=?",
                    (session_id,),
                ).fetchone()
                if conflict is not None:
                    raise KeyError(f"Session id already exists in a different scope: {session_id}")
                session = Session(
                    id=session_id,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    app=app,
                    namespace=namespace,
                    title=title,
                )
            _append_to_session(session, messages)
            self._save_unlocked(session)
            return session

        async with self._lock:
            return await asyncio.to_thread(_do)

    async def update_summary(
        self,
        session_id: str,
        summary: str,
        summary_until: int,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> Session | None:
        def _do() -> Session | None:
            row = self._conn.execute(
                """SELECT * FROM sessions
                   WHERE id=? AND tenant_id=? AND user_id=? AND app=? AND namespace=?""",
                (session_id, tenant_id, user_id, app, namespace),
            ).fetchone()
            if row is None:
                return None
            session = _row_to_session(row)
            incoming_until = _clamp_summary_until(summary_until, len(session.messages))
            current_until = _clamp_summary_until(session.metadata.get("summary_until", 0), len(session.messages))
            if current_until >= incoming_until:
                return session
            session.summary = summary
            session.metadata["summary_until"] = incoming_until
            session.updated_at = time.time()
            self._conn.execute(
                """UPDATE sessions
                   SET summary=?, metadata=?, updated_at=?
                   WHERE id=? AND tenant_id=? AND user_id=? AND app=? AND namespace=?""",
                (
                    session.summary,
                    json.dumps(session.metadata, ensure_ascii=False),
                    session.updated_at,
                    session.id,
                    session.tenant_id,
                    session.user_id,
                    session.app,
                    session.namespace,
                ),
            )
            self._conn.commit()
            return session

        async with self._lock:
            return await asyncio.to_thread(_do)

    def _save_unlocked(self, session: Session) -> None:
        session.updated_at = time.time()
        self._conn.execute(
            """INSERT OR REPLACE INTO sessions
               (id, tenant_id, user_id, app, namespace, title, status, messages, summary,
                metadata, created_at, updated_at, last_message_at, message_count)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                session.id, session.tenant_id, session.user_id, session.app,
                session.namespace, session.title, session.status,
                json.dumps(session.messages, ensure_ascii=False),
                session.summary,
                json.dumps(session.metadata, ensure_ascii=False),
                session.created_at, session.updated_at, session.last_message_at,
                session.message_count,
            ),
        )
        self._conn.commit()

    async def list_sessions(
        self,
        namespace: str = "default",
        limit: int = 50,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        status: str | None = "active",
    ) -> list[Session]:
        def _do() -> list[Session]:
            clauses = ["tenant_id=?", "user_id=?", "app=?", "namespace=?"]
            params: list[object] = [tenant_id, user_id, app, namespace]
            if status is not None:
                clauses.append("status=?")
                params.append(status)
            params.append(limit)
            rows = self._conn.execute(
                f"SELECT * FROM sessions WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [_row_to_session(r) for r in rows]
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def delete(
        self,
        session_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> bool:
        def _do() -> bool:
            cur = self._conn.execute(
                """DELETE FROM sessions
                   WHERE id=? AND tenant_id=? AND user_id=? AND app=? AND namespace=?""",
                (session_id, tenant_id, user_id, app, namespace),
            )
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
            _raise_on_memory_scope_conflict(self._conn, entry)
            entry.updated_at = time.time()
            self._conn.execute(
                """INSERT INTO memories
                   (id, tenant_id, user_id, app, namespace, kind, content, tags,
                    source_session_id, metadata, created_at, updated_at, confidence)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       tenant_id=excluded.tenant_id,
                       user_id=excluded.user_id,
                       app=excluded.app,
                       namespace=excluded.namespace,
                       kind=excluded.kind,
                       content=excluded.content,
                       tags=excluded.tags,
                       source_session_id=excluded.source_session_id,
                       metadata=excluded.metadata,
                       created_at=excluded.created_at,
                       updated_at=excluded.updated_at,
                       confidence=excluded.confidence""",
                (
                    entry.id, entry.tenant_id, entry.user_id, entry.app,
                    entry.namespace, entry.kind, entry.content,
                    json.dumps(entry.tags, ensure_ascii=False),
                    entry.source_session_id,
                    json.dumps(entry.metadata, ensure_ascii=False),
                    entry.created_at, entry.updated_at, entry.confidence,
                ),
            )
            self._conn.commit()
            return entry.id
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def get(
        self,
        memory_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> MemoryEntry | None:
        def _do() -> MemoryEntry | None:
            row = self._conn.execute(
                """SELECT * FROM memories
                   WHERE id=? AND tenant_id=? AND user_id=? AND app=? AND namespace=?""",
                (memory_id, tenant_id, user_id, app, namespace),
            ).fetchone()
            if not row:
                return None
            return _row_to_memory(row)
        async with self._lock:
            return await asyncio.to_thread(_do)

    async def delete(
        self,
        memory_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> bool:
        def _do() -> bool:
            cur = self._conn.execute(
                """DELETE FROM memories
                   WHERE id=? AND tenant_id=? AND user_id=? AND app=? AND namespace=?""",
                (memory_id, tenant_id, user_id, app, namespace),
            )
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
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> list[MemoryEntry]:
        def _do() -> list[MemoryEntry]:
            clauses = ["tenant_id=?", "user_id=?", "app=?", "namespace=?"]
            params: list[object] = [tenant_id, user_id, app, namespace]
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

    async def fts_search(
        self,
        query: str,
        namespace: str = "default",
        limit: int = 10,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> list[MemoryEntry]:
        """Full-text search using FTS5."""
        fts_query = _to_fts_query(query)
        if not fts_query:
            return []

        def _do() -> list[MemoryEntry]:
            rows = self._conn.execute(
                """SELECT m.* FROM memories m
                   JOIN memories_fts f ON m.id = f.id
                   WHERE memories_fts MATCH ? AND m.namespace = ?
                   AND m.tenant_id = ? AND m.user_id = ? AND m.app = ?
                   ORDER BY rank LIMIT ?""",
                (fts_query, namespace, tenant_id, user_id, app, limit),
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
        tenant_id=row["tenant_id"],
        user_id=row["user_id"],
        app=row["app"],
        namespace=row["namespace"],
        title=row["title"],
        status=row["status"],
        messages=json.loads(row["messages"]),
        summary=row["summary"],
        metadata=json.loads(row["metadata"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_message_at=row["last_message_at"],
        message_count=row["message_count"],
    )


def _row_to_memory(row: sqlite3.Row) -> MemoryEntry:
    tags_raw = row["tags"]
    tags = json.loads(tags_raw) if isinstance(tags_raw, str) else tags_raw
    return MemoryEntry(
        id=row["id"],
        tenant_id=row["tenant_id"],
        user_id=row["user_id"],
        app=row["app"],
        namespace=row["namespace"],
        kind=row["kind"],
        content=row["content"],
        tags=tags,
        source_session_id=row["source_session_id"],
        metadata=json.loads(row["metadata"]) if isinstance(row["metadata"], str) else row["metadata"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        confidence=row["confidence"],
    )


def _raise_on_session_scope_conflict(conn: sqlite3.Connection, session: Session) -> None:
    row = conn.execute("SELECT * FROM sessions WHERE id=?", (session.id,)).fetchone()
    if row is None:
        return
    existing = _row_to_session(row)
    if (
        existing.tenant_id != session.tenant_id
        or existing.user_id != session.user_id
        or existing.app != session.app
        or existing.namespace != session.namespace
    ):
        raise KeyError(f"Session id already exists in a different scope: {session.id}")


def _raise_on_memory_scope_conflict(conn: sqlite3.Connection, entry: MemoryEntry) -> None:
    row = conn.execute("SELECT * FROM memories WHERE id=?", (entry.id,)).fetchone()
    if row is None:
        return
    existing = _row_to_memory(row)
    if (
        existing.tenant_id != entry.tenant_id
        or existing.user_id != entry.user_id
        or existing.app != entry.app
        or existing.namespace != entry.namespace
    ):
        raise KeyError(f"Memory id already exists in a different scope: {entry.id}")


def _append_to_session(session: Session, messages: list[dict]) -> None:
    now = time.time()
    session.messages.extend(messages)
    session.message_count += len(messages)
    session.updated_at = now
    if messages:
        session.last_message_at = now
    if not session.title:
        for message in messages:
            if message.get("role") == "user" and message.get("content"):
                session.title = str(message["content"])[:60]
                break


def _clamp_summary_until(value: object, message_count: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = 0
    return max(0, min(parsed, message_count))


def _message_range(messages: list[dict], start: int, end: int) -> list[dict]:
    if end == -1:
        return messages[start:]
    return messages[start : end + 1]
