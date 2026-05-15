"""POST /api/chat — Server-Sent Events stream of agent events."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..agent.messages import Message
from ..config import get_settings
from ..state import get_default_orchestrator, get_skill_registry

logger = logging.getLogger(__name__)
router = APIRouter()


class MessageIn(BaseModel):
    role: str = Field(..., pattern="^(system|user|assistant|tool)$")
    content: str = ""
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None


class ChatRequest(BaseModel):
    messages: list[MessageIn]
    provider: str | None = None
    model: str | None = None
    system_prompt: str | None = None
    max_steps: int | None = None
    session_id: str | None = None
    namespace: str = "default"


def _sse(event: str, data: Any) -> bytes:
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n".encode()


@router.post("/api/chat")
async def chat(req: ChatRequest, request: Request):
    """Stream the agent's events as SSE.

    When session_id is provided and memory is enabled, session history
    is loaded and new messages are saved automatically. Otherwise behaves
    the same as before -- stateless pass-through.
    """
    settings = get_settings()
    incoming = [Message.from_dict(m.model_dump()) for m in req.messages]
    orch = get_default_orchestrator()

    async def gen():
        try:
            async for ev in orch.run(
                messages=incoming,
                session_id=req.session_id,
                namespace=req.namespace,
                system_prompt=req.system_prompt or settings.SYSTEM_PROMPT or "",
                provider_name=req.provider,
                model=req.model,
                max_steps=req.max_steps,
            ):
                if await request.is_disconnected():
                    logger.info("client disconnected, stopping run")
                    break
                yield _sse(ev.type, ev.to_dict()["data"])
        except Exception as exc:  # noqa: BLE001
            logger.exception("agent run crashed")
            yield _sse("error", {"message": str(exc)})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get("/api/skills")
async def list_skills_endpoint() -> dict:
    """List skills currently in the registry."""
    reg = get_skill_registry()
    if reg is None:
        return {"skills": []}
    return {"skills": [r.to_summary() | {"description": r.description} for r in reg.all()]}


@router.post("/api/skills/refresh")
async def refresh_skills_endpoint() -> dict:
    """Re-scan all configured skill sources."""
    from ..state import refresh_skills

    n = await refresh_skills()
    return {"count": n}


@router.get("/api/tools")
async def list_tools_endpoint() -> dict:
    """List all currently registered tools."""
    from ..tools import REGISTRY

    return {
        "tools": [
            {"name": s.name, "description": s.description, "parameters": s.parameters}
            for s in REGISTRY.all()
        ]
    }
