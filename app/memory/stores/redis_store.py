"""Redis-backed memory stores optimized for service deployments.

Redis v2 layout separates session metadata from message lists, keeps all keys
for a scope in the same Redis Cluster hash slot, and uses bounded ZSET paging
for list operations.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any
from urllib.parse import quote

from ..models import MemoryEntry, Session
from ..protocol import MemoryStore, SessionStore

_VERSION = "ma:v2"
_PAGE_SIZE = 100


def _new_redis_client(url: str, *, cluster: bool = False) -> Any:
    try:
        import redis.asyncio as redis
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "Redis memory backend requires the optional dependency redis>=5.0. "
            "Install with `uv sync --extra redis` or `uv run --extra redis ...`."
        ) from exc

    if url.startswith("redis+cluster://"):
        cluster = True
        url = "redis://" + url.removeprefix("redis+cluster://")
    if cluster:
        return redis.RedisCluster.from_url(url, decode_responses=True)
    return redis.from_url(url, decode_responses=True, health_check_interval=30)


def _segment(value: str) -> str:
    raw = str(value)
    if raw == "":
        raise ValueError("redis key segment cannot be empty")
    return quote(raw, safe="")


def _scope_tag(tenant_id: str, user_id: str, app: str, namespace: str) -> str:
    scope = "|".join(_segment(part) for part in (tenant_id, user_id, app, namespace))
    return f"{{ma:{scope}}}"


def _session_meta_key(tenant_id: str, user_id: str, app: str, namespace: str, session_id: str) -> str:
    return f"{_VERSION}:session:meta:{_scope_tag(tenant_id, user_id, app, namespace)}:{_segment(session_id)}"


def _session_messages_key(tenant_id: str, user_id: str, app: str, namespace: str, session_id: str) -> str:
    return f"{_VERSION}:session:messages:{_scope_tag(tenant_id, user_id, app, namespace)}:{_segment(session_id)}"


def _session_index_key(
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
    status: str | None = None,
) -> str:
    base = f"{_VERSION}:session:index:{_scope_tag(tenant_id, user_id, app, namespace)}"
    if status is None:
        return f"{base}:all"
    return f"{base}:status:{_segment(status)}"


def _memory_key(tenant_id: str, user_id: str, app: str, namespace: str, memory_id: str) -> str:
    return f"{_VERSION}:memory:record:{_scope_tag(tenant_id, user_id, app, namespace)}:{_segment(memory_id)}"


def _memory_index_key(
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
    *,
    kind: str | None = None,
    tag: str | None = None,
    temp: str | None = None,
) -> str:
    base = f"{_VERSION}:memory:index:{_scope_tag(tenant_id, user_id, app, namespace)}"
    if temp is not None:
        return f"{base}:tmp:{_segment(temp)}"
    if kind is not None:
        return f"{base}:kind:{_segment(kind)}"
    if tag is not None:
        return f"{base}:tag:{_segment(tag)}"
    return f"{base}:all"


def _session_to_meta_hash(session: Session) -> dict[str, str]:
    return {
        "id": session.id,
        "tenant_id": session.tenant_id,
        "user_id": session.user_id,
        "app": session.app,
        "namespace": session.namespace,
        "title": session.title,
        "status": session.status,
        "summary": session.summary,
        "metadata": json.dumps(session.metadata, ensure_ascii=False),
        "created_at": str(session.created_at),
        "updated_at": str(session.updated_at),
        "last_message_at": str(session.last_message_at),
        "message_count": str(session.message_count),
    }


def _hash_to_session_meta(data: dict[str, str] | None) -> Session | None:
    if not data:
        return None
    return Session.from_dict(
        {
            "id": data["id"],
            "tenant_id": data["tenant_id"],
            "user_id": data["user_id"],
            "app": data["app"],
            "namespace": data["namespace"],
            "title": data.get("title", ""),
            "status": data.get("status", "active"),
            "messages": [],
            "summary": data.get("summary", ""),
            "metadata": json.loads(data.get("metadata", "{}")),
            "created_at": float(data.get("created_at", "0")),
            "updated_at": float(data.get("updated_at", "0")),
            "last_message_at": float(data.get("last_message_at", "0")),
            "message_count": int(data.get("message_count", "0")),
        }
    )


def _memory_to_hash(entry: MemoryEntry) -> dict[str, str]:
    return {
        "id": entry.id,
        "tenant_id": entry.tenant_id,
        "user_id": entry.user_id,
        "app": entry.app,
        "namespace": entry.namespace,
        "kind": entry.kind,
        "content": entry.content,
        "tags": json.dumps(entry.tags, ensure_ascii=False),
        "source_session_id": entry.source_session_id,
        "metadata": json.dumps(entry.metadata, ensure_ascii=False),
        "created_at": str(entry.created_at),
        "updated_at": str(entry.updated_at),
        "confidence": str(entry.confidence),
    }


def _hash_to_memory(data: dict[str, str] | None) -> MemoryEntry | None:
    if not data:
        return None
    tags_raw = data.get("tags", "[]")
    tags = json.loads(tags_raw) if isinstance(tags_raw, str) else tags_raw
    return MemoryEntry.from_dict(
        {
            "id": data["id"],
            "tenant_id": data["tenant_id"],
            "user_id": data["user_id"],
            "app": data["app"],
            "namespace": data["namespace"],
            "kind": data.get("kind", "fact"),
            "content": data.get("content", ""),
            "tags": tags,
            "source_session_id": data.get("source_session_id", ""),
            "metadata": json.loads(data.get("metadata", "{}")),
            "created_at": float(data.get("created_at", "0")),
            "updated_at": float(data.get("updated_at", "0")),
            "confidence": float(data.get("confidence", "1.0")),
        }
    )


class RedisSessionStore(SessionStore):
    """Redis session store using meta hashes and append-only message lists."""

    def __init__(
        self,
        *,
        url: str = "redis://localhost:6379/0",
        cluster: bool = False,
        session_ttl_seconds: int = 30 * 24 * 60 * 60,
        refresh_ttl_on_read: bool = True,
        client: Any | None = None,
    ) -> None:
        self._redis = client if client is not None else _new_redis_client(url, cluster=cluster)
        self._session_ttl_seconds = session_ttl_seconds
        self._refresh_ttl_on_read = refresh_ttl_on_read

    async def close(self) -> None:
        close = getattr(self._redis, "aclose", None)
        if close is not None:
            await close()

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
        meta = await self._get_meta(session_id, tenant_id, user_id, app, namespace)
        if meta is None:
            return None
        if include_messages:
            meta.messages = await self.get_messages(
                session_id,
                0,
                -1,
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
                namespace=namespace,
            )
        if self._refresh_ttl_on_read:
            await self._refresh_session_ttl(session_id, tenant_id, user_id, app, namespace)
        return meta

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
        key = _session_messages_key(tenant_id, user_id, app, namespace, session_id)
        raw_messages = await self._redis.lrange(key, start, end)
        if self._refresh_ttl_on_read:
            await self._refresh_session_ttl(session_id, tenant_id, user_id, app, namespace)
        return [json.loads(raw) for raw in raw_messages]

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
        meta_key = _session_meta_key(tenant_id, user_id, app, namespace, session_id)
        value = await self._redis.hget(meta_key, "message_count")
        if value is not None and self._refresh_ttl_on_read:
            await self._refresh_session_ttl(session_id, tenant_id, user_id, app, namespace)
        return int(value) if value is not None else 0

    async def save(self, session: Session) -> None:
        now = time.time()
        session.updated_at = now
        session.message_count = len(session.messages) if session.messages else session.message_count
        meta_key = _session_meta_key(
            session.tenant_id,
            session.user_id,
            session.app,
            session.namespace,
            session.id,
        )
        messages_key = _session_messages_key(
            session.tenant_id,
            session.user_id,
            session.app,
            session.namespace,
            session.id,
        )
        old_status = await self._redis.hget(meta_key, "status")
        if not session.messages:
            existing = await self._redis.hmget(meta_key, "message_count", "last_message_at")
            if existing and existing[0] is not None:
                session.message_count = int(existing[0])
                session.last_message_at = float(existing[1] or 0)
        pipe = self._redis.pipeline()
        pipe.hset(meta_key, mapping=_session_to_meta_hash(session))
        if session.messages:
            pipe.delete(messages_key)
            pipe.rpush(messages_key, *[_dump_message(m) for m in session.messages])
        self._expire_session_keys(pipe, meta_key, messages_key)
        pipe.zadd(
            _session_index_key(session.tenant_id, session.user_id, session.app, session.namespace),
            {session.id: session.updated_at},
        )
        if old_status and old_status != session.status:
            pipe.zrem(
                _session_index_key(
                    session.tenant_id,
                    session.user_id,
                    session.app,
                    session.namespace,
                    old_status,
                ),
                session.id,
            )
        pipe.zadd(
            _session_index_key(
                session.tenant_id,
                session.user_id,
                session.app,
                session.namespace,
                session.status,
            ),
            {session.id: session.updated_at},
        )
        await pipe.execute()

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
        now = time.time()
        meta_key = _session_meta_key(tenant_id, user_id, app, namespace, session_id)
        messages_key = _session_messages_key(tenant_id, user_id, app, namespace, session_id)
        existing_status = await self._redis.hget(meta_key, "status")
        existing_title = await self._redis.hget(meta_key, "title")
        status = str(existing_status or "active")
        first_user_title = title or _first_user_title(messages)

        pipe = self._redis.pipeline()
        meta_updates = {
            "id": session_id,
            "tenant_id": tenant_id,
            "user_id": user_id,
            "app": app,
            "namespace": namespace,
            "status": status,
            "updated_at": str(now),
        }
        if messages:
            meta_updates["last_message_at"] = str(now)
        pipe.hset(meta_key, mapping=meta_updates)
        pipe.hsetnx(meta_key, "created_at", str(now))
        if not existing_title and first_user_title:
            pipe.hset(meta_key, "title", first_user_title)
        else:
            pipe.hsetnx(meta_key, "title", "")
        pipe.hsetnx(meta_key, "summary", "")
        pipe.hsetnx(meta_key, "metadata", "{}")
        pipe.hincrby(meta_key, "message_count", len(messages))
        if messages:
            pipe.rpush(messages_key, *[_dump_message(message) for message in messages])
        self._expire_session_keys(pipe, meta_key, messages_key)
        pipe.zadd(_session_index_key(tenant_id, user_id, app, namespace), {session_id: now})
        pipe.zadd(_session_index_key(tenant_id, user_id, app, namespace, status), {session_id: now})
        await pipe.execute()

        session = await self.get(
            session_id,
            tenant_id=tenant_id,
            user_id=user_id,
            app=app,
            namespace=namespace,
            include_messages=False,
        )
        if session is None:
            raise KeyError(f"Session not found after append: {session_id}")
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
        meta_key = _session_meta_key(tenant_id, user_id, app, namespace, session_id)
        session = _hash_to_session_meta(await self._redis.hgetall(meta_key))
        if session is None:
            return None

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
        pipe = self._redis.pipeline()
        pipe.hset(
            meta_key,
            mapping={
                "summary": session.summary,
                "metadata": json.dumps(session.metadata, ensure_ascii=False),
                "updated_at": str(session.updated_at),
            },
        )
        self._expire_session_keys(
            pipe,
            meta_key,
            _session_messages_key(tenant_id, user_id, app, namespace, session_id),
        )
        pipe.zadd(_session_index_key(tenant_id, user_id, app, namespace), {session_id: session.updated_at})
        pipe.zadd(
            _session_index_key(tenant_id, user_id, app, namespace, session.status),
            {session_id: session.updated_at},
        )
        await pipe.execute()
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
        if limit <= 0:
            return []
        index_key = _session_index_key(tenant_id, user_id, app, namespace, status)
        sessions: list[Session] = []
        stale_ids: list[str] = []
        start = 0
        batch = max(limit * 2, _PAGE_SIZE)

        while len(sessions) < limit:
            session_ids = await self._redis.zrevrange(index_key, start, start + batch - 1)
            if not session_ids:
                break
            pipe = self._redis.pipeline()
            for session_id in session_ids:
                pipe.hgetall(_session_meta_key(tenant_id, user_id, app, namespace, session_id))
            rows = await pipe.execute()
            for session_id, row in zip(session_ids, rows, strict=True):
                session = _hash_to_session_meta(row)
                if session is None:
                    stale_ids.append(session_id)
                    continue
                if status is not None and session.status != status:
                    continue
                sessions.append(session)
                if len(sessions) >= limit:
                    break
            start += batch

        if stale_ids:
            await self._redis.zrem(index_key, *stale_ids)
        return sessions

    async def delete(
        self,
        session_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> bool:
        meta_key = _session_meta_key(tenant_id, user_id, app, namespace, session_id)
        messages_key = _session_messages_key(tenant_id, user_id, app, namespace, session_id)
        status = await self._redis.hget(meta_key, "status")
        pipe = self._redis.pipeline()
        pipe.delete(meta_key)
        pipe.delete(messages_key)
        pipe.zrem(_session_index_key(tenant_id, user_id, app, namespace), session_id)
        if status:
            pipe.zrem(_session_index_key(tenant_id, user_id, app, namespace, status), session_id)
        deleted, *_ = await pipe.execute()
        return bool(deleted)

    async def _get_meta(
        self,
        session_id: str,
        tenant_id: str,
        user_id: str,
        app: str,
        namespace: str,
    ) -> Session | None:
        return _hash_to_session_meta(
            await self._redis.hgetall(_session_meta_key(tenant_id, user_id, app, namespace, session_id))
        )

    def _expire_session_keys(self, pipe: Any, meta_key: str, messages_key: str) -> None:
        if self._session_ttl_seconds <= 0:
            return
        pipe.expire(meta_key, self._session_ttl_seconds)
        pipe.expire(messages_key, self._session_ttl_seconds)

    async def _refresh_session_ttl(
        self,
        session_id: str,
        tenant_id: str,
        user_id: str,
        app: str,
        namespace: str,
    ) -> None:
        if self._session_ttl_seconds <= 0:
            return
        pipe = self._redis.pipeline()
        self._expire_session_keys(
            pipe,
            _session_meta_key(tenant_id, user_id, app, namespace, session_id),
            _session_messages_key(tenant_id, user_id, app, namespace, session_id),
        )
        await pipe.execute()


class RedisMemoryStore(MemoryStore):
    """Redis memory store with bounded ZSET index reads."""

    def __init__(
        self,
        *,
        url: str = "redis://localhost:6379/0",
        cluster: bool = False,
        memory_ttl_seconds: int = 0,
        client: Any | None = None,
    ) -> None:
        self._redis = client if client is not None else _new_redis_client(url, cluster=cluster)
        self._memory_ttl_seconds = memory_ttl_seconds

    async def close(self) -> None:
        close = getattr(self._redis, "aclose", None)
        if close is not None:
            await close()

    async def add(self, entry: MemoryEntry) -> str:
        existing = await self.get(
            entry.id,
            tenant_id=entry.tenant_id,
            user_id=entry.user_id,
            app=entry.app,
            namespace=entry.namespace,
        )
        entry.updated_at = time.time()
        key = _memory_key(entry.tenant_id, entry.user_id, entry.app, entry.namespace, entry.id)
        pipe = self._redis.pipeline()
        if existing is not None:
            _remove_memory_indexes(pipe, existing)
        pipe.hset(key, mapping=_memory_to_hash(entry))
        if self._memory_ttl_seconds > 0:
            pipe.expire(key, self._memory_ttl_seconds)
        _add_memory_indexes(pipe, entry)
        await pipe.execute()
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
        return _hash_to_memory(
            await self._redis.hgetall(_memory_key(tenant_id, user_id, app, namespace, memory_id))
        )

    async def delete(
        self,
        memory_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> bool:
        entry = await self.get(
            memory_id,
            tenant_id=tenant_id,
            user_id=user_id,
            app=app,
            namespace=namespace,
        )
        if entry is None:
            return False
        pipe = self._redis.pipeline()
        pipe.delete(_memory_key(tenant_id, user_id, app, namespace, memory_id))
        _remove_memory_indexes(pipe, entry)
        deleted, *_ = await pipe.execute()
        return bool(deleted)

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
        if limit <= 0:
            return []
        if tags and not kind:
            return await self._list_memories_by_tag_union(namespace, tags, limit, tenant_id, user_id, app)

        source_key = _memory_index_key(tenant_id, user_id, app, namespace, kind=kind)
        return await self._list_memories_from_index(
            source_key,
            namespace,
            limit,
            tenant_id,
            user_id,
            app,
            tags=tags,
        )

    async def _list_memories_by_tag_union(
        self,
        namespace: str,
        tags: list[str],
        limit: int,
        tenant_id: str,
        user_id: str,
        app: str,
    ) -> list[MemoryEntry]:
        temp_key = _memory_index_key(
            tenant_id,
            user_id,
            app,
            namespace,
            temp=f"tag-union-{uuid.uuid4().hex}",
        )
        tag_keys = [_memory_index_key(tenant_id, user_id, app, namespace, tag=tag) for tag in tags]
        await self._redis.zunionstore(temp_key, tag_keys, aggregate="MAX")
        await self._redis.expire(temp_key, 30)
        try:
            return await self._list_memories_from_index(
                temp_key,
                namespace,
                limit,
                tenant_id,
                user_id,
                app,
            )
        finally:
            await self._redis.delete(temp_key)

    async def _list_memories_from_index(
        self,
        index_key: str,
        namespace: str,
        limit: int,
        tenant_id: str,
        user_id: str,
        app: str,
        *,
        tags: list[str] | None = None,
    ) -> list[MemoryEntry]:
        entries: list[MemoryEntry] = []
        stale_ids: list[str] = []
        start = 0
        batch = max(limit * 2, _PAGE_SIZE)

        while len(entries) < limit:
            memory_ids = await self._redis.zrevrange(index_key, start, start + batch - 1)
            if not memory_ids:
                break
            if tags:
                memory_ids = await self._filter_ids_by_any_tag(
                    memory_ids,
                    namespace,
                    tenant_id,
                    user_id,
                    app,
                    tags,
                )
                if not memory_ids:
                    start += batch
                    continue
            fetched = await self._fetch_memories(memory_ids, tenant_id, user_id, app, namespace)
            for memory_id, entry in zip(memory_ids, fetched, strict=True):
                if entry is None:
                    stale_ids.append(memory_id)
                    continue
                entries.append(entry)
                if len(entries) >= limit:
                    break
            start += batch

        if stale_ids:
            await self._redis.zrem(index_key, *stale_ids)
        return entries

    async def _filter_ids_by_any_tag(
        self,
        memory_ids: list[str],
        namespace: str,
        tenant_id: str,
        user_id: str,
        app: str,
        tags: list[str],
    ) -> list[str]:
        pipe = self._redis.pipeline()
        for memory_id in memory_ids:
            for tag in tags:
                pipe.zscore(_memory_index_key(tenant_id, user_id, app, namespace, tag=tag), memory_id)
        scores = await pipe.execute()
        filtered: list[str] = []
        i = 0
        for memory_id in memory_ids:
            tag_scores = scores[i : i + len(tags)]
            i += len(tags)
            if any(score is not None for score in tag_scores):
                filtered.append(memory_id)
        return filtered

    async def _fetch_memories(
        self,
        memory_ids: list[str],
        tenant_id: str,
        user_id: str,
        app: str,
        namespace: str,
    ) -> list[MemoryEntry | None]:
        pipe = self._redis.pipeline()
        for memory_id in memory_ids:
            pipe.hgetall(_memory_key(tenant_id, user_id, app, namespace, memory_id))
        rows = await pipe.execute()
        return [_hash_to_memory(row) for row in rows]


def _dump_message(message: dict[str, Any]) -> str:
    return json.dumps(message, ensure_ascii=False)


def _first_user_title(messages: list[dict[str, Any]]) -> str:
    for message in messages:
        if message.get("role") == "user" and message.get("content"):
            return str(message["content"])[:60]
    return ""


def _add_memory_indexes(pipe: Any, entry: MemoryEntry) -> None:
    score = entry.created_at
    pipe.zadd(
        _memory_index_key(entry.tenant_id, entry.user_id, entry.app, entry.namespace),
        {entry.id: score},
    )
    pipe.zadd(
        _memory_index_key(entry.tenant_id, entry.user_id, entry.app, entry.namespace, kind=entry.kind),
        {entry.id: score},
    )
    for tag in entry.tags:
        pipe.zadd(
            _memory_index_key(entry.tenant_id, entry.user_id, entry.app, entry.namespace, tag=tag),
            {entry.id: score},
        )


def _remove_memory_indexes(pipe: Any, entry: MemoryEntry) -> None:
    pipe.zrem(
        _memory_index_key(entry.tenant_id, entry.user_id, entry.app, entry.namespace),
        entry.id,
    )
    pipe.zrem(
        _memory_index_key(entry.tenant_id, entry.user_id, entry.app, entry.namespace, kind=entry.kind),
        entry.id,
    )
    for tag in entry.tags:
        pipe.zrem(
            _memory_index_key(entry.tenant_id, entry.user_id, entry.app, entry.namespace, tag=tag),
            entry.id,
        )


def _clamp_summary_until(value: object, message_count: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = 0
    return max(0, min(parsed, message_count))
