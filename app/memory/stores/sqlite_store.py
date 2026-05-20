"""SQLite-backed stores with normalized session messages and FTS5 memories."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from ..models import MemoryEntry, Session

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    user_id TEXT NOT NULL DEFAULT 'default',
    app TEXT NOT NULL DEFAULT 'assistant',
    namespace TEXT NOT NULL DEFAULT 'default',
    title TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    summary TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_message_at REAL NOT NULL,
    message_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant_id, user_id, app, namespace, id)
);
CREATE INDEX IF NOT EXISTS idx_sessions_scope
ON sessions(tenant_id, user_id, app, namespace, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS session_messages (
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    app TEXT NOT NULL,
    namespace TEXT NOT NULL,
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    PRIMARY KEY (tenant_id, user_id, app, namespace, session_id, seq),
    FOREIGN KEY (tenant_id, user_id, app, namespace, session_id)
        REFERENCES sessions(tenant_id, user_id, app, namespace, id)
        ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_session_messages_recent
ON session_messages(tenant_id, user_id, app, namespace, session_id, seq DESC);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT NOT NULL,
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
    confidence REAL NOT NULL DEFAULT 1.0,
    PRIMARY KEY (tenant_id, user_id, app, namespace, id)
);
CREATE INDEX IF NOT EXISTS idx_memories_scope
ON memories(tenant_id, user_id, app, namespace, kind, created_at DESC);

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
    conn.commit()
    return conn


class SQLiteSessionStore:
    """SQLite session store with metadata and messages split into tables."""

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
            row = _select_session(self._conn, session_id, tenant_id, user_id, app, namespace)
            if row is None:
                return None
            session = _row_to_session(row)
            if include_messages:
                session.messages = _select_messages(self._conn, session_id, 0, -1, tenant_id, user_id, app, namespace)
                session.message_count = len(session.messages)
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
    ) -> list[dict[str, Any]]:
        def _do() -> list[dict[str, Any]]:
            return _select_messages(self._conn, session_id, start, end, tenant_id, user_id, app, namespace)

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
    ) -> list[dict[str, Any]]:
        if limit <= 0:
            return []

        def _do() -> list[dict[str, Any]]:
            rows = self._conn.execute(
                """SELECT payload FROM session_messages
                   WHERE tenant_id=? AND user_id=? AND app=? AND namespace=? AND session_id=?
                   ORDER BY seq DESC LIMIT ?""",
                (tenant_id, user_id, app, namespace, session_id, limit),
            ).fetchall()
            return [_payload_to_message(row["payload"]) for row in reversed(rows)]

        async with self._lock:
            return await asyncio.to_thread(_do)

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
                """SELECT message_count FROM sessions
                   WHERE tenant_id=? AND user_id=? AND app=? AND namespace=? AND id=?""",
                (tenant_id, user_id, app, namespace, session_id),
            ).fetchone()
            return int(row["message_count"]) if row else 0

        async with self._lock:
            return await asyncio.to_thread(_do)

    async def save(self, session: Session) -> None:
        def _do() -> None:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if not session.messages:
                    existing = _select_session(
                        self._conn,
                        session.id,
                        session.tenant_id,
                        session.user_id,
                        session.app,
                        session.namespace,
                    )
                    if existing is not None:
                        session.message_count = existing["message_count"]
                        session.last_message_at = existing["last_message_at"]
                _upsert_session_meta(self._conn, session)
                if session.messages:
                    _replace_session_messages(self._conn, session)
                    _upsert_session_meta(self._conn, session)
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

        async with self._lock:
            await asyncio.to_thread(_do)

    async def append_messages(
        self,
        session_id: str,
        messages: list[dict[str, Any]],
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
        title: str = "",
    ) -> Session:
        def _do() -> Session:
            now = time.time()
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = _select_session(self._conn, session_id, tenant_id, user_id, app, namespace)
                if row is None:
                    session = Session(
                        id=session_id,
                        tenant_id=tenant_id,
                        user_id=user_id,
                        app=app,
                        namespace=namespace,
                        title=title,
                        created_at=now,
                        updated_at=now,
                        last_message_at=now,
                    )
                    _upsert_session_meta(self._conn, session)
                else:
                    session = _row_to_session(row)

                next_seq = session.message_count
                for offset, message in enumerate(messages):
                    _insert_message(
                        self._conn,
                        session,
                        next_seq + offset,
                        message,
                        now,
                    )
                _append_to_session_meta(session, messages, now)
                _upsert_session_meta(self._conn, session)
                self._conn.commit()
                return session
            except Exception:
                self._conn.rollback()
                raise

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
            row = _select_session(self._conn, session_id, tenant_id, user_id, app, namespace)
            if row is None:
                return None
            session = _row_to_session(row)
            incoming_until = _clamp_summary_until(summary_until, session.message_count)
            current_until = _clamp_summary_until(session.metadata.get("summary_until", 0), session.message_count)
            if current_until >= incoming_until:
                return session
            session.summary = summary
            session.metadata["summary_until"] = incoming_until
            session.updated_at = time.time()
            _upsert_session_meta(self._conn, session)
            self._conn.commit()
            return session

        async with self._lock:
            return await asyncio.to_thread(_do)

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
            return [_row_to_session(row) for row in rows]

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
                   WHERE tenant_id=? AND user_id=? AND app=? AND namespace=? AND id=?""",
                (tenant_id, user_id, app, namespace, session_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

        async with self._lock:
            return await asyncio.to_thread(_do)


class SQLiteMemoryStore:
    """SQLite long-term memory store with FTS5 search."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = _connect(self._db_path)
        self._lock = asyncio.Lock()

    async def add(self, entry: MemoryEntry) -> str:
        def _do() -> str:
            entry.updated_at = time.time()
            self._conn.execute(
                """INSERT INTO memories
                   (id, tenant_id, user_id, app, namespace, kind, content, tags,
                    source_session_id, metadata, created_at, updated_at, confidence)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(tenant_id, user_id, app, namespace, id) DO UPDATE SET
                       kind=excluded.kind,
                       content=excluded.content,
                       tags=excluded.tags,
                       source_session_id=excluded.source_session_id,
                       metadata=excluded.metadata,
                       created_at=excluded.created_at,
                       updated_at=excluded.updated_at,
                       confidence=excluded.confidence""",
                (
                    entry.id,
                    entry.tenant_id,
                    entry.user_id,
                    entry.app,
                    entry.namespace,
                    entry.kind,
                    entry.content,
                    json.dumps(entry.tags, ensure_ascii=False),
                    entry.source_session_id,
                    json.dumps(entry.metadata, ensure_ascii=False),
                    entry.created_at,
                    entry.updated_at,
                    entry.confidence,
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
            row = _select_memory(self._conn, memory_id, tenant_id, user_id, app, namespace)
            return _row_to_memory(row) if row else None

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
                   WHERE tenant_id=? AND user_id=? AND app=? AND namespace=? AND id=?""",
                (tenant_id, user_id, app, namespace, memory_id),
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
            params.append(limit)
            rows = self._conn.execute(
                f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
            results = [_row_to_memory(row) for row in rows]
            if tags:
                tag_set = set(tags)
                results = [entry for entry in results if tag_set.intersection(entry.tags)]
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
        fts_query = _to_fts_query(query)
        if not fts_query:
            return []

        def _do() -> list[MemoryEntry]:
            rows = self._conn.execute(
                """SELECT m.* FROM memories m
                   JOIN memories_fts f ON m.rowid = f.rowid
                   WHERE memories_fts MATCH ? AND m.namespace = ?
                   AND m.tenant_id = ? AND m.user_id = ? AND m.app = ?
                   ORDER BY rank LIMIT ?""",
                (fts_query, namespace, tenant_id, user_id, app, limit),
            ).fetchall()
            return [_row_to_memory(row) for row in rows]

        async with self._lock:
            return await asyncio.to_thread(_do)


def _select_session(
    conn: sqlite3.Connection,
    session_id: str,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
) -> sqlite3.Row | None:
    return conn.execute(
        """SELECT * FROM sessions
           WHERE tenant_id=? AND user_id=? AND app=? AND namespace=? AND id=?""",
        (tenant_id, user_id, app, namespace, session_id),
    ).fetchone()


def _select_messages(
    conn: sqlite3.Connection,
    session_id: str,
    start: int,
    end: int,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
) -> list[dict[str, Any]]:
    count = conn.execute(
        """SELECT message_count FROM sessions
           WHERE tenant_id=? AND user_id=? AND app=? AND namespace=? AND id=?""",
        (tenant_id, user_id, app, namespace, session_id),
    ).fetchone()
    if not count:
        return []
    first, last = _normalize_range(start, end, int(count["message_count"]))
    if first > last:
        return []
    rows = conn.execute(
        """SELECT payload FROM session_messages
           WHERE tenant_id=? AND user_id=? AND app=? AND namespace=? AND session_id=?
           AND seq BETWEEN ? AND ?
           ORDER BY seq ASC""",
        (tenant_id, user_id, app, namespace, session_id, first, last),
    ).fetchall()
    return [_payload_to_message(row["payload"]) for row in rows]


def _select_memory(
    conn: sqlite3.Connection,
    memory_id: str,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
) -> sqlite3.Row | None:
    return conn.execute(
        """SELECT * FROM memories
           WHERE tenant_id=? AND user_id=? AND app=? AND namespace=? AND id=?""",
        (tenant_id, user_id, app, namespace, memory_id),
    ).fetchone()


def _upsert_session_meta(conn: sqlite3.Connection, session: Session) -> None:
    conn.execute(
        """INSERT INTO sessions
           (id, tenant_id, user_id, app, namespace, title, status, summary,
            metadata, created_at, updated_at, last_message_at, message_count)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(tenant_id, user_id, app, namespace, id) DO UPDATE SET
               title=excluded.title,
               status=excluded.status,
               summary=excluded.summary,
               metadata=excluded.metadata,
               updated_at=excluded.updated_at,
               last_message_at=excluded.last_message_at,
               message_count=excluded.message_count""",
        (
            session.id,
            session.tenant_id,
            session.user_id,
            session.app,
            session.namespace,
            session.title,
            session.status,
            session.summary,
            json.dumps(session.metadata, ensure_ascii=False),
            session.created_at,
            session.updated_at,
            session.last_message_at,
            session.message_count,
        ),
    )


def _replace_session_messages(conn: sqlite3.Connection, session: Session) -> None:
    conn.execute(
        """DELETE FROM session_messages
           WHERE tenant_id=? AND user_id=? AND app=? AND namespace=? AND session_id=?""",
        (session.tenant_id, session.user_id, session.app, session.namespace, session.id),
    )
    now = time.time()
    for seq, message in enumerate(session.messages):
        _insert_message(conn, session, seq, message, now)
    session.message_count = len(session.messages)


def _insert_message(
    conn: sqlite3.Connection,
    session: Session,
    seq: int,
    message: dict[str, Any],
    created_at: float,
) -> None:
    conn.execute(
        """INSERT INTO session_messages
           (tenant_id, user_id, app, namespace, session_id, seq, role, content, payload, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            session.tenant_id,
            session.user_id,
            session.app,
            session.namespace,
            session.id,
            seq,
            str(message.get("role", "")),
            str(message.get("content", "")),
            json.dumps(message, ensure_ascii=False),
            created_at,
        ),
    )


def _append_to_session_meta(session: Session, messages: list[dict[str, Any]], now: float) -> None:
    session.message_count += len(messages)
    session.updated_at = now
    if messages:
        session.last_message_at = now
    if not session.title:
        for message in messages:
            if message.get("role") == "user" and message.get("content"):
                session.title = str(message["content"])[:60]
                break


def _row_to_session(row: sqlite3.Row) -> Session:
    return Session(
        id=row["id"],
        tenant_id=row["tenant_id"],
        user_id=row["user_id"],
        app=row["app"],
        namespace=row["namespace"],
        title=row["title"],
        status=row["status"],
        messages=[],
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


def _payload_to_message(payload: str) -> dict[str, Any]:
    data = json.loads(payload)
    return data if isinstance(data, dict) else {}


def _normalize_range(start: int, end: int, count: int) -> tuple[int, int]:
    if count <= 0:
        return (0, -1)
    first = count + start if start < 0 else start
    last = count + end if end < 0 else end
    first = max(0, first)
    last = min(count - 1, last)
    return first, last


def _to_fts_query(query: str) -> str:
    terms = re.findall(r"[\w-]+", query, flags=re.UNICODE)
    quoted = []
    for term in terms:
        escaped = term.replace('"', '""')
        quoted.append(f'"{escaped}"')
    return " OR ".join(quoted)


def _clamp_summary_until(value: object, message_count: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = 0
    return max(0, min(parsed, message_count))
