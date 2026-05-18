"""File-backed store: JSON files for sessions, JSONL for memories."""

from __future__ import annotations

import asyncio
import json
import time
from copy import deepcopy
from pathlib import Path

from ..models import MemoryEntry, Session


class FileSessionStore:
    """Each session is a JSON file: {base}/{namespace}/sessions/{id}.json"""

    def __init__(self, base_dir: str | Path) -> None:
        self._base = Path(base_dir)
        self._lock = asyncio.Lock()

    def _session_path(self, namespace: str, session_id: str) -> Path:
        return self._base / namespace / "sessions" / f"{session_id}.json"

    def _get_unlocked(
        self,
        session_id: str,
        *,
        tenant_id: str,
        user_id: str,
        app: str,
        namespace: str,
    ) -> Session | None:
        for ns_dir in self._base.iterdir() if self._base.exists() else []:
            p = ns_dir / "sessions" / f"{session_id}.json"
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8"))
                session = Session.from_dict(data)
                if _session_matches(session, tenant_id, user_id, app, namespace):
                    return session
        return None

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
            session = self._get_unlocked(
                session_id,
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
                namespace=namespace,
            )
            return deepcopy(session) if session else None

    async def save(self, session: Session) -> None:
        async with self._lock:
            self._save_unlocked(session)

    def _save_unlocked(self, session: Session) -> None:
        existing = self._get_unlocked(
            session.id,
            tenant_id=session.tenant_id,
            user_id=session.user_id,
            app=session.app,
            namespace=session.namespace,
        )
        if existing is None:
            for ns_dir in self._base.iterdir() if self._base.exists() else []:
                p = ns_dir / "sessions" / f"{session.id}.json"
                if p.is_file():
                    raise KeyError(f"Session id already exists in a different scope: {session.id}")
        session.updated_at = time.time()
        p = self._session_path(session.namespace, session.id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(session.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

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
            session = self._get_unlocked(
                session_id,
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
                namespace=namespace,
            )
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
            self._save_unlocked(session)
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
        sess_dir = self._base / namespace / "sessions"
        if not sess_dir.is_dir():
            return []
        sessions: list[Session] = []
        async with self._lock:
            for p in sorted(sess_dir.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    session = Session.from_dict(data)
                except (json.JSONDecodeError, KeyError):
                    continue
                if not _session_matches(session, tenant_id, user_id, app, namespace):
                    continue
                if status is not None and session.status != status:
                    continue
                sessions.append(session)
                if len(sessions) >= limit:
                    break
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
        async with self._lock:
            p = self._session_path(namespace, session_id)
            if p.is_file():
                session = Session.from_dict(json.loads(p.read_text(encoding="utf-8")))
                if not _session_matches(session, tenant_id, user_id, app, namespace):
                    return False
                p.unlink()
                return True
        return False


class FileMemoryStore:
    """Memories stored as JSONL: {base}/{namespace}/memories.jsonl"""

    def __init__(self, base_dir: str | Path) -> None:
        self._base = Path(base_dir)
        self._lock = asyncio.Lock()

    def _mem_path(self, namespace: str) -> Path:
        return self._base / namespace / "memories.jsonl"

    def _read_all(self, namespace: str) -> list[MemoryEntry]:
        p = self._mem_path(namespace)
        if not p.is_file():
            return []
        entries: list[MemoryEntry] = []
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(MemoryEntry.from_dict(json.loads(line)))
            except (json.JSONDecodeError, KeyError):
                continue
        return entries

    def _write_all(self, namespace: str, entries: list[MemoryEntry]) -> None:
        p = self._mem_path(namespace)
        p.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(e.to_dict(), ensure_ascii=False) for e in entries]
        p.write_text("\n".join(lines) + "\n" if lines else "", encoding="utf-8")

    async def add(self, entry: MemoryEntry) -> str:
        async with self._lock:
            entry.updated_at = time.time()
            entries = self._read_all(entry.namespace)
            for existing in entries:
                if existing.id == entry.id and not _memory_matches(
                    existing,
                    entry.tenant_id,
                    entry.user_id,
                    entry.app,
                    entry.namespace,
                ):
                    raise KeyError(f"Memory id already exists in a different scope: {entry.id}")
            entries = [e for e in entries if e.id != entry.id]
            entries.append(entry)
            self._write_all(entry.namespace, entries)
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
            for e in self._read_all(namespace):
                if e.id == memory_id and _memory_matches(e, tenant_id, user_id, app, namespace):
                    return e
        return None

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
            entries = self._read_all(namespace)
            filtered = [
                e
                for e in entries
                if not (e.id == memory_id and _memory_matches(e, tenant_id, user_id, app, namespace))
            ]
            if len(filtered) < len(entries):
                self._write_all(namespace, filtered)
                return True
        return False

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
            entries = self._read_all(namespace)
        entries = [e for e in entries if _memory_matches(e, tenant_id, user_id, app, namespace)]
        if kind:
            entries = [e for e in entries if e.kind == kind]
        if tags:
            tag_set = set(tags)
            entries = [e for e in entries if tag_set.intersection(e.tags)]
        entries.sort(key=lambda e: e.created_at, reverse=True)
        return entries[:limit]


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
