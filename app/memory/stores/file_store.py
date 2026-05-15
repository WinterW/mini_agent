"""File-backed store: JSON files for sessions, JSONL for memories."""

from __future__ import annotations

import json
import time
from pathlib import Path

from ..models import MemoryEntry, Session


class FileSessionStore:
    """Each session is a JSON file: {base}/{namespace}/sessions/{id}.json"""

    def __init__(self, base_dir: str | Path) -> None:
        self._base = Path(base_dir)

    def _session_path(self, namespace: str, session_id: str) -> Path:
        return self._base / namespace / "sessions" / f"{session_id}.json"

    async def get(self, session_id: str) -> Session | None:
        for ns_dir in self._base.iterdir() if self._base.exists() else []:
            p = ns_dir / "sessions" / f"{session_id}.json"
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8"))
                return Session.from_dict(data)
        return None

    async def save(self, session: Session) -> None:
        session.updated_at = time.time()
        p = self._session_path(session.namespace, session.id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(session.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    async def list_sessions(self, namespace: str = "default", limit: int = 50) -> list[Session]:
        sess_dir = self._base / namespace / "sessions"
        if not sess_dir.is_dir():
            return []
        sessions: list[Session] = []
        for p in sorted(sess_dir.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                sessions.append(Session.from_dict(data))
            except (json.JSONDecodeError, KeyError):
                continue
            if len(sessions) >= limit:
                break
        return sessions

    async def delete(self, session_id: str) -> bool:
        for ns_dir in self._base.iterdir() if self._base.exists() else []:
            p = ns_dir / "sessions" / f"{session_id}.json"
            if p.is_file():
                p.unlink()
                return True
        return False


class FileMemoryStore:
    """Memories stored as JSONL: {base}/{namespace}/memories.jsonl"""

    def __init__(self, base_dir: str | Path) -> None:
        self._base = Path(base_dir)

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
        p = self._mem_path(entry.namespace)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
        return entry.id

    async def get(self, memory_id: str) -> MemoryEntry | None:
        for ns_dir in self._base.iterdir() if self._base.exists() else []:
            if not ns_dir.is_dir():
                continue
            for e in self._read_all(ns_dir.name):
                if e.id == memory_id:
                    return e
        return None

    async def delete(self, memory_id: str) -> bool:
        for ns_dir in self._base.iterdir() if self._base.exists() else []:
            if not ns_dir.is_dir():
                continue
            entries = self._read_all(ns_dir.name)
            filtered = [e for e in entries if e.id != memory_id]
            if len(filtered) < len(entries):
                self._write_all(ns_dir.name, filtered)
                return True
        return False

    async def list_memories(
        self,
        namespace: str = "default",
        kind: str | None = None,
        tags: list[str] | None = None,
        limit: int = 50,
    ) -> list[MemoryEntry]:
        entries = self._read_all(namespace)
        if kind:
            entries = [e for e in entries if e.kind == kind]
        if tags:
            tag_set = set(tags)
            entries = [e for e in entries if tag_set.intersection(e.tags)]
        entries.sort(key=lambda e: e.created_at, reverse=True)
        return entries[:limit]
