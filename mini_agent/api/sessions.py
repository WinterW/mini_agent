"""REST API for session and memory management."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..memory.models import MemoryEntry
from ..state import get_memory_manager

router = APIRouter()

_IDENT_PATTERN = r"^[\w.-]+$"


def _require_memory():
    mm = get_memory_manager()
    if mm is None:
        raise HTTPException(503, "Memory system is not enabled (set MEMORY_BACKEND)")
    return mm


# ── Sessions ─────────────────────────────────────────────────────────

class CreateSessionRequest(BaseModel):
    tenant_id: str = Field(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    user_id: str = Field(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    app: str = Field(default="assistant", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    namespace: str = Field(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    title: str = Field(default="", max_length=200)


@router.get("/api/sessions")
async def list_sessions(
    tenant_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    user_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    app: str = Query(default="assistant", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    namespace: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    status: str | None = Query(default="active", min_length=1, max_length=64, pattern=_IDENT_PATTERN),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    mm = _require_memory()
    sessions = await mm.sessions.list_sessions(
        namespace,
        limit,
        tenant_id=tenant_id,
        user_id=user_id,
        app=app,
        status=status,
    )
    items = []
    for session in sessions:
        data = session.to_dict()
        data["messages"] = []
        items.append(data)
    return {"sessions": items}


@router.post("/api/sessions")
async def create_session(req: CreateSessionRequest) -> dict:
    mm = _require_memory()
    s = await mm.create_session(
        namespace=req.namespace,
        title=req.title,
        tenant_id=req.tenant_id,
        user_id=req.user_id,
        app=req.app,
    )
    return s.to_dict()


@router.get("/api/sessions/{session_id}")
async def get_session(
    session_id: str,
    tenant_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    user_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    app: str = Query(default="assistant", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    namespace: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
) -> dict:
    mm = _require_memory()
    s = await mm.sessions.get(
        session_id,
        tenant_id=tenant_id,
        user_id=user_id,
        app=app,
        namespace=namespace,
    )
    if s is None:
        raise HTTPException(404, "Session not found")
    return s.to_dict()


@router.delete("/api/sessions/{session_id}")
async def delete_session(
    session_id: str,
    tenant_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    user_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    app: str = Query(default="assistant", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    namespace: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
) -> dict:
    mm = _require_memory()
    ok = await mm.sessions.delete(
        session_id,
        tenant_id=tenant_id,
        user_id=user_id,
        app=app,
        namespace=namespace,
    )
    if not ok:
        raise HTTPException(404, "Session not found")
    return {"deleted": True}


@router.post("/api/sessions/{session_id}/compress")
async def compress_session(
    session_id: str,
    tenant_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    user_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    app: str = Query(default="assistant", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    namespace: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
) -> dict:
    mm = _require_memory()
    s = await mm.compact_session(
        session_id,
        tenant_id=tenant_id,
        user_id=user_id,
        app=app,
        namespace=namespace,
    )
    if s is None:
        raise HTTPException(404, "Session not found")
    return {"message_count": s.message_count, "summary": s.summary}


# ── Memories ─────────────────────────────────────────────────────────

class AddMemoryRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=20_000)
    tenant_id: str = Field(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    user_id: str = Field(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    app: str = Field(default="assistant", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    namespace: str = Field(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    kind: str = Field(default="fact", min_length=1, max_length=64, pattern=_IDENT_PATTERN)
    tags: list[str] = Field(default_factory=list, max_length=50)
    metadata: dict[str, Any] = Field(default_factory=dict)
    source_session_id: str = Field(default="", max_length=128)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class SearchMemoryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2_000)
    tenant_id: str = Field(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    user_id: str = Field(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    app: str = Field(default="assistant", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    namespace: str = Field(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    limit: int = Field(default=5, ge=1, le=50)


@router.get("/api/memories")
async def list_memories(
    tenant_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    user_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    app: str = Query(default="assistant", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    namespace: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    kind: str | None = Query(default=None, min_length=1, max_length=64, pattern=_IDENT_PATTERN),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    mm = _require_memory()
    if mm.memories is None:
        raise HTTPException(503, "No memory store configured")
    entries = await mm.memories.list_memories(
        namespace,
        kind=kind,
        limit=limit,
        tenant_id=tenant_id,
        user_id=user_id,
        app=app,
    )
    return {"memories": [e.to_dict() for e in entries]}


@router.post("/api/memories")
async def add_memory(req: AddMemoryRequest) -> dict:
    mm = _require_memory()
    entry = MemoryEntry(
        tenant_id=req.tenant_id,
        user_id=req.user_id,
        app=req.app,
        namespace=req.namespace,
        kind=req.kind,
        content=req.content,
        tags=req.tags,
        source_session_id=req.source_session_id,
        metadata=req.metadata,
        confidence=req.confidence,
    )
    mid = await mm.add_memory(entry)
    return {"id": mid}


@router.post("/api/memories/search")
async def search_memories(req: SearchMemoryRequest) -> dict:
    mm = _require_memory()
    results = await mm.search_memories(
        req.query,
        req.namespace,
        req.limit,
        tenant_id=req.tenant_id,
        user_id=req.user_id,
        app=req.app,
    )
    return {"results": [e.to_dict() for e in results]}


@router.delete("/api/memories/{memory_id}")
async def delete_memory(
    memory_id: str,
    tenant_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    user_id: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    app: str = Query(default="assistant", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
    namespace: str = Query(default="default", min_length=1, max_length=128, pattern=_IDENT_PATTERN),
) -> dict:
    mm = _require_memory()
    if mm.memories is None:
        raise HTTPException(503, "No memory store configured")
    ok = await mm.memories.delete(
        memory_id,
        tenant_id=tenant_id,
        user_id=user_id,
        app=app,
        namespace=namespace,
    )
    if not ok:
        raise HTTPException(404, "Memory not found")
    return {"deleted": True}
