"""REST API for session and memory management."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..memory.models import MemoryEntry
from ..state import get_memory_manager

router = APIRouter()


def _require_memory():
    mm = get_memory_manager()
    if mm is None:
        raise HTTPException(503, "Memory system is not enabled (set MEMORY_BACKEND)")
    return mm


# ── Sessions ─────────────────────────────────────────────────────────

class CreateSessionRequest(BaseModel):
    namespace: str = "default"
    title: str = ""


@router.get("/api/sessions")
async def list_sessions(namespace: str = "default", limit: int = 50) -> dict:
    mm = _require_memory()
    sessions = await mm.sessions.list_sessions(namespace, limit)
    return {"sessions": [s.to_dict() for s in sessions]}


@router.post("/api/sessions")
async def create_session(req: CreateSessionRequest) -> dict:
    mm = _require_memory()
    s = await mm.create_session(namespace=req.namespace, title=req.title)
    return s.to_dict()


@router.get("/api/sessions/{session_id}")
async def get_session(session_id: str) -> dict:
    mm = _require_memory()
    s = await mm.sessions.get(session_id)
    if s is None:
        raise HTTPException(404, "Session not found")
    return s.to_dict()


@router.delete("/api/sessions/{session_id}")
async def delete_session(session_id: str) -> dict:
    mm = _require_memory()
    ok = await mm.sessions.delete(session_id)
    if not ok:
        raise HTTPException(404, "Session not found")
    return {"deleted": True}


@router.post("/api/sessions/{session_id}/compress")
async def compress_session(session_id: str) -> dict:
    mm = _require_memory()
    s = await mm.sessions.get(session_id)
    if s is None:
        raise HTTPException(404, "Session not found")
    await mm._compress_if_needed(s)
    await mm.sessions.save(s)
    return {"message_count": len(s.messages), "summary": s.summary}


# ── Memories ─────────────────────────────────────────────────────────

class AddMemoryRequest(BaseModel):
    content: str
    namespace: str = "default"
    kind: str = "fact"
    tags: list[str] = []
    metadata: dict[str, Any] = {}


class SearchMemoryRequest(BaseModel):
    query: str
    namespace: str = "default"
    limit: int = 5


@router.get("/api/memories")
async def list_memories(
    namespace: str = "default", kind: str | None = None, limit: int = 50,
) -> dict:
    mm = _require_memory()
    if mm.memories is None:
        raise HTTPException(503, "No memory store configured")
    entries = await mm.memories.list_memories(namespace, kind=kind, limit=limit)
    return {"memories": [e.to_dict() for e in entries]}


@router.post("/api/memories")
async def add_memory(req: AddMemoryRequest) -> dict:
    mm = _require_memory()
    entry = MemoryEntry(
        namespace=req.namespace,
        kind=req.kind,
        content=req.content,
        tags=req.tags,
        metadata=req.metadata,
    )
    mid = await mm.add_memory(entry)
    return {"id": mid}


@router.post("/api/memories/search")
async def search_memories(req: SearchMemoryRequest) -> dict:
    mm = _require_memory()
    results = await mm.search_memories(req.query, req.namespace, req.limit)
    return {"results": [e.to_dict() for e in results]}


@router.delete("/api/memories/{memory_id}")
async def delete_memory(memory_id: str) -> dict:
    mm = _require_memory()
    if mm.memories is None:
        raise HTTPException(503, "No memory store configured")
    ok = await mm.memories.delete(memory_id)
    if not ok:
        raise HTTPException(404, "Memory not found")
    return {"deleted": True}
