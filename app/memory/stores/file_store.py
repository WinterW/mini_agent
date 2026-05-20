"""File-backed stores with append-only session message files."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

from ..models import MemoryEntry, Session

logger = logging.getLogger(__name__)


class FileSessionStore:
    """Session metadata in JSON, messages in append-only JSONL."""

    def __init__(self, base_dir: str | Path) -> None:
        self._base = Path(base_dir)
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
            session = _read_session_meta(
                _session_meta_path(self._base, tenant_id, user_id, app, namespace, session_id)
            )
            if session is None or not _session_matches(session, tenant_id, user_id, app, namespace):
                return None
            if include_messages:
                session.messages = _read_messages(
                    _session_messages_path(self._base, tenant_id, user_id, app, namespace, session_id)
                )
                session.message_count = len(session.messages)
            return deepcopy(session)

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
        async with self._lock:
            meta = _read_session_meta(
                _session_meta_path(self._base, tenant_id, user_id, app, namespace, session_id)
            )
            if meta is None or not _session_matches(meta, tenant_id, user_id, app, namespace):
                return []
            messages = _read_messages(
                _session_messages_path(self._base, tenant_id, user_id, app, namespace, session_id)
            )
            return deepcopy(_message_range(messages, start, end))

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
        async with self._lock:
            session = _read_session_meta(
                _session_meta_path(self._base, tenant_id, user_id, app, namespace, session_id)
            )
            if session is None or not _session_matches(session, tenant_id, user_id, app, namespace):
                return 0
            return session.message_count

    async def save(self, session: Session) -> None:
        async with self._lock:
            session.updated_at = time.time()
            if session.messages:
                _write_messages(
                    _session_messages_path(
                        self._base,
                        session.tenant_id,
                        session.user_id,
                        session.app,
                        session.namespace,
                        session.id,
                    ),
                    session.messages,
                )
                session.message_count = len(session.messages)
                session.last_message_at = session.updated_at
            else:
                existing = _read_session_meta(
                    _session_meta_path(
                        self._base,
                        session.tenant_id,
                        session.user_id,
                        session.app,
                        session.namespace,
                        session.id,
                    )
                )
                if existing is not None and _session_matches(
                    existing,
                    session.tenant_id,
                    session.user_id,
                    session.app,
                    session.namespace,
                ):
                    session.message_count = existing.message_count
                    session.last_message_at = existing.last_message_at
            _write_session_meta(
                _session_meta_path(
                    self._base,
                    session.tenant_id,
                    session.user_id,
                    session.app,
                    session.namespace,
                    session.id,
                ),
                session,
            )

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
        async with self._lock:
            meta_path = _session_meta_path(self._base, tenant_id, user_id, app, namespace, session_id)
            session = _read_session_meta(meta_path)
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

            _append_to_session_meta(session, messages)
            _append_messages_file(
                _session_messages_path(self._base, tenant_id, user_id, app, namespace, session_id),
                messages,
            )
            _write_session_meta(meta_path, session)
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
            meta_path = _session_meta_path(self._base, tenant_id, user_id, app, namespace, session_id)
            session = _read_session_meta(meta_path)
            if session is None or not _session_matches(session, tenant_id, user_id, app, namespace):
                return None
            incoming_until = _clamp_summary_until(summary_until, session.message_count)
            current_until = _clamp_summary_until(session.metadata.get("summary_until", 0), session.message_count)
            if current_until >= incoming_until:
                return deepcopy(session)
            session.summary = summary
            session.metadata["summary_until"] = incoming_until
            session.updated_at = time.time()
            _write_session_meta(meta_path, session)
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
            for meta_path in sessions_dir.glob("*/meta.json"):
                session = _read_session_meta(meta_path)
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
            session_dir = _session_dir(self._base, tenant_id, user_id, app, namespace, session_id)
            if not session_dir.is_dir():
                return False
            shutil.rmtree(session_dir)
            return True


class FileMemoryStore:
    """Each memory is a JSON file under its full memory scope."""

    def __init__(self, base_dir: str | Path) -> None:
        self._base = Path(base_dir)
        self._lock = asyncio.Lock()

    async def add(self, entry: MemoryEntry) -> str:
        async with self._lock:
            entry.updated_at = time.time()
            _write_json(
                _memory_path(
                    self._base,
                    entry.tenant_id,
                    entry.user_id,
                    entry.app,
                    entry.namespace,
                    entry.id,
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
            entry = _read_memory(_memory_path(self._base, tenant_id, user_id, app, namespace, memory_id))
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
            path = _memory_path(self._base, tenant_id, user_id, app, namespace, memory_id)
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


def _session_dir(
    base: Path,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
    session_id: str,
) -> Path:
    return _scope_dir(base, tenant_id, user_id, app, namespace) / "sessions" / _safe_segment(session_id)


def _session_meta_path(
    base: Path,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
    session_id: str,
) -> Path:
    return _session_dir(base, tenant_id, user_id, app, namespace, session_id) / "meta.json"


def _session_messages_path(
    base: Path,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
    session_id: str,
) -> Path:
    return _session_dir(base, tenant_id, user_id, app, namespace, session_id) / "messages.jsonl"


def _memory_path(
    base: Path,
    tenant_id: str,
    user_id: str,
    app: str,
    namespace: str,
    memory_id: str,
) -> Path:
    return _scope_dir(base, tenant_id, user_id, app, namespace) / "memories" / f"{_safe_segment(memory_id)}.json"


def _safe_segment(value: str) -> str:
    if not value or value in {".", ".."} or "/" in value or "\\" in value:
        raise ValueError(f"unsafe memory path segment: {value!r}")
    return value


def _read_session_meta(path: Path) -> Session | None:
    data = _read_json(path)
    if data is None:
        return None
    session = Session.from_dict(data)
    session.messages = []
    return session


def _read_memory(path: Path) -> MemoryEntry | None:
    data = _read_json(path)
    return MemoryEntry.from_dict(data) if data is not None else None


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("failed to read memory JSON %s: %s", path, exc)
        return None
    return data if isinstance(data, dict) else None


def _write_session_meta(path: Path, session: Session) -> None:
    data = session.to_dict()
    data["messages"] = []
    _write_json(path, data)


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _append_messages_file(path: Path, messages: list[dict[str, Any]]) -> None:
    if not messages:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for message in messages:
            fh.write(json.dumps(message, ensure_ascii=False) + "\n")


def _write_messages(path: Path, messages: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for message in messages:
            fh.write(json.dumps(message, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def _read_messages(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    messages: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError as exc:
                    logger.warning("skipping bad message JSONL line %s:%d: %s", path, lineno, exc)
                    continue
                if isinstance(data, dict):
                    messages.append(data)
    except OSError as exc:
        logger.warning("failed to read memory JSONL %s: %s", path, exc)
    return messages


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


def _append_to_session_meta(session: Session, messages: list[dict[str, Any]]) -> None:
    now = time.time()
    session.message_count += len(messages)
    session.updated_at = now
    if messages:
        session.last_message_at = now
    if not session.title:
        for message in messages:
            if message.get("role") == "user" and message.get("content"):
                session.title = str(message["content"])[:60]
                break


def _message_range(messages: list[dict[str, Any]], start: int, end: int) -> list[dict[str, Any]]:
    if end == -1:
        return messages[start:]
    return messages[start : end + 1]


def _clamp_summary_until(value: object, message_count: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = 0
    return max(0, min(parsed, message_count))
