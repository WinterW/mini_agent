"""PostgreSQL-backed stores for service deployments."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from ..models import MemoryEntry, Session
from ..protocol import MemoryStore, SessionStore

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
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    last_message_at DOUBLE PRECISION NOT NULL,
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
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at DOUBLE PRECISION NOT NULL,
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
    tags JSONB NOT NULL DEFAULT '[]'::jsonb,
    source_session_id TEXT NOT NULL DEFAULT '',
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    PRIMARY KEY (tenant_id, user_id, app, namespace, id)
);
CREATE INDEX IF NOT EXISTS idx_memories_scope
ON memories(tenant_id, user_id, app, namespace, kind, created_at DESC);
"""


def _import_asyncpg() -> Any:
    try:
        import asyncpg
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "PostgreSQL memory backend requires the optional dependency asyncpg>=0.30. "
            "Install with `uv sync --extra postgres` or `uv run --extra postgres ...`."
        ) from exc
    return asyncpg


class _PostgresBase:
    def __init__(self, *, dsn: str, min_pool_size: int = 1, max_pool_size: int = 10) -> None:
        if not dsn:
            raise RuntimeError("PostgreSQL memory backend requires MEMORY_POSTGRES_DSN")
        self._dsn = dsn
        self._min_pool_size = min_pool_size
        self._max_pool_size = max_pool_size
        self._pool: Any | None = None
        self._pool_lock = asyncio.Lock()

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def _ensure_pool(self) -> Any:
        if self._pool is not None:
            return self._pool
        async with self._pool_lock:
            if self._pool is not None:
                return self._pool
            asyncpg = _import_asyncpg()
            self._pool = await asyncpg.create_pool(
                self._dsn,
                min_size=self._min_pool_size,
                max_size=self._max_pool_size,
            )
            async with self._pool.acquire() as conn:
                await conn.execute(_SCHEMA)
            return self._pool


