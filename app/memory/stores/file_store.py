"""File-backed store with full-scope directory layout."""

from __future__ import annotations

import asyncio
import json
import os
import time
from copy import deepcopy
from pathlib import Path

from ..models import MemoryEntry, Session


class FileSessionStore:
    """Each session is a JSON file under its full memory scope."""

    def __init__(self, base_dir: str | Path) -> None:
        self._base = Path(base_dir)
        self._lock = asyncio.Lock()

    def _session_path(
        self,
        *,
        tenant_id: str,
        user_id: str,
        app: str,
        namespace: str,
        session_id: str,
    ) -> Path:
        return _scope_dir(self._base, tenant_id, user_id, app, namespace) / "sessions" / _json_name(session_id)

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
            session = _read_session(
                self._session_path(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    app=app,
                    namespace=namespace,
                    session_id=session_id,
                )
            )
            if session is not None and not _session_matches(session, tenant_id, user_id, app, namespace):
                return None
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
        session = await self.get(
            session_id,
            tenant_id=tenant_id,
            user_id=user_id,
            app=app,
            namespace=namespace,
        )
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
        session = await self.get(
            session_id,
            tenant_id=tenant_id,
            user_id=user_id,
            app=app,
            namespace=namespace,
            include_messages=False,
        )
        if session is None:
            return 0
        return session.message_count or len(session.messages)

    async def save(self, session: Session) -> None:
        async with self._lock:
            session.updated_at = time.time()
            _write_json(
                self._session_path(
                    tenant_id=session.tenant_id,
                    user_id=session.user_id,
                    app=session.app,
                    namespace=session.namespace,
                    session_id=session.id,
                ),
                session.to_dict(),
            )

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
            path = self._session_path(
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
                namespace=namespace,
                session_id=session_id,
            )
            session = _read_session(path)
            if session is not None and not _session_matches(session, tenant_id, user_id, app, namespace):
                raise KeyError(f"Session not found in requested scope: {session_id}")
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
            _write_json(path, session.to_dict())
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
            path = self._session_path(
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
                namespace=namespace,
                session_id=session_id,
            )
            session = _read_session(path)
            if session is None or not _session_matches(session, tenant_id, user_id, app, namespace):
                return None
            incoming_until = _clamp_summary_until(summary_until, len(session.messages))
            current_until = _clamp_summary_until(session.metadata.get("summary_until", 0), len(session.messages))
            if current_until >= incoming_until:
                return deepcopy(session)
            session.summary = summary
            session.metadata["summary_until"] = incoming_until
            session.updated_at = time.time()
            _write_json(path, session.to_dict())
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
        sessions_dir = _scope_dir(self._base, tenant_id, user_id, app, namespace) / "sessions"
        if not sessions_dir.is_dir():
            return []
        sessions: list[Session] = []
        async with self._lock:
            for path in sessions_dir.glob("*.json"):
                session = _read_session(path)
                if session is None:
                    continue
                if not _session_matches(session, tenant_id, user_id, app, namespace):
                    continue
                if status is not None and session.status != status:
                    continue
                sessions.append(session)
        sessions.sort(key=lambda s: s.updated_at, reverse=True)
        return sessions[:limit]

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
            path = self._session_path(
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
                namespace=namespace,
                session_id=session_id,
            )
            if not path.is_file():
                return False
            path.unlink()
            return True


class FileMemoryStore:
    """Each memory is a JSON file under its full memory scope."""

    def __init__(self, base_dir: str | Path) -> None:
        self._base = Path(base_dir)
        self._lock = asyncio.Lock()

    def _memory_path(
        self,
        *,
        tenant_id: str,
        user_id: str,
        app: str,
        namespace: str,
        memory_id: str,
    ) -> Path:
        return _scope_dir(self._base, tenant_id, user_id, app, namespace) / "memories" / _json_name(memory_id)

    async def add(self, entry: MemoryEntry) -> str:
        async with self._lock:
            entry.updated_at = time.time()
            _write_json(
                self._memory_path(
                    tenant_id=entry.tenant_id,
                    user_id=entry.user_id,
                    app=entry.app,
                    namespace=entry.namespace,
                    memory_id=entry.id,
                ),
                entry.to_dict(),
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
        async with self._lock:
            entry = _read_memory(
                self._memory_path(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    app=app,
                    namespace=namespace,
                    memory_id=memory_id,
                )
            )
            if entry is not None and not _memory_matches(entry, tenant_id, user_id, app, namespace):
                return None
            return deepcopy(entry) if entry else None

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
            path = self._memory_path(
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
                namespace=namespace,
                memory_id=memory_id,
            )
            if not path.is_file():
                return False
            path.unlink()
            return True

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
        memories_dir = _scope_dir(self._base, tenant_id, user_id, app, namespace) / "memories"
        if not memories_dir.is_dir():
            return []
        entries: list[MemoryEntry] = []
        async with self._lock:
            for path in memories_dir.glob("*.json"):
                entry = _read_memory(path)
                if entry is None:
                    continue
                if not _memory_matches(entry, tenant_id, user_id, app, namespace):
                    continue
                if kind and entry.kind != kind:
                    continue
                if tags and not set(tags).intersection(entry.tags):
                    continue
                entries.append(entry)
        entries.sort(key=lambda e: e.created_at, reverse=True)
        return entries[:limit]


def _scope_dir(base: Path, tenant_id: str, user_id: str, app: str, namespace: str) -> Path:
    return (
        base
        / "scopes"
        / _safe_segment(tenant_id)
        / _safe_segment(user_id)
        / _safe_segment(app)
        / _safe_segment(namespace)
    )


def _json_name(record_id: str) -> str:
    return f"{_safe_segment(record_id)}.json"


def _safe_segment(value: str) -> str:
    if not value or value in {".", ".."} or "/" in value or "\\" in value:
        raise ValueError(f"unsafe memory path segment: {value!r}")
    return value


def _read_session(path: Path) -> Session | None:
    data = _read_json(path)
    return Session.from_dict(data) if data is not None else None


def _read_memory(path: Path) -> MemoryEntry | None:
    data = _read_json(path)
    return MemoryEntry.from_dict(data) if data is not None else None


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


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


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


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
