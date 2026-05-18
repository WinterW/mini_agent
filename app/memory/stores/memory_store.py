"""In-memory store implementations for development and testing."""

from __future__ import annotations

import asyncio
import time
from copy import deepcopy

from ..models import MemoryEntry, Session


class InMemorySessionStore:
    """Dict-backed session store. Data is lost on restart."""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = asyncio.Lock()

    async def get(
        self,
        session_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> Session | None:
        async with self._lock:
            s = self._sessions.get(session_id)
            if not s or not _session_matches(s, tenant_id, user_id, app, namespace):
                return None
            return deepcopy(s)

    async def save(self, session: Session) -> None:
        async with self._lock:
            existing = self._sessions.get(session.id)
            if existing and not _session_matches(
                existing,
                session.tenant_id,
                session.user_id,
                session.app,
                session.namespace,
            ):
                raise KeyError(f"Session id already exists in a different scope: {session.id}")
            session.updated_at = time.time()
            self._sessions[session.id] = deepcopy(session)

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
            session = self._sessions.get(session_id)
            if session is None:
                session = Session(
                    id=session_id,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    app=app,
                    namespace=namespace,
                    title=title,
                )
            elif not _session_matches(session, tenant_id, user_id, app, namespace):
                raise KeyError(f"Session not found in requested scope: {session_id}")

            _append_to_session(session, messages)
            self._sessions[session.id] = deepcopy(session)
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
            results = [
                deepcopy(s)
                for s in self._sessions.values()
                if _session_matches(s, tenant_id, user_id, app, namespace)
                and (status is None or s.status == status)
            ]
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
            s = self._sessions.get(session_id)
            if not s or not _session_matches(s, tenant_id, user_id, app, namespace):
                return False
            return self._sessions.pop(session_id, None) is not None


class InMemoryMemoryStore:
    """Dict-backed memory store. Data is lost on restart."""

    def __init__(self) -> None:
        self._entries: dict[str, MemoryEntry] = {}
        self._lock = asyncio.Lock()

    async def add(self, entry: MemoryEntry) -> str:
        async with self._lock:
            existing = self._entries.get(entry.id)
            if existing and not _memory_matches(
                existing,
                entry.tenant_id,
                entry.user_id,
                entry.app,
                entry.namespace,
            ):
                raise KeyError(f"Memory id already exists in a different scope: {entry.id}")
            entry.updated_at = time.time()
            self._entries[entry.id] = deepcopy(entry)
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
            e = self._entries.get(memory_id)
            if not e or not _memory_matches(e, tenant_id, user_id, app, namespace):
                return None
            return deepcopy(e)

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
            e = self._entries.get(memory_id)
            if not e or not _memory_matches(e, tenant_id, user_id, app, namespace):
                return False
            return self._entries.pop(memory_id, None) is not None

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
        results: list[MemoryEntry] = []
        async with self._lock:
            for e in self._entries.values():
                if not _memory_matches(e, tenant_id, user_id, app, namespace):
                    continue
                if kind and e.kind != kind:
                    continue
                if tags and not set(tags).intersection(e.tags):
                    continue
                results.append(deepcopy(e))
        results.sort(key=lambda e: e.created_at, reverse=True)
        return results[:limit]


def _session_matches(
    session: Session,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
) -> bool:
    return (
        session.tenant_id == tenant_id
        and session.user_id == user_id
        and session.app == app
        and session.namespace == namespace
    )


def _memory_matches(
    entry: MemoryEntry,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
) -> bool:
    return (
        entry.tenant_id == tenant_id
        and entry.user_id == user_id
        and entry.app == app
        and entry.namespace == namespace
    )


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