class PostgresSessionStore(_PostgresBase, SessionStore):
    """PostgreSQL session store with normalized session messages."""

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
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            row = await _select_session(conn, session_id, tenant_id, user_id, app, namespace)
            if row is None:
                return None
            session = _row_to_session(row)
            if include_messages:
                session.messages = await _select_messages(
                    conn, session_id, 0, -1, tenant_id, user_id, app, namespace
                )
                session.message_count = len(session.messages)
            return session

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
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            return await _select_messages(conn, session_id, start, end, tenant_id, user_id, app, namespace)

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
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT payload FROM session_messages
                   WHERE tenant_id=$1 AND user_id=$2 AND app=$3 AND namespace=$4 AND session_id=$5
                   ORDER BY seq DESC LIMIT $6""",
                tenant_id,
                user_id,
                app,
                namespace,
                session_id,
                limit,
            )
            return [_payload_to_message(row["payload"]) for row in reversed(rows)]

    async def get_message_count(
        self,
        session_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> int:
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            value = await conn.fetchval(
                """SELECT message_count FROM sessions
                   WHERE tenant_id=$1 AND user_id=$2 AND app=$3 AND namespace=$4 AND id=$5""",
                tenant_id,
                user_id,
                app,
                namespace,
                session_id,
            )
            return int(value) if value is not None else 0

    async def save(self, session: Session) -> None:
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                session.updated_at = time.time()
                if not session.messages:
                    existing = await _select_session(
                        conn,
                        session.id,
                        session.tenant_id,
                        session.user_id,
                        session.app,
                        session.namespace,
                    )
                    if existing is not None:
                        session.message_count = existing["message_count"]
                        session.last_message_at = existing["last_message_at"]
                await _upsert_session_meta(conn, session)
                if session.messages:
                    await conn.execute(
                        """DELETE FROM session_messages
                           WHERE tenant_id=$1 AND user_id=$2 AND app=$3 AND namespace=$4 AND session_id=$5""",
                        session.tenant_id,
                        session.user_id,
                        session.app,
                        session.namespace,
                        session.id,
                    )
                    now = time.time()
                    for seq, message in enumerate(session.messages):
                        await _insert_message(conn, session, seq, message, now)
                    session.message_count = len(session.messages)
                    await _upsert_session_meta(conn, session)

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
        pool = await self._ensure_pool()
        now = time.time()
        async with pool.acquire() as conn:
            async with conn.transaction():
                row = await _select_session_for_update(conn, session_id, tenant_id, user_id, app, namespace)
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
                    await _upsert_session_meta(conn, session)
                else:
                    session = _row_to_session(row)
                next_seq = session.message_count
                for offset, message in enumerate(messages):
                    await _insert_message(conn, session, next_seq + offset, message, now)
                _append_to_session_meta(session, messages, now)
                await _upsert_session_meta(conn, session)
                return session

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
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                row = await _select_session_for_update(conn, session_id, tenant_id, user_id, app, namespace)
                if row is None:
                    return None
                session = _row_to_session(row)
                incoming_until = _clamp_summary_until(summary_until, session.message_count)
                current_until = _clamp_summary_until(
                    session.metadata.get("summary_until", 0),
                    session.message_count,
                )
                if current_until >= incoming_until:
                    return session
                session.summary = summary
                session.metadata["summary_until"] = incoming_until
                session.updated_at = time.time()
                await _upsert_session_meta(conn, session)
                return session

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
        clauses = ["tenant_id=$1", "user_id=$2", "app=$3", "namespace=$4"]
        args: list[Any] = [tenant_id, user_id, app, namespace]
        if status is not None:
            args.append(status)
            clauses.append(f"status=${len(args)}")
        args.append(limit)
        sql = f"SELECT * FROM sessions WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT ${len(args)}"
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
            return [_row_to_session(row) for row in rows]

    async def delete(
        self,
        session_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> bool:
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            result = await conn.execute(
                """DELETE FROM sessions
                   WHERE tenant_id=$1 AND user_id=$2 AND app=$3 AND namespace=$4 AND id=$5""",
                tenant_id,
                user_id,
                app,
                namespace,
                session_id,
            )
            return result.endswith(" 1")


class PostgresMemoryStore(_PostgresBase, MemoryStore):
    """PostgreSQL long-term memory store."""

    async def add(self, entry: MemoryEntry) -> str:
        pool = await self._ensure_pool()
        entry.updated_at = time.time()
        async with pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO memories
                   (id, tenant_id, user_id, app, namespace, kind, content, tags,
                    source_session_id, metadata, created_at, updated_at, confidence)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9, $10::jsonb, $11, $12, $13)
                   ON CONFLICT(tenant_id, user_id, app, namespace, id) DO UPDATE SET
                       kind=excluded.kind,
                       content=excluded.content,
                       tags=excluded.tags,
                       source_session_id=excluded.source_session_id,
                       metadata=excluded.metadata,
                       created_at=excluded.created_at,
                       updated_at=excluded.updated_at,
                       confidence=excluded.confidence""",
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
            )
        return entry.id

    async def get(
        self,
        memory_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> MemoryEntry | None:
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            row = await _select_memory(conn, memory_id, tenant_id, user_id, app, namespace)
            return _row_to_memory(row) if row else None

    async def delete(
        self,
        memory_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> bool:
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            result = await conn.execute(
                """DELETE FROM memories
                   WHERE tenant_id=$1 AND user_id=$2 AND app=$3 AND namespace=$4 AND id=$5""",
                tenant_id,
                user_id,
                app,
                namespace,
                memory_id,
            )
            return result.endswith(" 1")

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
        clauses = ["tenant_id=$1", "user_id=$2", "app=$3", "namespace=$4"]
        args: list[Any] = [tenant_id, user_id, app, namespace]
        if kind:
            args.append(kind)
            clauses.append(f"kind=${len(args)}")
        args.append(limit)
        sql = f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ${len(args)}"
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        results = [_row_to_memory(row) for row in rows]
        if tags:
            tag_set = set(tags)
            results = [entry for entry in results if tag_set.intersection(entry.tags)]
        return results


async def _select_session(
    conn: Any,
    session_id: str,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
) -> Any | None:
    return await conn.fetchrow(
        """SELECT * FROM sessions
           WHERE tenant_id=$1 AND user_id=$2 AND app=$3 AND namespace=$4 AND id=$5""",
        tenant_id,
        user_id,
        app,
        namespace,
        session_id,
    )


async def _select_session_for_update(
    conn: Any,
    session_id: str,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
) -> Any | None:
    return await conn.fetchrow(
        """SELECT * FROM sessions
           WHERE tenant_id=$1 AND user_id=$2 AND app=$3 AND namespace=$4 AND id=$5
           FOR UPDATE""",
        tenant_id,
        user_id,
        app,
        namespace,
        session_id,
    )


async def _select_messages(
    conn: Any,
    session_id: str,
    start: int,
    end: int,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
) -> list[dict[str, Any]]:
    count = await conn.fetchval(
        """SELECT message_count FROM sessions
           WHERE tenant_id=$1 AND user_id=$2 AND app=$3 AND namespace=$4 AND id=$5""",
        tenant_id,
        user_id,
        app,
        namespace,
        session_id,
    )
    if count is None:
        return []
    first, last = _normalize_range(start, end, int(count))
    if first > last:
        return []
    rows = await conn.fetch(
        """SELECT payload FROM session_messages
           WHERE tenant_id=$1 AND user_id=$2 AND app=$3 AND namespace=$4 AND session_id=$5
           AND seq BETWEEN $6 AND $7
           ORDER BY seq ASC""",
        tenant_id,
        user_id,
        app,
        namespace,
        session_id,
        first,
        last,
    )
    return [_payload_to_message(row["payload"]) for row in rows]


async def _select_memory(
    conn: Any,
    memory_id: str,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
) -> Any | None:
    return await conn.fetchrow(
        """SELECT * FROM memories
           WHERE tenant_id=$1 AND user_id=$2 AND app=$3 AND namespace=$4 AND id=$5""",
        tenant_id,
        user_id,
        app,
        namespace,
        memory_id,
    )


async def _upsert_session_meta(conn: Any, session: Session) -> None:
    await conn.execute(
        """INSERT INTO sessions
           (id, tenant_id, user_id, app, namespace, title, status, summary,
            metadata, created_at, updated_at, last_message_at, message_count)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10, $11, $12, $13)
           ON CONFLICT(tenant_id, user_id, app, namespace, id) DO UPDATE SET
               title=excluded.title,
               status=excluded.status,
               summary=excluded.summary,
               metadata=excluded.metadata,
               updated_at=excluded.updated_at,
               last_message_at=excluded.last_message_at,
               message_count=excluded.message_count""",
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
    )


async def _insert_message(
    conn: Any,
    session: Session,
    seq: int,
    message: dict[str, Any],
    created_at: float,
) -> None:
    await conn.execute(
        """INSERT INTO session_messages
           (tenant_id, user_id, app, namespace, session_id, seq, role, content, payload, created_at)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10)""",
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


def _row_to_session(row: Any) -> Session:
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
        metadata=_json_value(row["metadata"], {}),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_message_at=row["last_message_at"],
        message_count=row["message_count"],
    )


def _row_to_memory(row: Any) -> MemoryEntry:
    return MemoryEntry(
        id=row["id"],
        tenant_id=row["tenant_id"],
        user_id=row["user_id"],
        app=row["app"],
        namespace=row["namespace"],
        kind=row["kind"],
        content=row["content"],
        tags=_json_value(row["tags"], []),
        source_session_id=row["source_session_id"],
        metadata=_json_value(row["metadata"], {}),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        confidence=row["confidence"],
    )


def _payload_to_message(payload: object) -> dict[str, Any]:
    data = _json_value(payload, {})
    return data if isinstance(data, dict) else {}


def _json_value(value: object, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        return json.loads(value)
    return value


def _normalize_range(start: int, end: int, count: int) -> tuple[int, int]:
    if count <= 0:
        return (0, -1)
    first = count + start if start < 0 else start
    last = count + end if end < 0 else end
    first = max(0, first)
    last = min(count - 1, last)
    return first, last


def _clamp_summary_until(value: object, message_count: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = 0
    return max(0, min(parsed, message_count))
