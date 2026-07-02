"""In-memory store implementations for development and testing."""

from __future__ import annotations

import asyncio
import time
from copy import deepcopy

from ..models import MemoryEntry, Session

ScopeKey = tuple[str, str, str, str]
RecordKey = tuple[str, str, str, str, str]


class InMemorySessionStore:
    """Dict-backed session store. Data is lost on restart."""

    def __init__(self) -> None:
        self._sessions: dict[RecordKey, Session] = {}
        self._ids_by_scope: dict[ScopeKey, set[str]] = {}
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
        async with self._lock:
            session = self._sessions.get(_record_key(tenant_id, user_id, app, namespace, session_id))
            if session is None:
                return None
            result = deepcopy(session)
            if not include_messages:
                result.messages = []
            return result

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
        async with self._lock:
            session = self._sessions.get(_record_key(tenant_id, user_id, app, namespace, session_id))
            if session is None:
                return []
            return deepcopy(_message_range(session.messages, start, end))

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
        async with self._lock:
            session = self._sessions.get(_record_key(tenant_id, user_id, app, namespace, session_id))
            if session is None:
                return 0
            return session.message_count or len(session.messages)

    async def save(self, session: Session) -> None:
        async with self._lock:
            session.updated_at = time.time()
            key = _record_key(
                session.tenant_id,
                session.user_id,
                session.app,
                session.namespace,
                session.id,
            )
            existing = self._sessions.get(key)
            if session.messages:
                session.message_count = len(session.messages)
                session.last_message_at = session.updated_at
            elif existing is not None:
                session.messages = deepcopy(existing.messages)
                session.message_count = existing.message_count
                session.last_message_at = existing.last_message_at
            self._sessions[key] = deepcopy(session)
            self._ids_by_scope.setdefault(_scope_key(session), set()).add(session.id)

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
        async with self._lock:
            key = _record_key(tenant_id, user_id, app, namespace, session_id)
            session = self._sessions.get(key)
            if session is None:
                session = Session(
                    id=session_id,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    app=app,
                    namespace=namespace,
                    title=title,
                )

            _append_to_session(session, messages)
            self._sessions[key] = deepcopy(session)
            self._ids_by_scope.setdefault((tenant_id, user_id, app, namespace), set()).add(session_id)
            return deepcopy(session)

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
        async with self._lock:
            key = _record_key(tenant_id, user_id, app, namespace, session_id)
            session = self._sessions.get(key)
            if session is None:
                return None
            incoming_until = _clamp_summary_until(summary_until, len(session.messages))
            current_until = _clamp_summary_until(session.metadata.get("summary_until", 0), len(session.messages))
            if current_until >= incoming_until:
                return deepcopy(session)
            session.summary = summary
            session.metadata["summary_until"] = incoming_until
            session.updated_at = time.time()
            self._sessions[key] = deepcopy(session)
            return deepcopy(session)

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
        async with self._lock:
            scope = (tenant_id, user_id, app, namespace)
            sessions = [
                deepcopy(self._sessions[_record_key(*scope, session_id)])
                for session_id in self._ids_by_scope.get(scope, set())
                if _record_key(*scope, session_id) in self._sessions
            ]
        results = [s for s in sessions if status is None or s.status == status]
        results.sort(key=lambda s: s.updated_at, reverse=True)
        return results[:limit]

    async def delete(
        self,
        session_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> bool:
        async with self._lock:
            scope = (tenant_id, user_id, app, namespace)
            key = _record_key(*scope, session_id)
            deleted = self._sessions.pop(key, None) is not None
            if deleted:
                ids = self._ids_by_scope.get(scope)
                if ids is not None:
                    ids.discard(session_id)
                    if not ids:
                        self._ids_by_scope.pop(scope, None)
            return deleted


class InMemoryMemoryStore:
    """Dict-backed memory store. Data is lost on restart."""

    def __init__(self) -> None:
        self._entries: dict[RecordKey, MemoryEntry] = {}
        self._ids_by_scope: dict[ScopeKey, set[str]] = {}
        self._lock = asyncio.Lock()

    async def add(self, entry: MemoryEntry) -> str:
        async with self._lock:
            entry.updated_at = time.time()
            key = _record_key(
                entry.tenant_id,
                entry.user_id,
                entry.app,
                entry.namespace,
                entry.id,
            )
            self._entries[key] = deepcopy(entry)
            self._ids_by_scope.setdefault(_scope_key(entry), set()).add(entry.id)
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
        async with self._lock:
            entry = self._entries.get(_record_key(tenant_id, user_id, app, namespace, memory_id))
            return deepcopy(entry) if entry is not None else None

    async def delete(
        self,
        memory_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> bool:
        async with self._lock:
            scope = (tenant_id, user_id, app, namespace)
            key = _record_key(*scope, memory_id)
            deleted = self._entries.pop(key, None) is not None
            if deleted:
                ids = self._ids_by_scope.get(scope)
                if ids is not None:
                    ids.discard(memory_id)
                    if not ids:
                        self._ids_by_scope.pop(scope, None)
            return deleted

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
        async with self._lock:
            scope = (tenant_id, user_id, app, namespace)
            entries = [
                deepcopy(self._entries[_record_key(*scope, memory_id)])
                for memory_id in self._ids_by_scope.get(scope, set())
                if _record_key(*scope, memory_id) in self._entries
            ]
        if kind:
            entries = [e for e in entries if e.kind == kind]
        if tags:
            tag_set = set(tags)
            entries = [e for e in entries if tag_set.intersection(e.tags)]
        entries.sort(key=lambda e: e.created_at, reverse=True)
        return entries[:limit]


def _scope_key(record: Session | MemoryEntry) -> ScopeKey:
    return (record.tenant_id, record.user_id, record.app, record.namespace)


def _record_key(
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
    record_id: str,
) -> RecordKey:
    return (tenant_id, user_id, app, namespace, record_id)


def _append_to_session(session: Session, messages: list[dict]) -> None:
    now = time.time()
    session.messages.extend(deepcopy(messages))
    session.message_count += len(messages)
    session.updated_at = now
    if messages:
        session.last_message_at = now
    if not session.title:
        for message in messages:
            if message.get("role") == "user" and message.get("content"):
                session.title = str(message["content"])[:60]
                break


def _message_range(messages: list[dict], start: int, end: int) -> list[dict]:
    if end == -1:
        return messages[start:]
    return messages[start : end + 1]


def _clamp_summary_until(value: object, message_count: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = 0
    return max(0, min(parsed, message_count))
