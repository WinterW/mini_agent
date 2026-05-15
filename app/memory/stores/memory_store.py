"""In-memory store implementations for development and testing."""

from __future__ import annotations

import time
from copy import deepcopy

from ..models import MemoryEntry, Session


class InMemorySessionStore:
    """Dict-backed session store. Data is lost on restart."""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    async def get(self, session_id: str) -> Session | None:
        s = self._sessions.get(session_id)
        return deepcopy(s) if s else None

    async def save(self, session: Session) -> None:
        session.updated_at = time.time()
        self._sessions[session.id] = deepcopy(session)

    async def list_sessions(self, namespace: str = "default", limit: int = 50) -> list[Session]:
        results = [
            deepcopy(s) for s in self._sessions.values() if s.namespace == namespace
        ]
        results.sort(key=lambda s: s.updated_at, reverse=True)
        return results[:limit]

    async def delete(self, session_id: str) -> bool:
        return self._sessions.pop(session_id, None) is not None


class InMemoryMemoryStore:
    """Dict-backed memory store. Data is lost on restart."""

    def __init__(self) -> None:
        self._entries: dict[str, MemoryEntry] = {}

    async def add(self, entry: MemoryEntry) -> str:
        self._entries[entry.id] = deepcopy(entry)
        return entry.id

    async def get(self, memory_id: str) -> MemoryEntry | None:
        e = self._entries.get(memory_id)
        return deepcopy(e) if e else None

    async def delete(self, memory_id: str) -> bool:
        return self._entries.pop(memory_id, None) is not None

    async def list_memories(
        self,
        namespace: str = "default",
        kind: str | None = None,
        tags: list[str] | None = None,
        limit: int = 50,
    ) -> list[MemoryEntry]:
        results: list[MemoryEntry] = []
        for e in self._entries.values():
            if e.namespace != namespace:
                continue
            if kind and e.kind != kind:
                continue
            if tags and not set(tags).intersection(e.tags):
                continue
            results.append(deepcopy(e))
        results.sort(key=lambda e: e.created_at, reverse=True)
        return results[:limit]
